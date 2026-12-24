-- The access for AI programs outside of the app (docs/design/mcp-a2a.md) together with regular tables and metrics.
--   1  What is known about people in one file counts for every file that belongs together with it: the files of its regular tables, a second
--      upload of one of them, and what was made from them with a join. ast_share_private() is the only place that passes it on.
--   2  Of files about people that belong together, one file in one version gives figures: the one that was asked first. Otherwise two of them
--      could be compared, and the difference can be one person. That was tried with rules that compare the files, and there was always a way around.
--   3  Whoever typed a question may have used the names of metrics, so those questions are not given.
-- What is remembered here stays when a file, a mark or a regular table goes: ids, and SHA-256 of names and files.
ALTER TABLE feeds
    ADD COLUMN family uuid NOT NULL DEFAULT gen_random_uuid(),      -- regular tables that share a file are one family
    ADD COLUMN known_private  text[] NOT NULL DEFAULT '{}',         -- private in any file of the family, whoever or whatever found it
    ADD COLUMN marked_private text[] NOT NULL DEFAULT '{}';         -- of these, the ones that a person marked
ALTER TABLE datasets
    ADD COLUMN family uuid NOT NULL DEFAULT gen_random_uuid(),
    ADD COLUMN in_table boolean NOT NULL DEFAULT false,             -- it is, or was, a file of a regular table, or has the content of one
    ADD COLUMN known_private text[] NOT NULL DEFAULT '{}',          -- not empty: it is about people
    ADD COLUMN looked_at text,                                      -- the version in which the app looked for private columns
    ADD COLUMN from_people boolean NOT NULL DEFAULT false;          -- made from a join with a file about people: its rows are the same people
CREATE INDEX datasets_family ON datasets (family);
CREATE INDEX feeds_family ON feeds (family);

CREATE TABLE dataset_sources (
    dataset_id   uuid NOT NULL REFERENCES datasets (id) ON DELETE CASCADE,
    source_id    uuid NOT NULL,                                     -- no link: the way back stays when a file or the saved result in between is gone
    family       uuid NOT NULL,                                     -- of the source: its other files are still there then
    PRIMARY KEY (dataset_id, source_id)
);
CREATE INDEX dataset_sources_family ON dataset_sources (family);
-- The content of the files of a family, so that one of them is recognised when it is uploaded again.
CREATE TABLE family_files (
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    file_sha256  text NOT NULL,
    family       uuid NOT NULL,
    PRIMARY KEY (workspace_id, file_sha256)
);
CREATE INDEX family_files_family ON family_files (family);
CREATE TABLE outside_first (
    family       uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    dataset_id   uuid NOT NULL,                                     -- no link: it counts when the file is gone too
    file_sha256  text NOT NULL,
    version      text NOT NULL,
    given_at     timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- The columns that could split a figure of a file about people when it was first asked for. They only get fewer: with another choice, two ways to
-- split the same rows could be compared.
CREATE TABLE outside_columns (
    dataset_id   uuid NOT NULL REFERENCES datasets (id) ON DELETE CASCADE,
    version      text NOT NULL,
    figure       text NOT NULL,
    columns      text[] NOT NULL,
    PRIMARY KEY (dataset_id, version, figure)
);
ALTER TABLE dataset_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE family_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE outside_first ENABLE ROW LEVEL SECURITY;
ALTER TABLE outside_columns ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION ast_name_hash(p_name text) RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT encode(sha256(convert_to(p_name, 'UTF8')), 'hex')
$$;
CREATE FUNCTION ast_joined(p_a text[], p_b text[]) RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT x ORDER BY x), '{}') FROM unnest(p_a || p_b) x WHERE x IS NOT NULL
$$;
-- One at a time in a workspace. Whoever changes a family takes this first, before the row of a dataset, so two never wait for each other for ever.
CREATE FUNCTION ast_family_lock() RETURNS void LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT pg_advisory_xact_lock(7215041, hashtext(ast_current_workspace()::text))
$$;
CREATE FUNCTION ast_version_now(p_dataset uuid) RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT CASE WHEN v.id IS NULL OR v.kind = 'upload' THEN 'original' ELSE v.id::text END FROM datasets d LEFT JOIN dataset_versions v ON v.id = d.current_version_id WHERE d.id = p_dataset
$$;

-- ── what is known about people ──────────────────────────────────────────────
-- To every file and regular table of the family, and on to what was made from these files, and from that.
CREATE FUNCTION ast_share_private(p_family uuid, p_known text[], p_marked text[]) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE known text[]; marked text[]; made record;
BEGIN
    SELECT ast_joined(array_agg(x), p_known || p_marked) INTO known FROM (SELECT unnest(known_private) FROM feeds WHERE family = p_family UNION SELECT unnest(known_private) FROM datasets WHERE family = p_family) t (x);
    SELECT ast_joined(array_agg(x), p_marked) INTO marked FROM (SELECT unnest(marked_private) FROM feeds WHERE family = p_family) t (x);
    UPDATE feeds SET known_private = known, marked_private = marked WHERE family = p_family;
    UPDATE datasets SET known_private = known WHERE family = p_family AND known_private <> known;
    IF known <> '{}' THEN
        FOR made IN UPDATE datasets d SET from_people = true WHERE NOT d.from_people AND d.id IN (SELECT s.dataset_id FROM dataset_sources s WHERE s.family = p_family) RETURNING d.family LOOP
            PERFORM ast_share_private(made.family, ARRAY[ast_name_hash('(made from a file about people)')], '{}');
        END LOOP;
    END IF;
END $$;

-- Two families become one, and the first one that was asked stays the only one that gives figures.
CREATE FUNCTION ast_same_family(p_here uuid, p_there uuid) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF p_here = p_there THEN RETURN; END IF;
    DELETE FROM outside_first o USING outside_first p WHERE o.family IN (p_here, p_there) AND p.family IN (p_here, p_there) AND (o.given_at, o.family) > (p.given_at, p.family);
    UPDATE outside_first SET family = p_here WHERE family = p_there;
    UPDATE family_files SET family = p_here WHERE family = p_there;
    UPDATE dataset_sources SET family = p_here WHERE family = p_there;
    UPDATE feeds SET family = p_here WHERE family = p_there;
    UPDATE datasets SET family = p_here WHERE family = p_there;
END $$;

-- A file of a regular table, and every other one in the workspace with the same content.
CREATE FUNCTION ast_into_family(p_feed uuid, p_dataset uuid) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE here uuid; there uuid; place uuid; content text;
BEGIN
    SELECT family, workspace_id INTO here, place FROM feeds WHERE id = p_feed;
    SELECT file_sha256 INTO content FROM datasets WHERE id = p_dataset;
    FOR there IN SELECT family FROM datasets WHERE workspace_id = place AND file_sha256 = content UNION SELECT family FROM family_files WHERE workspace_id = place AND file_sha256 = content LOOP
        PERFORM ast_same_family(here, there);
    END LOOP;
    INSERT INTO family_files (workspace_id, file_sha256, family) VALUES (place, content, here) ON CONFLICT DO NOTHING;
    UPDATE datasets SET in_table = true WHERE workspace_id = place AND file_sha256 = content;
END $$;

-- For whoever gives a regular table a file, after the file was added to it. p_found: the private columns that the app found in it by itself, in
-- any of its versions. p_columns: the names of its columns now, so that a mark goes on also when the file that had it was deleted.
CREATE FUNCTION ast_file_arrived(p_feed uuid, p_dataset uuid, p_found text[], p_columns text[]) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE marked text[];
BEGIN
    IF NOT ast_may_change() OR NOT EXISTS (SELECT 1 FROM feed_files WHERE feed_id = p_feed AND dataset_id = p_dataset AND workspace_id = ast_current_workspace()) THEN RETURN false; END IF;
    PERFORM ast_family_lock();
    PERFORM ast_into_family(p_feed, p_dataset);
    PERFORM ast_share_private((SELECT family FROM feeds WHERE id = p_feed), ast_joined((SELECT array_agg(ast_name_hash(c)) FROM unnest(p_found) c), '{}'),
                              ast_joined((SELECT array_agg(ast_name_hash(r.name)) FROM dataset_column_rules r WHERE r.dataset_id = p_dataset AND r.private), '{}'));
    SELECT marked_private INTO marked FROM feeds WHERE id = p_feed;
    INSERT INTO dataset_column_rules (dataset_id, name, private) SELECT p_dataset, c, true FROM (SELECT DISTINCT unnest(p_columns) AS c) x WHERE ast_name_hash(c) = ANY (marked) ON CONFLICT DO NOTHING;
    RETURN true;
END $$;

-- The app looked for private columns in this version and found these (SHA-256 of their names).
CREATE FUNCTION ast_looked_at(p_dataset uuid, p_version text, p_found text[]) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE mine datasets%ROWTYPE;
BEGIN
    IF ast_workspace_role() IS NULL THEN RETURN; END IF;
    PERFORM ast_family_lock();
    SELECT * INTO mine FROM datasets WHERE id = p_dataset AND workspace_id = ast_current_workspace();
    IF NOT FOUND THEN RETURN; END IF;
    UPDATE datasets SET looked_at = p_version WHERE id = p_dataset AND looked_at IS DISTINCT FROM p_version;
    IF NOT mine.known_private @> p_found THEN PERFORM ast_share_private(mine.family, p_found, '{}'); END IF;
END $$;

-- The files that belong together with this one, or that it was made from, and have a version in which nobody looked yet.
CREATE FUNCTION ast_not_looked_at(p_dataset uuid) RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH RECURSIVE kin (id) AS (
        SELECT id FROM datasets WHERE id = p_dataset AND workspace_id = ast_current_workspace()
        UNION SELECT n.id FROM kin k CROSS JOIN LATERAL (
            SELECT o.id FROM datasets d JOIN datasets o ON o.family = d.family WHERE d.id = k.id UNION ALL SELECT o.id FROM dataset_sources s JOIN datasets o ON o.family = s.family WHERE s.dataset_id = k.id) n)
    SELECT d.id FROM kin JOIN datasets d ON d.id = kin.id WHERE d.workspace_id = ast_current_workspace() AND d.id <> p_dataset AND d.known_private = '{}' AND d.looked_at IS DISTINCT FROM ast_version_now(d.id)
$$;

-- For whoever saves a join as a dataset, also when that dataset is there already.
CREATE FUNCTION ast_made_from(p_sha256 text, p_name text, p_sources uuid[], p_people boolean) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE made uuid; its uuid;
BEGIN
    IF NOT ast_may_change() THEN RETURN; END IF;
    PERFORM ast_family_lock();
    SELECT id, family INTO made, its FROM datasets WHERE workspace_id = ast_current_workspace() AND file_sha256 = p_sha256 AND name = p_name;
    IF NOT FOUND THEN RETURN; END IF;
    INSERT INTO dataset_sources (dataset_id, source_id, family)
        SELECT made, d.id, d.family FROM datasets d WHERE d.id = ANY (p_sources) AND d.workspace_id = ast_current_workspace() AND d.id <> made
        UNION SELECT made, s.source_id, s.family FROM dataset_sources s JOIN datasets d ON d.id = s.dataset_id WHERE d.id = ANY (p_sources) AND d.workspace_id = ast_current_workspace() AND s.source_id <> made ON CONFLICT DO NOTHING;
    IF p_people OR EXISTS (SELECT 1 FROM datasets WHERE id = ANY (p_sources) AND known_private <> '{}') THEN
        UPDATE datasets SET from_people = true WHERE id = made;
        PERFORM ast_share_private(its, ARRAY[ast_name_hash('(made from a file about people)')], '{}');
    END IF;
END $$;

-- A column that is marked as private later on.
CREATE FUNCTION ast_mark_is_shared() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_share_private(d.family, '{}', ARRAY[ast_name_hash(NEW.name)]) FROM datasets d WHERE d.id = NEW.dataset_id;
    RETURN NULL;
END $$;
CREATE TRIGGER column_rules_shared AFTER INSERT OR UPDATE ON dataset_column_rules FOR EACH ROW WHEN (NEW.private) EXECUTE FUNCTION ast_mark_is_shared();

-- The content of a file is uploaded again, under another name or after a deletion: it belongs together with the first one.
CREATE FUNCTION ast_known_content() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE its uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7215041, hashtext(NEW.workspace_id::text));         -- as ast_family_lock(): the first one may be arriving in a table just now
    SELECT family INTO its FROM family_files WHERE workspace_id = NEW.workspace_id AND file_sha256 = NEW.file_sha256;
    NEW.in_table := its IS NOT NULL;
    IF its IS NULL THEN SELECT family, in_table INTO its, NEW.in_table FROM datasets WHERE workspace_id = NEW.workspace_id AND file_sha256 = NEW.file_sha256 LIMIT 1; END IF;
    NEW.in_table := coalesce(NEW.in_table, false);
    IF its IS NOT NULL THEN
        NEW.family := its;
        SELECT ast_joined(array_agg(x), '{}') INTO NEW.known_private FROM (SELECT unnest(known_private) FROM feeds WHERE family = its UNION SELECT unnest(known_private) FROM datasets WHERE family = its) t (x);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER datasets_known_content BEFORE INSERT ON datasets FOR EACH ROW EXECUTE FUNCTION ast_known_content();

-- Nothing is kept of a family that has neither files nor regular tables any more.
CREATE FUNCTION ast_family_gone() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM datasets WHERE family = OLD.family) AND NOT EXISTS (SELECT 1 FROM feeds WHERE family = OLD.family) THEN
        DELETE FROM outside_first WHERE family = OLD.family;
        DELETE FROM family_files WHERE family = OLD.family;
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER datasets_family_gone AFTER DELETE ON datasets FOR EACH ROW EXECUTE FUNCTION ast_family_gone();
CREATE TRIGGER feeds_family_gone AFTER DELETE ON feeds FOR EACH ROW EXECUTE FUNCTION ast_family_gone();

-- ── what was given ──────────────────────────────────────────────────────────
-- Whether this file, in this version, may give figures about people: 'yes', 'other' (another one was first), 'changed' (it is on another version now)
-- or 'nobody' (no member any more). p_take: it is asked now.
CREATE FUNCTION ast_outside_first(p_dataset uuid, p_version text, p_take boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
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
    IF NOT FOUND OR NOT mine.in_table OR (was.version = p_version AND (was.dataset_id = p_dataset OR p_version = 'original' AND was.file_sha256 = mine.file_sha256)) THEN RETURN 'yes'; END IF;
    RETURN 'other';
END $$;

CREATE FUNCTION ast_outside_columns(p_dataset uuid, p_version text, p_figure text, p_columns text[]) RETURNS text[] LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE left_over text[]; content text;
BEGIN
    SELECT file_sha256 INTO content FROM datasets WHERE id = p_dataset AND workspace_id = ast_current_workspace();
    IF ast_workspace_role() IS NULL OR content IS NULL THEN RETURN '{}'; END IF;
    PERFORM ast_family_lock();
    INSERT INTO outside_columns AS c (dataset_id, version, figure, columns) VALUES (p_dataset, p_version, p_figure, p_columns)
        ON CONFLICT (dataset_id, version, figure) DO UPDATE SET columns = ARRAY(SELECT unnest(c.columns) INTERSECT SELECT unnest(EXCLUDED.columns));
    -- what was asked about the same file under another name counts too
    SELECT coalesce(array_agg(x), '{}') INTO left_over FROM unnest(p_columns) x WHERE NOT EXISTS (
        SELECT 1 FROM outside_columns c JOIN datasets d ON d.id = c.dataset_id WHERE c.version = p_version AND c.figure = p_figure AND NOT x = ANY (c.columns)
            AND (c.dataset_id = p_dataset OR p_version = 'original' AND d.workspace_id = ast_current_workspace() AND d.file_sha256 = content));
    RETURN left_over;
END $$;

-- ── words of the team ───────────────────────────────────────────────────────
-- From the first regular table, metric, dashboard or remembered word on, also after it was deleted.
ALTER TABLE workspaces ADD COLUMN own_words boolean NOT NULL DEFAULT false;
CREATE FUNCTION ast_has_own_words() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE workspaces SET own_words = true WHERE id = NEW.workspace_id AND NOT own_words;
    RETURN NULL;
END $$;
CREATE TRIGGER own_words AFTER INSERT ON feeds FOR EACH ROW EXECUTE FUNCTION ast_has_own_words();
CREATE TRIGGER own_words AFTER INSERT ON metrics FOR EACH ROW EXECUTE FUNCTION ast_has_own_words();
CREATE TRIGGER own_words AFTER INSERT ON dashboards FOR EACH ROW EXECUTE FUNCTION ast_has_own_words();
CREATE TRIGGER own_words AFTER INSERT ON memory_entries FOR EACH ROW EXECUTE FUNCTION ast_has_own_words();

-- ── what was there before ───────────────────────────────────────────────────
UPDATE workspaces w SET own_words = true WHERE EXISTS (SELECT 1 FROM feeds WHERE workspace_id = w.id) OR EXISTS (SELECT 1 FROM metrics WHERE workspace_id = w.id)
    OR EXISTS (SELECT 1 FROM dashboards WHERE workspace_id = w.id) OR EXISTS (SELECT 1 FROM memory_entries WHERE workspace_id = w.id);
DO $$
DECLARE f record;
BEGIN
    FOR f IN SELECT a.family AS here, b.family AS there FROM datasets a JOIN datasets b ON b.workspace_id = a.workspace_id AND b.file_sha256 = a.file_sha256 AND b.id > a.id LOOP
        IF EXISTS (SELECT 1 FROM datasets WHERE family = f.here) THEN PERFORM ast_same_family(f.here, f.there); END IF;      -- else another pair puts them together
    END LOOP;
    FOR f IN SELECT feed_id, dataset_id FROM feed_files ORDER BY added_at LOOP
        PERFORM ast_into_family(f.feed_id, f.dataset_id);
    END LOOP;
    PERFORM ast_share_private(d.family, '{}', ARRAY[ast_name_hash(r.name)]) FROM dataset_column_rules r JOIN datasets d ON d.id = r.dataset_id WHERE r.private;
END $$;
-- A dataset from a join: where it came from may be gone, so in doubt it is about people.
UPDATE datasets SET from_people = true, known_private = ast_joined(known_private, ARRAY[ast_name_hash('(made from a file about people)')]) WHERE origin_result_id IS NOT NULL OR source = 'join';

REVOKE EXECUTE ON FUNCTION ast_name_hash(text), ast_joined(text[], text[]), ast_family_lock(), ast_version_now(uuid), ast_share_private(uuid, text[], text[]), ast_same_family(uuid, uuid), ast_into_family(uuid, uuid),
    ast_file_arrived(uuid, uuid, text[], text[]), ast_looked_at(uuid, text, text[]), ast_not_looked_at(uuid), ast_made_from(text, text, uuid[], boolean), ast_mark_is_shared(), ast_known_content(), ast_family_gone(),
    ast_outside_first(uuid, text, boolean), ast_outside_columns(uuid, text, text, text[]), ast_has_own_words() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_family_lock(), ast_version_now(uuid), ast_file_arrived(uuid, uuid, text[], text[]), ast_looked_at(uuid, text, text[]), ast_not_looked_at(uuid), ast_made_from(text, text, uuid[], boolean),
    ast_outside_first(uuid, text, boolean), ast_outside_columns(uuid, text, text, text[]) TO ast_app;
