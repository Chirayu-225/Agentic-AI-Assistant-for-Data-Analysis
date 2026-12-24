-- The recipe of a regular table (step 6 of docs/design/cleaning-engine.md, section 12): the answers that hold for each new file, and what its columns
-- look like when nothing is wrong. A change makes a new version. It holds no values of columns with personal data, and it goes with its regular table.
CREATE TABLE feed_recipes (
    feed_id      uuid NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    version_no   integer NOT NULL CHECK (version_no > 0),
    engine       integer NOT NULL CHECK (engine > 0),
    answers      jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'array'),
    expected     jsonb NOT NULL CHECK (jsonb_typeof(expected) = 'object'),
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (feed_id, version_no),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX feed_recipes_workspace ON feed_recipes (workspace_id);
CREATE INDEX feed_recipes_maker ON feed_recipes (created_by);

-- The person who made the regular table, as long as that person may change something, or an owner.
CREATE FUNCTION ast_recipe_right(p_feed uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT ast_may_change() AND (ast_workspace_role() = 'owner' OR f.created_by = ast_current_user())
                     FROM feeds f WHERE f.id = p_feed AND f.workspace_id = ast_current_workspace()), false)
$$;
REVOKE ALL ON FUNCTION ast_recipe_right(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_recipe_right(uuid) TO ast_app;

ALTER TABLE feed_recipes ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON feed_recipes FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY maker_adds ON feed_recipes FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND ast_recipe_right(feed_id));
GRANT SELECT, INSERT (feed_id, workspace_id, version_no, engine, answers, expected) ON feed_recipes TO ast_app;

-- Which version of the recipe gave an answer. Empty: a person did. Only an answer of a person releases a file that is held.
ALTER TABLE cleaning_decisions ADD COLUMN recipe integer CHECK (recipe > 0);
GRANT INSERT (recipe) ON cleaning_decisions TO ast_app;
