-- Metrics: a calculation with a name on a regular table, its versions, and the values that were computed and checked (step M2 of
-- docs/design/phase-2.md, section 3.2).
CREATE TABLE metrics (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    feed_id      uuid NOT NULL,
    name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    description  text NOT NULL DEFAULT '' CHECK (length(description) <= 300),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX metrics_name ON metrics (workspace_id, lower(name));
CREATE INDEX metrics_feed ON metrics (feed_id);
CREATE INDEX metrics_maker ON metrics (created_by);

-- What it calculates. The newest version counts. A version is never changed: a value says which one it was computed with.
CREATE TABLE metric_versions (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    metric_id    uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    version_no   integer NOT NULL CHECK (version_no >= 1),
    definition   jsonb NOT NULL,
    columns      jsonb NOT NULL,                                              -- {column: kind}: what newer data is compared with
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (metric_id, version_no),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (metric_id, workspace_id) REFERENCES metrics (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX metric_versions_workspace ON metric_versions (workspace_id);
CREATE INDEX metric_versions_maker ON metric_versions (created_by);
CREATE TRIGGER metric_versions_fixed BEFORE UPDATE ON metric_versions FOR EACH ROW EXECUTE FUNCTION ast_only_forget_person();

-- One calculation of a metric over one version of a file, for days, weeks or months: whether it worked, and the rows it could not use.
CREATE TABLE metric_runs (
    metric_version_id  uuid NOT NULL,
    dataset_version_id uuid NOT NULL,
    period             text NOT NULL CHECK (period IN ('day', 'week', 'month')),
    complete_to        date NOT NULL,
    workspace_id       uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id         uuid NOT NULL,
    problem            text NOT NULL DEFAULT '' CHECK (length(problem) <= 700),        -- in words for the user. Empty: it worked
    without_date       integer NOT NULL DEFAULT 0,
    open_rows          integer NOT NULL DEFAULT 0,
    computed_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (metric_version_id, dataset_version_id, period, complete_to),
    FOREIGN KEY (metric_version_id, workspace_id) REFERENCES metric_versions (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (dataset_version_id, dataset_id, workspace_id) REFERENCES dataset_versions (id, dataset_id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX metric_runs_dataset ON metric_runs (dataset_version_id);
CREATE INDEX metric_runs_workspace ON metric_runs (workspace_id);
CREATE TABLE metric_values (
    metric_version_id  uuid NOT NULL,
    dataset_version_id uuid NOT NULL,
    period             text NOT NULL,
    complete_to        date NOT NULL,
    period_start       date NOT NULL,
    workspace_id       uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    value              double precision,                                      -- empty: there is none, such as after dividing by nothing
    rows_used          integer NOT NULL,
    PRIMARY KEY (metric_version_id, dataset_version_id, period, complete_to, period_start),
    FOREIGN KEY (metric_version_id, dataset_version_id, period, complete_to) REFERENCES metric_runs ON DELETE CASCADE
);
CREATE INDEX metric_values_workspace ON metric_values (workspace_id);
CREATE TRIGGER metric_versions_kept BEFORE TRUNCATE ON metric_versions FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER metric_runs_kept BEFORE TRUNCATE ON metric_runs FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER metric_values_kept BEFORE TRUNCATE ON metric_values FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER metric_runs_fixed BEFORE UPDATE ON metric_runs FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER metric_values_fixed BEFORE UPDATE ON metric_values FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['metrics', 'metric_versions', 'metric_runs', 'metric_values'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY members_read ON %I FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL)', t);
        EXECUTE format('CREATE POLICY editors_add ON %I FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
    END LOOP;
END $$;
CREATE POLICY editors_change ON metrics FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
GRANT SELECT, INSERT (id, workspace_id, feed_id, name, description), UPDATE (name, description) ON metrics TO ast_app;
GRANT SELECT, INSERT (id, metric_id, workspace_id, version_no, definition, columns) ON metric_versions TO ast_app;
GRANT SELECT, INSERT ON metric_runs, metric_values TO ast_app;

-- An owner deletes every metric. An editor deletes one they made, unless a colleague made a version of it.
CREATE FUNCTION ast_may_erase_metric(p_metric uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metric_versions v WHERE v.metric_id = p_metric AND v.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM metrics WHERE id = p_metric AND workspace_id = ast_current_workspace()), false)
$$;
CREATE FUNCTION ast_erase_metric(p_metric uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_may_erase_metric(p_metric) THEN RETURN false; END IF;
    DELETE FROM metrics WHERE id = p_metric AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
-- As in 0031, and a regular table with a metric of a colleague is not only the editor's own.
CREATE OR REPLACE FUNCTION ast_may_erase_feed(p_feed uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metrics m WHERE m.feed_id = p_feed AND NOT ast_may_erase_metric(m.id)) ELSE false END
                     FROM feeds WHERE id = p_feed AND workspace_id = ast_current_workspace()), false)
$$;
CREATE OR REPLACE FUNCTION ast_others_use(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_workspace_role() IS NOT NULL AND EXISTS (
        SELECT created_by FROM history WHERE workspace_id = ast_current_workspace()
            AND CASE p_kind WHEN 'dataset' THEN dataset_id = p_id WHEN 'document' THEN document_id = p_id ELSE false END AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT r.created_by FROM results r JOIN result_sources s ON s.result_id = r.id AND s.workspace_id = r.workspace_id
            WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND r.workspace_id = ast_current_workspace() AND r.created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT created_by FROM dataset_versions WHERE p_kind = 'dataset' AND dataset_id = p_id AND version_no > 1
            AND workspace_id = ast_current_workspace() AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT f.created_by FROM feeds f JOIN feed_files x ON x.feed_id = f.id WHERE p_kind = 'dataset' AND x.dataset_id = p_id AND x.state = 'current'
            AND f.workspace_id = ast_current_workspace() AND NOT ast_may_erase_feed(f.id))
$$;
REVOKE EXECUTE ON FUNCTION ast_may_erase_metric(uuid), ast_erase_metric(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_may_erase_metric(uuid), ast_erase_metric(uuid) TO ast_app;
