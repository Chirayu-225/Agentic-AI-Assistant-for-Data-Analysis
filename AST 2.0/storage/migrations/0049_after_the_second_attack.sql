-- What the second attack on the cleaning found (docs/build-report-cleaning.md, "Second attack, after step 10").

-- A decision about one row makes another version of a file. Figures about people from before and after it, side by side, tell what stood in that row. So
-- an AI program outside of the app gets them from the first version it asked about, also when the file is in no regular table. The same file added
-- twice counts as one. Another file of another family is not held back by this.
CREATE OR REPLACE FUNCTION ast_outside_first(p_dataset uuid, p_version text, p_take boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE mine datasets%ROWTYPE; was outside_first%ROWTYPE;
BEGIN
    IF ast_workspace_role() IS NULL THEN RETURN 'nobody'; END IF;
    PERFORM ast_family_lock();
    SELECT * INTO mine FROM datasets WHERE id = p_dataset AND workspace_id = ast_current_workspace();
    IF NOT FOUND THEN RETURN 'nobody'; END IF;
    IF ast_version_now(p_dataset) <> p_version THEN RETURN 'changed'; END IF;
    IF mine.from_people THEN RETURN 'other'; END IF;
    IF p_take THEN
        INSERT INTO outside_first (family, workspace_id, dataset_id, file_sha256, version) VALUES (mine.family, ast_current_workspace(), p_dataset, mine.file_sha256, p_version) ON CONFLICT DO NOTHING;
    END IF;
    SELECT * INTO was FROM outside_first WHERE family = mine.family;
    IF NOT FOUND OR (was.version = p_version AND (was.dataset_id = p_dataset OR p_version = 'original' AND was.file_sha256 = mine.file_sha256)) THEN RETURN 'yes'; END IF;
    RETURN 'other';
END $$;

-- What the page shows to the person who decides, and what the AI suggested for it, comes from that person's own press of a button.
DELETE FROM cleaning_work WHERE answers IS NULL;            -- looks can be made again
DROP POLICY editors_add ON cleaning_work;
DROP POLICY editors_change ON cleaning_work;
CREATE POLICY deciders_add ON cleaning_work FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND ast_cleaning_right(dataset_id) <> '');
CREATE POLICY deciders_change ON cleaning_work FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND created_by = ast_current_user()
    AND ast_cleaning_right(dataset_id) <> '') WITH CHECK (workspace_id = (SELECT ast_current_workspace()));

DROP POLICY asker_changes ON cleaning_help;
CREATE POLICY asker_changes ON cleaning_help FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())
        AND (state = 'free' OR state = 'asking' AND created_by = ast_current_user()))
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND ast_cleaning_right(dataset_id) <> '');
GRANT UPDATE (dataset_id) ON cleaning_help TO ast_app;      -- a layout that was free is asked about for another file
CREATE FUNCTION ast_help_is_mine() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF OLD.state = 'free' THEN NEW.created_by := ast_current_user(); NEW.asked_at := clock_timestamp();
    ELSIF NEW.dataset_id <> OLD.dataset_id THEN RAISE EXCEPTION 'this was asked about another file' USING ERRCODE = 'insufficient_privilege'; END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION ast_help_is_mine() FROM PUBLIC;
CREATE TRIGGER cleaning_help_mine BEFORE UPDATE OF state, suggestion, dataset_id ON cleaning_help FOR EACH ROW WHEN (session_user = 'ast_app') EXECUTE FUNCTION ast_help_is_mine();

-- as security/sending.py key() writes it
CREATE FUNCTION ast_column_key(p_name text) RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT lower(btrim(regexp_replace(p_name, '[_[:space:]]+', ' ', 'g')))
$$;

-- A column that is marked private later: its values leave the recipes of the regular tables that its file belongs to, in every version.
CREATE FUNCTION ast_recipes_without(p_feeds uuid[], p_key text) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    UPDATE feed_recipes r SET
        answers = coalesce((SELECT jsonb_agg(a ORDER BY n) FROM jsonb_array_elements(r.answers) WITH ORDINALITY x (a, n)
                            WHERE NOT (a ->> 'rule' IN ('spelling', 'placeholder_number', 'placeholder_text') AND ast_column_key(a ->> 'column') = p_key)), '[]'),
        expected = CASE WHEN jsonb_typeof(r.expected -> 'columns') = 'array' THEN jsonb_set(r.expected, '{columns}', coalesce(
            (SELECT jsonb_agg(CASE WHEN ast_column_key(c ->> 'name') = p_key THEN c - 'values' ELSE c END ORDER BY n) FROM jsonb_array_elements(r.expected -> 'columns') WITH ORDINALITY x (c, n)), '[]')) ELSE r.expected END
    WHERE r.feed_id = ANY (p_feeds)
$$;
CREATE FUNCTION ast_private_leaves_recipes() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_recipes_without((SELECT array_agg(DISTINCT f.feed_id) FROM feed_files f WHERE f.dataset_id = NEW.dataset_id), NEW.name);
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ast_recipes_without(uuid[], text), ast_column_key(text), ast_private_leaves_recipes() FROM PUBLIC;
CREATE TRIGGER private_leaves_recipes AFTER INSERT OR UPDATE OF private ON dataset_column_rules FOR EACH ROW WHEN (NEW.private) EXECUTE FUNCTION ast_private_leaves_recipes();
SELECT ast_recipes_without((SELECT array_agg(DISTINCT f.feed_id) FROM feed_files f WHERE f.dataset_id = r.dataset_id), r.name) FROM dataset_column_rules r WHERE r.private;

-- “Nothing is computed until somebody says how the dates are read” was kept with a version, and stayed after the answer. It is said each time now.
DELETE FROM metric_runs WHERE problem LIKE 'The dates in % can be read in two ways, and nobody has said which one is right.%';
