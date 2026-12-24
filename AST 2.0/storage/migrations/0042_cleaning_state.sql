-- What cleaning found in one version of a dataset and what is still open in it (step 2 of docs/design/cleaning-engine.md, section 13).
-- Names of columns, names of rules and counts, never a value from a cell. A row is never changed: another version, or another engine, gets its own.
CREATE TABLE cleaning_states (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id   uuid NOT NULL,
    version_id   uuid,                                                        -- NULL: the file as it came
    engine       integer NOT NULL CHECK (engine > 0),
    state        jsonb NOT NULL CHECK (jsonb_typeof(state) = 'object' AND length(state::text) < 1000000),
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (version_id, dataset_id, workspace_id) REFERENCES dataset_versions (id, dataset_id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX cleaning_states_of_a_version ON cleaning_states (dataset_id, coalesce(version_id, dataset_id), engine);
CREATE INDEX cleaning_states_workspace ON cleaning_states (workspace_id);
CREATE INDEX cleaning_states_version ON cleaning_states (version_id);

ALTER TABLE cleaning_states ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_states FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY editors_add ON cleaning_states FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
GRANT SELECT, INSERT (dataset_id, workspace_id, version_id, engine, state) ON cleaning_states TO ast_app;
