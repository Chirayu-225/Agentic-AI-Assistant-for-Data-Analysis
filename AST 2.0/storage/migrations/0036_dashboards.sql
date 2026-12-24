-- Dashboards: pages with pinned figures and answers (step D1 of docs/design/phase-2.md, section 6.2). A tile is a place, not a copy: a
-- metric is computed for the current data, and a pinned answer goes when the answer is deleted.
ALTER TABLE history ADD CONSTRAINT history_in_workspace UNIQUE (id, workspace_id);
CREATE TABLE dashboards (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, workspace_id)
);
CREATE UNIQUE INDEX dashboards_name ON dashboards (workspace_id, lower(name));
CREATE INDEX dashboards_maker ON dashboards (created_by);

CREATE TABLE dashboard_tiles (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dashboard_id uuid NOT NULL,
    metric_id    uuid,
    answer_id    uuid,
    result_id    uuid,
    period       text CHECK (period IN ('day', 'week', 'month')),
    forecast     boolean NOT NULL DEFAULT false,
    position     integer NOT NULL CHECK (position BETWEEN 0 AND 1000),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    CHECK (num_nonnulls(metric_id, answer_id, result_id) = 1),
    CHECK ((metric_id IS NULL) = (period IS NULL)),
    FOREIGN KEY (dashboard_id, workspace_id) REFERENCES dashboards (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (metric_id, workspace_id) REFERENCES metrics (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (answer_id, workspace_id) REFERENCES history (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (result_id, workspace_id) REFERENCES results (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX dashboard_tiles_once ON dashboard_tiles (dashboard_id, coalesce(metric_id, answer_id, result_id), coalesce(period, ''));
CREATE INDEX dashboard_tiles_workspace ON dashboard_tiles (workspace_id);
CREATE INDEX dashboard_tiles_metric ON dashboard_tiles (metric_id);
CREATE INDEX dashboard_tiles_answer ON dashboard_tiles (answer_id);
CREATE INDEX dashboard_tiles_result ON dashboard_tiles (result_id);
CREATE INDEX dashboard_tiles_maker ON dashboard_tiles (created_by);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['dashboards', 'dashboard_tiles'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY members_read ON %I FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL)', t);
        EXECUTE format('CREATE POLICY editors_add ON %I FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
        EXECUTE format('CREATE POLICY editors_change ON %I FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())) '
                       'WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT (id, workspace_id, name), UPDATE (name) ON dashboards TO ast_app;
GRANT SELECT, INSERT (id, workspace_id, dashboard_id, metric_id, answer_id, result_id, period, forecast, position), UPDATE (forecast, position) ON dashboard_tiles TO ast_app;

-- A tile is only a place, so every editor may take one off. A whole dashboard: an owner, or the editor who made it and everything on it.
CREATE FUNCTION ast_unpin(p_tile uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT ast_may_change() THEN RETURN false; END IF;
    DELETE FROM dashboard_tiles WHERE id = p_tile AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
CREATE FUNCTION ast_may_erase_dashboard(p_dashboard uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM dashboard_tiles t WHERE t.dashboard_id = p_dashboard AND t.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM dashboards WHERE id = p_dashboard AND workspace_id = ast_current_workspace()), false)
$$;
CREATE FUNCTION ast_erase_dashboard(p_dashboard uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_may_erase_dashboard(p_dashboard) THEN RETURN false; END IF;
    DELETE FROM dashboards WHERE id = p_dashboard AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
REVOKE EXECUTE ON FUNCTION ast_unpin(uuid), ast_may_erase_dashboard(uuid), ast_erase_dashboard(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_unpin(uuid), ast_may_erase_dashboard(uuid), ast_erase_dashboard(uuid) TO ast_app;
