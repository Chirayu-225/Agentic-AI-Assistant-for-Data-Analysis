-- What a workspace remembers for questions: words, rules and notes that a person saved (step R1 of docs/design/phase-2.md, section 7.1).
-- An entry is never changed, only switched off or deleted, so that what an answer names stays what it was.
CREATE TABLE memory_entries (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('word', 'rule', 'note')),
    feed_id      uuid,                                                        -- of a note: only for this regular table
    metric_id    uuid,                                                        -- what a word means
    content      text NOT NULL CHECK (length(content) BETWEEN 1 AND 300),     -- the word or the note; of a rule: its condition as JSON
    enabled      boolean NOT NULL DEFAULT true,
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (CASE kind WHEN 'word' THEN metric_id IS NOT NULL AND feed_id IS NULL WHEN 'rule' THEN feed_id IS NOT NULL AND metric_id IS NULL ELSE metric_id IS NULL END),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (metric_id, workspace_id) REFERENCES metrics (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX memory_entries_word ON memory_entries (workspace_id, lower(content)) WHERE kind = 'word';
CREATE UNIQUE INDEX memory_entries_rule ON memory_entries (feed_id, content) WHERE kind = 'rule';
CREATE INDEX memory_entries_workspace ON memory_entries (workspace_id);
CREATE INDEX memory_entries_feed ON memory_entries (feed_id);
CREATE INDEX memory_entries_metric ON memory_entries (metric_id);
CREATE INDEX memory_entries_maker ON memory_entries (created_by);

ALTER TABLE memory_entries ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON memory_entries FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY editors_add ON memory_entries FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
CREATE POLICY editors_change ON memory_entries FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
GRANT SELECT, INSERT (id, workspace_id, kind, feed_id, metric_id, content), UPDATE (enabled) ON memory_entries TO ast_app;

-- An owner deletes any entry, an editor their own.
CREATE FUNCTION ast_may_erase_memory(p_entry uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user() ELSE false END
                     FROM memory_entries WHERE id = p_entry AND workspace_id = ast_current_workspace()), false)
$$;
CREATE FUNCTION ast_erase_memory(p_entry uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_may_erase_memory(p_entry) THEN RETURN false; END IF;
    DELETE FROM memory_entries WHERE id = p_entry AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
-- As in 0033 and 0032, and neither a metric nor a regular table that a colleague saved something about is only the editor's own.
CREATE OR REPLACE FUNCTION ast_may_erase_metric(p_metric uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metric_versions v WHERE v.metric_id = p_metric AND v.created_by IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM kpis k WHERE k.metric_id = p_metric AND k.created_by IS DISTINCT FROM ast_current_user())
                        AND NOT EXISTS (SELECT 1 FROM memory_entries e WHERE e.metric_id = p_metric AND e.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM metrics WHERE id = p_metric AND workspace_id = ast_current_workspace()), false)
$$;
CREATE OR REPLACE FUNCTION ast_may_erase_feed(p_feed uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user()
                        AND NOT EXISTS (SELECT 1 FROM metrics m WHERE m.feed_id = p_feed AND NOT ast_may_erase_metric(m.id))
                        AND NOT EXISTS (SELECT 1 FROM memory_entries e WHERE e.feed_id = p_feed AND e.created_by IS DISTINCT FROM ast_current_user()) ELSE false END
                     FROM feeds WHERE id = p_feed AND workspace_id = ast_current_workspace()), false)
$$;
REVOKE EXECUTE ON FUNCTION ast_may_erase_memory(uuid), ast_erase_memory(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_may_erase_memory(uuid), ast_erase_memory(uuid) TO ast_app;
