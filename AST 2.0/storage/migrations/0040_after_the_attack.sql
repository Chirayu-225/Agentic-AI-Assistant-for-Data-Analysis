-- What an attack on the finished steps found (docs/build-report-phase-2.md).

-- ── private columns go on to newer data ─────────────────────────────────────
-- The mark belongs to a dataset, and newer data of a regular table is another one. Only "private" goes on: that a column is not private
-- was said by an owner about one file.
CREATE FUNCTION ast_carry_private_columns(p_from uuid, p_to uuid) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    INSERT INTO dataset_column_rules (dataset_id, name, private, set_by)
        SELECT p_to, r.name, true, r.set_by FROM dataset_column_rules r
        WHERE r.dataset_id = p_from AND r.private AND ast_may_change()
          AND EXISTS (SELECT 1 FROM datasets d WHERE d.id = p_from AND d.workspace_id = ast_current_workspace())
          AND EXISTS (SELECT 1 FROM datasets d WHERE d.id = p_to AND d.workspace_id = ast_current_workspace())
        ON CONFLICT DO NOTHING
$$;
REVOKE EXECUTE ON FUNCTION ast_carry_private_columns(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_carry_private_columns(uuid, uuid) TO ast_app;

-- ── a check that waits when its person loses the role ───────────────────────
CREATE OR REPLACE FUNCTION ast_cancel_jobs(p_person uuid, p_workspace uuid) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE d uuid;
BEGIN
    FOR d IN SELECT document_id FROM jobs WHERE created_by = p_person AND (p_workspace IS NULL OR workspace_id = p_workspace)
             AND status IN ('waiting', 'running') AND document_id IS NOT NULL ORDER BY document_id LOOP
        UPDATE documents SET status = CASE WHEN index_id IS NULL THEN 'interrupted' ELSE 'ready' END WHERE id = d AND status = 'indexing';
    END LOOP;
    -- A check belongs to the regular table, not to the person whose upload began it: another owner of the workspace has it from now on.
    UPDATE jobs j SET created_by = o.user_id, status = 'waiting', lease_until = NULL, stage = NULL, stage_done = NULL, stage_total = NULL
        FROM (SELECT DISTINCT ON (m.workspace_id) m.workspace_id, m.user_id FROM workspace_members m JOIN users u ON u.id = m.user_id AND NOT u.erasing AND u.paused_at IS NULL
              JOIN workspaces w ON w.id = m.workspace_id AND NOT w.erasing WHERE m.role = 'owner' AND m.user_id <> p_person ORDER BY m.workspace_id, m.user_id) o
        WHERE o.workspace_id = j.workspace_id AND j.created_by = p_person AND (p_workspace IS NULL OR j.workspace_id = p_workspace) AND j.kind = 'check_feed' AND j.status IN ('waiting', 'running');
    UPDATE jobs SET status = 'cancelled', ended_at = clock_timestamp(), lease_until = NULL
        WHERE created_by = p_person AND (p_workspace IS NULL OR workspace_id = p_workspace) AND status IN ('waiting', 'running');
END $$;

-- ── deleting what a colleague has written on ────────────────────────────────
-- An editor does not delete a colleague's note on an alert, paragraph in a brief or daily sheet by deleting what it hangs on.
CREATE OR REPLACE FUNCTION ast_may_erase_kpi(p_kpi uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM alerts a JOIN alert_rules r ON r.id = a.rule_id WHERE r.kpi_id = p_kpi AND a.note <> '' AND a.handled_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM kpis WHERE id = p_kpi AND workspace_id = ast_current_workspace()), false)
$$;
CREATE OR REPLACE FUNCTION ast_may_erase_metric(p_metric uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metric_versions v WHERE v.metric_id = p_metric AND v.created_by IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM kpis k WHERE k.metric_id = p_metric AND NOT ast_may_erase_kpi(k.id))
                        AND NOT EXISTS (SELECT 1 FROM memory_entries e WHERE e.metric_id = p_metric AND e.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM metrics WHERE id = p_metric AND workspace_id = ast_current_workspace()), false)
$$;
CREATE OR REPLACE FUNCTION ast_may_erase_feed(p_feed uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metrics m WHERE m.feed_id = p_feed AND NOT ast_may_erase_metric(m.id))
                        AND NOT EXISTS (SELECT 1 FROM memory_entries e WHERE e.feed_id = p_feed AND e.created_by IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM schedules s WHERE s.feed_id = p_feed AND s.run_as IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM alerts a JOIN alert_rules r ON r.id = a.rule_id WHERE r.feed_id = p_feed AND a.note <> '' AND a.handled_by IS DISTINCT FROM ast_current_user()) ELSE false END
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
            AND f.workspace_id = ast_current_workspace() AND NOT ast_may_erase_feed(f.id)
        UNION ALL SELECT b.created_by FROM briefs b JOIN brief_sources s ON s.brief_id = b.id WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND b.workspace_id = ast_current_workspace()
            AND (b.created_by IS DISTINCT FROM ast_current_user() OR (b.decided_at IS NOT NULL AND b.decided_by IS DISTINCT FROM ast_current_user())
                OR EXISTS (SELECT 1 FROM brief_writers w WHERE w.brief_id = b.id AND w.user_id IS DISTINCT FROM ast_current_user()))
        UNION ALL SELECT a.handled_by FROM alerts a WHERE p_kind = 'dataset' AND a.dataset_id = p_id AND a.workspace_id = ast_current_workspace() AND a.note <> '' AND a.handled_by IS DISTINCT FROM ast_current_user())
$$;

-- ── only rows of the same workspace, also for whoever speaks to the database directly ──
ALTER TABLE metric_runs ADD CONSTRAINT metric_runs_in_workspace UNIQUE (metric_version_id, dataset_version_id, period, complete_to, workspace_id);
DO $$
DECLARE c text;
BEGIN
    SELECT conname INTO STRICT c FROM pg_constraint WHERE conrelid = 'metric_values'::regclass AND contype = 'f' AND confrelid = 'metric_runs'::regclass;
    EXECUTE format('ALTER TABLE metric_values DROP CONSTRAINT %I', c);
END $$;
ALTER TABLE metric_values ADD CONSTRAINT metric_values_run FOREIGN KEY (metric_version_id, dataset_version_id, period, complete_to, workspace_id)
    REFERENCES metric_runs (metric_version_id, dataset_version_id, period, complete_to, workspace_id) ON DELETE CASCADE;
CREATE OR REPLACE FUNCTION ast_brief_is_current(p_brief uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_may_change() AND EXISTS (SELECT 1 FROM briefs b WHERE b.id = p_brief AND b.workspace_id = ast_current_workspace()
        AND NOT EXISTS (SELECT 1 FROM brief_sources s WHERE s.brief_id = b.id AND NOT EXISTS (
            SELECT 1 FROM feed_files x JOIN datasets d ON d.id = x.dataset_id WHERE x.feed_id = s.feed_id AND x.state = 'current' AND x.dataset_id = s.dataset_id
                AND x.complete_to = s.complete_to AND d.current_version_id = s.version_id))
        AND NOT EXISTS (SELECT 1 FROM unnest(b.metric_versions) AS v(id) WHERE NOT EXISTS (
            SELECT 1 FROM metric_versions m WHERE m.id = v.id AND m.workspace_id = b.workspace_id AND m.version_no = (SELECT max(n.version_no) FROM metric_versions n WHERE n.metric_id = m.metric_id)))
        AND NOT EXISTS (SELECT 1 FROM kpis k JOIN metric_versions m ON m.metric_id = k.metric_id WHERE m.id = ANY (b.metric_versions) AND k.changed_at > b.created_at))
$$;
CREATE OR REPLACE FUNCTION ast_add_brief(p_week date, p_facts text, p_lines text, p_metric_versions uuid[], p_sources json, p_again boolean) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    here uuid := ast_current_workspace();
    made uuid;
BEGIN
    IF NOT ast_may_change() OR EXISTS (SELECT 1 FROM unnest(p_metric_versions) AS v(id) WHERE NOT EXISTS (SELECT 1 FROM metric_versions m WHERE m.id = v.id AND m.workspace_id = here)) THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('brief ' || here, 7215003));
    IF NOT p_again AND EXISTS (SELECT 1 FROM briefs WHERE workspace_id = here AND week_start = p_week) THEN RETURN NULL; END IF;
    UPDATE briefs SET state = 'replaced' WHERE workspace_id = here AND week_start = p_week AND state = 'draft';
    INSERT INTO briefs (workspace_id, week_start, revision, facts, lines, metric_versions, sha256)
        SELECT here, p_week, 1 + coalesce(max(revision), 0), p_facts, p_lines, p_metric_versions, '' FROM briefs WHERE workspace_id = here AND week_start = p_week RETURNING id INTO made;
    INSERT INTO brief_sources (brief_id, feed_id, dataset_id, version_id, complete_to, workspace_id)
        SELECT made, s.feed_id, s.dataset_id, s.version_id, s.complete_to, here FROM json_to_recordset(p_sources) AS s(feed_id uuid, dataset_id uuid, version_id uuid, complete_to date);
    RETURN made;
END $$;
