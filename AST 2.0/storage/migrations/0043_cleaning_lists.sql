-- The list of operations that made a version of a dataset (step 4 of docs/design/cleaning-engine.md, sections 8 and 17).
-- Kept in the same transaction as the version, and never changed. Only a table that a second computation has verified gets a version, and only one
-- that was made from the file of this dataset: the database holds both. A mapping in a list contains values from the file, so it goes with the dataset.
CREATE TABLE cleaning_lists (
    version_id   uuid PRIMARY KEY,
    dataset_id   uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    raw_sha256   text NOT NULL CHECK (length(raw_sha256) = 64),
    engine       integer NOT NULL CHECK (engine > 0),
    digest       text NOT NULL CHECK (length(digest) = 64),
    ops          jsonb NOT NULL CHECK (jsonb_typeof(ops) = 'array' AND length(ops::text) < 20000000),
    effects      jsonb NOT NULL CHECK (jsonb_typeof(effects) = 'object'),
    checked      text NOT NULL CHECK (checked = 'verified'),
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (version_id, dataset_id, workspace_id) REFERENCES dataset_versions (id, dataset_id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX cleaning_lists_dataset ON cleaning_lists (dataset_id);
CREATE INDEX cleaning_lists_workspace ON cleaning_lists (workspace_id);

ALTER TABLE cleaning_lists ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_lists FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY editors_add ON cleaning_lists FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())
    AND raw_sha256 = (SELECT d.file_sha256 FROM datasets d WHERE d.id = cleaning_lists.dataset_id)
    AND (SELECT v.kind FROM dataset_versions v WHERE v.id = cleaning_lists.version_id) = 'cleaning');
GRANT SELECT, INSERT (version_id, dataset_id, workspace_id, raw_sha256, engine, digest, ops, effects, checked) ON cleaning_lists TO ast_app;
