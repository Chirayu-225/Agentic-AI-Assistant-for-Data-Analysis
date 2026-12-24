-- What is known about people in the files of a regular table goes on to its newer data (the merge of the access for AI programs outside of the
-- app, docs/design/mcp-a2a.md, with regular tables). A newer file can come without the column that showed that its rows are about people, and the
-- file that had it can be deleted. So it is kept with the regular table and with each of its files, as SHA-256 of the names of the columns: the
-- name of a column can hold a value from a file that is gone.
ALTER TABLE feeds
    ADD COLUMN known_private  text[] NOT NULL DEFAULT '{}',         -- private in any of its files, whoever or whatever found it
    ADD COLUMN marked_private text[] NOT NULL DEFAULT '{}';         -- of these, the ones that a person marked
ALTER TABLE datasets ADD COLUMN known_private text[] NOT NULL DEFAULT '{}';     -- the same for a file of a regular table. It stays when the regular table goes

CREATE FUNCTION ast_name_hash(p_name text) RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT encode(sha256(convert_to(p_name, 'UTF8')), 'hex')
$$;
CREATE FUNCTION ast_joined(p_a text[], p_b text[]) RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT x ORDER BY x), '{}') FROM unnest(p_a || p_b) x WHERE x IS NOT NULL
$$;

-- Inside: what is known about each of these files and the regular table is known about all of them.
CREATE FUNCTION ast_share_private(p_feed uuid, p_known text[], p_marked text[]) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE everything text[];
BEGIN
    UPDATE feeds SET known_private = ast_joined(ast_joined(known_private, p_known), p_marked), marked_private = ast_joined(marked_private, p_marked)
        WHERE id = p_feed RETURNING known_private INTO everything;
    UPDATE datasets d SET known_private = ast_joined(d.known_private, everything) FROM feed_files f
        WHERE f.feed_id = p_feed AND d.id = f.dataset_id AND NOT d.known_private @> everything;
END $$;

-- For whoever gives a regular table a file, after the file was added to it. p_found: the private columns that the app found in it by itself, in
-- any of its versions. p_columns: the names of its columns now, so that a mark goes on also when the file that had it was deleted.
CREATE FUNCTION ast_file_arrived(p_feed uuid, p_dataset uuid, p_found text[], p_columns text[]) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE marked text[];
BEGIN
    IF NOT ast_may_change() OR NOT EXISTS (SELECT 1 FROM feed_files WHERE feed_id = p_feed AND dataset_id = p_dataset AND workspace_id = ast_current_workspace()) THEN RETURN false; END IF;
    SELECT marked_private INTO marked FROM feeds WHERE id = p_feed FOR UPDATE;
    INSERT INTO dataset_column_rules (dataset_id, name, private) SELECT p_dataset, c, true FROM (SELECT DISTINCT unnest(p_columns) AS c) x WHERE ast_name_hash(c) = ANY (marked) ON CONFLICT DO NOTHING;
    PERFORM ast_share_private(p_feed, ast_joined((SELECT array_agg(ast_name_hash(c)) FROM unnest(p_found) c), (SELECT known_private FROM datasets WHERE id = p_dataset)),
                              (SELECT array_agg(ast_name_hash(name)) FROM dataset_column_rules WHERE dataset_id = p_dataset AND private));
    RETURN true;
END $$;

-- A column that is marked as private later on: at once for every file of its regular tables.
CREATE FUNCTION ast_mark_is_shared() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_share_private(f.feed_id, '{}', ARRAY[ast_name_hash(NEW.name)]) FROM feed_files f WHERE f.dataset_id = NEW.dataset_id;
    RETURN NULL;
END $$;
CREATE TRIGGER column_rules_shared AFTER INSERT OR UPDATE ON dataset_column_rules FOR EACH ROW WHEN (NEW.private) EXECUTE FUNCTION ast_mark_is_shared();

REVOKE EXECUTE ON FUNCTION ast_name_hash(text), ast_joined(text[], text[]), ast_share_private(uuid, text[], text[]), ast_file_arrived(uuid, uuid, text[], text[]), ast_mark_is_shared() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_file_arrived(uuid, uuid, text[], text[]) TO ast_app;
