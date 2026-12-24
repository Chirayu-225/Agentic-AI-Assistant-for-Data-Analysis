-- The cleaning of a large file is worked out by a job (step 8 of docs/design/cleaning-engine.md, section 15).
-- One row is one piece of work: the answers it was given, and what it found for the page. Both hold values from the file, as the list of a version
-- does, so the row goes with the dataset. Only the newest look at a dataset is kept.
CREATE TABLE cleaning_work (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id   uuid NOT NULL,
    job_id       uuid REFERENCES jobs (id) ON DELETE SET NULL,          -- finished jobs go after a day, what they found stays
    about        text NOT NULL CHECK (length(about) = 64),              -- the digest of the file, the answers, the version and the rules it was made for
    answers      jsonb CHECK (jsonb_typeof(answers) = 'array' AND length(answers::text) < 2000000),         -- null: only a look
    found        jsonb CHECK (jsonb_typeof(found) = 'object' AND length(found::text) < 50000000),
    problem      text NOT NULL DEFAULT '' CHECK (length(problem) <= 1000),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX cleaning_work_newest ON cleaning_work (dataset_id, created_at DESC);
CREATE INDEX cleaning_work_workspace ON cleaning_work (workspace_id);
CREATE INDEX cleaning_work_job ON cleaning_work (job_id);
CREATE INDEX cleaning_work_maker ON cleaning_work (created_by);

ALTER TABLE cleaning_work ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_work FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY editors_add ON cleaning_work FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())
    AND (answers IS NULL OR ast_cleaning_right(dataset_id) <> ''));
CREATE POLICY editors_change ON cleaning_work FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND created_by = ast_current_user())
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()));
GRANT SELECT, INSERT (workspace_id, dataset_id, job_id, about, answers), UPDATE (found, problem) ON cleaning_work TO ast_app;

-- The app deletes nothing here itself. A look that found something takes the place of the older rows of its dataset.
CREATE FUNCTION ast_forget_older_looks() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM cleaning_work WHERE dataset_id = NEW.dataset_id AND workspace_id = NEW.workspace_id AND id <> NEW.id AND created_at <= NEW.created_at;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ast_forget_older_looks() FROM PUBLIC;
CREATE TRIGGER cleaning_work_newest_only AFTER UPDATE OF found ON cleaning_work FOR EACH ROW WHEN (NEW.found IS NOT NULL) EXECUTE FUNCTION ast_forget_older_looks();
