-- Who decides about the cleaning of a file, and what was decided (step 5 of docs/design/cleaning-engine.md, section 7).
--   the uploader, as long as that person may change something in the workspace
--   an owner, when the uploader is gone or a viewer, or has not reacted for 7 days. Which of these it was is kept with the decision
-- The database holds this. A decision names the card that was on the screen by its digest, and only the newest card of a question can be decided.

-- A card as it was worked out: names of columns, counts and digests, never a value from a cell. The examples are read from the file when the page opens.
CREATE TABLE cleaning_proposals (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id   uuid NOT NULL,
    question     text NOT NULL CHECK (length(question) BETWEEN 1 AND 200),
    rule         text NOT NULL CHECK (length(rule) BETWEEN 1 AND 60),
    column_name  text NOT NULL CHECK (length(column_name) <= 1000),
    touched      bigint NOT NULL CHECK (touched >= 0),
    waits        boolean NOT NULL DEFAULT false,          -- a question without an answer. Automatic steps and answered cards are kept too, so that they can be changed
    digest       text NOT NULL CHECK (length(digest) = 64),
    engine       integer NOT NULL CHECK (engine > 0),
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX cleaning_proposals_newest ON cleaning_proposals (dataset_id, question, id DESC);
CREATE INDEX cleaning_proposals_workspace ON cleaning_proposals (workspace_id);

CREATE TABLE cleaning_decisions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id   uuid NOT NULL,
    question     text NOT NULL CHECK (length(question) BETWEEN 1 AND 200),
    choice       text NOT NULL CHECK (length(choice) BETWEEN 1 AND 300),
    seen         text NOT NULL CHECK (length(seen) = 64),
    right_of     text NOT NULL CHECK (right_of IN ('uploader', 'owner: uploader gone', 'owner: uploader is a viewer', 'owner: 7 days')),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (dataset_id, workspace_id) REFERENCES datasets (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX cleaning_decisions_newest ON cleaning_decisions (dataset_id, question, id DESC);
CREATE INDEX cleaning_decisions_workspace ON cleaning_decisions (workspace_id);
CREATE INDEX cleaning_decisions_by_maker ON cleaning_decisions (created_by);

-- '' when this person may not decide, else by which right
CREATE FUNCTION ast_cleaning_right(p_dataset uuid) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE
        WHEN NOT ast_may_change() THEN ''
        WHEN d.created_by = ast_current_user() THEN 'uploader'
        WHEN ast_workspace_role() IS DISTINCT FROM 'owner' THEN ''
        WHEN m.role IS NULL THEN 'owner: uploader gone'
        WHEN m.role = 'viewer' THEN 'owner: uploader is a viewer'
        WHEN (SELECT min(p.created_at) FROM cleaning_proposals p WHERE p.dataset_id = d.id AND p.waits
                 AND NOT EXISTS (SELECT 1 FROM cleaning_decisions c WHERE c.dataset_id = d.id AND c.question = p.question)) < now() - interval '7 days'
             AND NOT EXISTS (SELECT 1 FROM cleaning_decisions c WHERE c.dataset_id = d.id AND c.created_by = d.created_by AND c.created_at > now() - interval '7 days') THEN 'owner: 7 days'
        ELSE '' END
        FROM datasets d LEFT JOIN workspace_members m ON m.workspace_id = d.workspace_id AND m.user_id = d.created_by
        WHERE d.id = p_dataset AND d.workspace_id = ast_current_workspace()), '')
$$;
REVOKE ALL ON FUNCTION ast_cleaning_right(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_cleaning_right(uuid) TO ast_app;

ALTER TABLE cleaning_proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_proposals FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY editors_add ON cleaning_proposals FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
GRANT SELECT, INSERT (workspace_id, dataset_id, question, rule, column_name, touched, waits, digest, engine) ON cleaning_proposals TO ast_app;

ALTER TABLE cleaning_decisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON cleaning_decisions FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY approvers_add ON cleaning_decisions FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace())
    AND right_of <> '' AND right_of = ast_cleaning_right(dataset_id)
    AND seen = (SELECT p.digest FROM cleaning_proposals p WHERE p.dataset_id = cleaning_decisions.dataset_id AND p.question = cleaning_decisions.question ORDER BY p.id DESC LIMIT 1));
GRANT SELECT, INSERT (workspace_id, dataset_id, question, choice, seen, right_of) ON cleaning_decisions TO ast_app;

-- A list says whether somebody decided something in it. Automatic steps alone need no approval, everything else does.
ALTER TABLE cleaning_lists ADD COLUMN decided boolean NOT NULL DEFAULT true;
-- The answers that the list follows from: ids of questions and of the offered choices. Going back to a version goes back to them.
ALTER TABLE cleaning_lists ADD COLUMN answers jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(answers) = 'object');
GRANT INSERT (decided, answers) ON cleaning_lists TO ast_app;

-- What a dataset gives as its table changes only with the right to decide. The file as it came, and the automatic steps on it, need none.
CREATE FUNCTION ast_guard_current_version() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    was text;
    new_kind text;
    free boolean;
BEGIN
    IF NEW.current_version_id IS NOT DISTINCT FROM OLD.current_version_id OR NEW.current_version_id IS NULL OR session_user <> 'ast_app' OR ast_cleaning_right(OLD.id) <> '' THEN RETURN NEW; END IF;
    SELECT kind INTO was FROM dataset_versions WHERE id = OLD.current_version_id;
    SELECT v.kind, v.kind = 'upload' OR coalesce((SELECT NOT l.decided FROM cleaning_lists l WHERE l.version_id = v.id), false) INTO new_kind, free
        FROM dataset_versions v WHERE v.id = NEW.current_version_id;
    IF coalesce(was, 'upload') = 'upload' AND coalesce(free, false) THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'only the person who added this data decides about its cleaning' USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER datasets_cleaning_right BEFORE UPDATE OF current_version_id ON datasets FOR EACH ROW EXECUTE FUNCTION ast_guard_current_version();
