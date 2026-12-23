-- Watched figures (KPIs), the rules that watch them, and the alerts (step K1 of docs/design/phase-2.md, section 4).
CREATE TABLE kpis (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    metric_id    uuid NOT NULL,
    period       text NOT NULL CHECK (period IN ('day', 'week', 'month')),
    target       double precision,
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    changed_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (metric_id, period),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (metric_id, workspace_id) REFERENCES metrics (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX kpis_workspace ON kpis (workspace_id);
CREATE INDEX kpis_maker ON kpis (created_by);

-- One rule of each kind. 'late' and 'broken' are about a regular table as a whole, so that ten KPIs give one alert and not ten.
CREATE TABLE alert_rules (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    feed_id      uuid NOT NULL,
    kpi_id       uuid,
    kind         text NOT NULL CHECK (kind IN ('limit', 'change', 'unusual', 'late', 'broken')),
    settings     json NOT NULL DEFAULT '{}',
    enabled      boolean NOT NULL DEFAULT true,
    CHECK ((kpi_id IS NULL) = (kind IN ('late', 'broken'))),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (kpi_id, workspace_id) REFERENCES kpis (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX alert_rules_once ON alert_rules (feed_id, coalesce(kpi_id, feed_id), kind);
CREATE INDEX alert_rules_kpi ON alert_rules (kpi_id);
CREATE INDEX alert_rules_workspace ON alert_rules (workspace_id);

-- At most one for a rule and a period, whatever happens. It goes with the file it was found in.
CREATE TABLE alerts (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    rule_id      uuid NOT NULL,
    dataset_id   uuid NOT NULL,
    period_start date NOT NULL,
    facts        json NOT NULL,                                               -- the figures the sentence is made from
    state        text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'seen', 'closed')),
    note         text NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    handled_by   uuid REFERENCES users (id) ON DELETE SET NULL,
    handled_at   timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rule_id, period_start),
    FOREIGN KEY (rule_id, workspace_id) REFERENCES alert_rules (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX alerts_listed ON alerts (workspace_id, created_at DESC);
CREATE INDEX alerts_dataset ON alerts (dataset_id);
CREATE INDEX alerts_handler ON alerts (handled_by);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['kpis', 'alert_rules', 'alerts'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY members_read ON %I FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL)', t);
        EXECUTE format('CREATE POLICY editors_add ON %I FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
        EXECUTE format('CREATE POLICY editors_change ON %I FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())) '
                       'WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT (id, workspace_id, metric_id, period, target), UPDATE (target, changed_at) ON kpis TO ast_app;
GRANT SELECT, INSERT (id, workspace_id, feed_id, kpi_id, kind, settings, enabled), UPDATE (settings, enabled) ON alert_rules TO ast_app;
GRANT SELECT, INSERT (id, workspace_id, rule_id, dataset_id, period_start, facts), UPDATE (facts, state, note, handled_by, handled_at) ON alerts TO ast_app;

-- An owner stops watching any figure, an editor one they chose themself.
CREATE FUNCTION ast_may_erase_kpi(p_kpi uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user() ELSE false END
                     FROM kpis WHERE id = p_kpi AND workspace_id = ast_current_workspace()), false)
$$;
CREATE FUNCTION ast_erase_kpi(p_kpi uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_may_erase_kpi(p_kpi) THEN RETURN false; END IF;
    DELETE FROM kpis WHERE id = p_kpi AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
-- As in 0032, and a metric that a colleague watches is not only the editor's own.
CREATE OR REPLACE FUNCTION ast_may_erase_metric(p_metric uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metric_versions v WHERE v.metric_id = p_metric AND v.created_by IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM kpis k WHERE k.metric_id = p_metric AND k.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM metrics WHERE id = p_metric AND workspace_id = ast_current_workspace()), false)
$$;
REVOKE EXECUTE ON FUNCTION ast_may_erase_kpi(uuid), ast_erase_kpi(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_may_erase_kpi(uuid), ast_erase_kpi(uuid) TO ast_app;
