-- Regular tables: a named place for data that comes again, such as "Sales" (step M1 of docs/design/phase-2.md, section 3.1). In the code
-- they are called feeds. Each new file replaces the one before. A file that does not fit is held: the one before stays current.
CREATE TABLE feeds (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id   uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    name           text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    date_column    text NOT NULL CHECK (length(date_column) BETWEEN 1 AND 500),
    expected_every integer CHECK (expected_every BETWEEN 1 AND 400),         -- days after which newer data is late. Empty: never
    created_by     uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, workspace_id)
);
CREATE UNIQUE INDEX feeds_name ON feeds (workspace_id, lower(name));
CREATE INDEX feeds_maker ON feeds (created_by);

-- The files of each. When a dataset is deleted, its row here goes too: the regular table stays, without a current file if it was this one.
CREATE TABLE feed_files (
    feed_id      uuid NOT NULL,
    dataset_id   uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    state        text NOT NULL CHECK (state IN ('held', 'current', 'replaced')),
    complete_to  date NOT NULL,
    reasons      json NOT NULL DEFAULT '[]',                                  -- why it is held: codes and column names
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    added_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (feed_id, dataset_id),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX feed_files_one_current ON feed_files (feed_id) WHERE state = 'current';
CREATE INDEX feed_files_dataset ON feed_files (dataset_id);
CREATE INDEX feed_files_workspace ON feed_files (workspace_id);
CREATE INDEX feed_files_maker ON feed_files (created_by);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['feeds', 'feed_files'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY members_read ON %I FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL)', t);
        EXECUTE format('CREATE POLICY editors_add ON %I FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
        EXECUTE format('CREATE POLICY editors_change ON %I FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())) '
                       'WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT (id, workspace_id, name, date_column, expected_every), UPDATE (name, expected_every) ON feeds TO ast_app;
GRANT SELECT, INSERT (feed_id, dataset_id, workspace_id, state, complete_to, reasons), UPDATE (state, complete_to, reasons, added_at) ON feed_files TO ast_app;

-- Whether this person may delete it: an owner, or the editor who made it.
CREATE FUNCTION ast_may_erase_feed(p_feed uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN created_by = ast_current_user() ELSE false END
                     FROM feeds WHERE id = p_feed AND workspace_id = ast_current_workspace()), false)
$$;
CREATE FUNCTION ast_erase_feed(p_feed uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_may_erase_feed(p_feed) THEN RETURN false; END IF;
    DELETE FROM feeds WHERE id = p_feed AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;

-- As in 0015, and a dataset that is the current file of a regular table of a colleague is used by others.
CREATE OR REPLACE FUNCTION ast_others_use(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_workspace_role() IS NOT NULL AND EXISTS (
        SELECT created_by FROM history WHERE workspace_id = ast_current_workspace()
            AND CASE p_kind WHEN 'dataset' THEN dataset_id = p_id WHEN 'document' THEN document_id = p_id ELSE false END AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT r.created_by FROM results r JOIN result_sources s ON s.result_id = r.id AND s.workspace_id = r.workspace_id
            WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND r.workspace_id = ast_current_workspace() AND r.created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT created_by FROM dataset_versions WHERE p_kind = 'dataset' AND dataset_id = p_id AND version_no > 1
            AND workspace_id = ast_current_workspace() AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT f.created_by FROM feeds f JOIN feed_files x ON x.feed_id = f.id WHERE p_kind = 'dataset' AND x.dataset_id = p_id AND x.state = 'current'
            AND f.workspace_id = ast_current_workspace() AND f.created_by IS DISTINCT FROM ast_current_user())
$$;
REVOKE EXECUTE ON FUNCTION ast_may_erase_feed(uuid), ast_erase_feed(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_may_erase_feed(uuid), ast_erase_feed(uuid) TO ast_app;
