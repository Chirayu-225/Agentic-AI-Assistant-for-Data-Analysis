-- What the AI suggested for the open questions about a layout (step 9 of docs/design/cleaning-engine.md, section 14).
-- One row for each layout of a workspace: at most one call is made for it, also when that call failed. It goes with the dataset it was asked about,
-- because a pair of values comes from that file.
CREATE TABLE cleaning_help (
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    layout       text NOT NULL CHECK (length(layout) = 64),
    dataset_id   uuid NOT NULL,
    state        text NOT NULL DEFAULT 'asking' CHECK (state IN ('free', 'asking', 'done', 'failed')),     -- free: nothing was sent after all, so it may be asked
    suggestion   jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(suggestion) = 'object' AND length(suggestion::text) < 100000),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    asked_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, layout),
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX cleaning_help_dataset ON cleaning_help (dataset_id);
CREATE INDEX cleaning_help_maker ON cleaning_help (created_by);

ALTER TABLE cleaning_help ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_help FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY deciders_add ON cleaning_help FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND ast_cleaning_right(dataset_id) <> '');
CREATE POLICY asker_changes ON cleaning_help FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND state IN ('free', 'asking'))
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()));
GRANT SELECT, INSERT (workspace_id, layout, dataset_id), UPDATE (state, suggestion) ON cleaning_help TO ast_app;
