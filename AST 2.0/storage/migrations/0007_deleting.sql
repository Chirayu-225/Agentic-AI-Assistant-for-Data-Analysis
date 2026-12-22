-- Deleting for good (step 10). The functions of 0004 with what was still missing:
--   * an upload is noted for removal only when no other dataset or document of the user was made from it
--   * a deleted document notes its user's index folder, which is then built again from the documents that are left
--   * the details of audit entries about a document are found by its file name, because these entries carry no document id
--   * an entry that is written after its dataset, document or user was deleted is kept without its detail
-- Every function takes the lock that orders the audit entries first. So an entry is either there when the details are erased, or
-- it is written afterwards and finds that what it is about is gone.

-- Two steps on purpose: in one CASE the cast is worked out while planning, and fails for a text that is not JSON.
CREATE FUNCTION ast_detail_field(p_detail text, p_key text) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF p_detail IS NULL OR NOT p_detail IS JSON OBJECT THEN RETURN NULL; END IF;
    RETURN p_detail::json ->> p_key;
END $$;

-- Erases the details of the current user's entries about one dataset or document: those that carry its id, and those without any
-- id that carry its name now or a name its other entries have.
CREATE FUNCTION ast_erase_details(p_id uuid, p_name text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    who   uuid := (SELECT audit_actor FROM users WHERE id = ast_current_user());
    names text[];
BEGIN
    SELECT array_agg(DISTINCT n) INTO names FROM (
        SELECT left(p_name, 80) AS n
        UNION SELECT ast_detail_field(detail, 'filename') FROM audit_entries
              WHERE actor = who AND dataset_id = p_id) x WHERE n <> '';
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE actor = who AND detail IS NOT NULL AND (
            dataset_id = p_id OR position(p_id::text IN detail) > 0
            OR (dataset_id IS NULL AND ast_detail_field(detail, 'filename') = ANY (names)));
END $$;

-- Notes an upload for removal unless something of the user still uses it. A file's name is the first half of its SHA-256.
CREATE FUNCTION ast_note_upload(p_sha256 text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := ast_current_user();
BEGIN
    IF EXISTS (SELECT 1 FROM datasets WHERE user_id = me AND left(file_sha256, 32) = left(p_sha256, 32))
       OR EXISTS (SELECT 1 FROM documents WHERE user_id = me AND left(file_sha256, 32) = left(p_sha256, 32)) THEN RETURN; END IF;
    INSERT INTO erasures (path) VALUES ('users/' || me || '/uploads/' || left(p_sha256, 32) || '.bin') ON CONFLICT DO NOTHING;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_dataset(p_dataset uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me     uuid := ast_current_user();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM datasets WHERE id = p_dataset AND user_id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) SELECT file_path FROM dataset_versions
        WHERE dataset_id = p_dataset AND user_id = me AND NOT starts_with(file_path, 'users/' || me || '/uploads/') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_result(s.result_id) FROM result_sources s WHERE s.dataset_id = p_dataset AND s.user_id = me;
    PERFORM ast_erase_details(p_dataset, v_name);
    DELETE FROM datasets WHERE id = p_dataset AND user_id = me;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;

-- The document with its answers. The tables taken from it are datasets: the app deletes them in the same transaction.
CREATE OR REPLACE FUNCTION ast_erase_document(p_document uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me     uuid := ast_current_user();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM documents WHERE id = p_document AND user_id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) VALUES ('users/' || me || '/chroma') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_details(p_document, v_name);
    DELETE FROM documents WHERE id = p_document AND user_id = me;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_user() RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := ast_current_user();
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    PERFORM 1 FROM users WHERE id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    DELETE FROM erasures WHERE starts_with(path, 'users/' || me || '/');       -- the whole folder goes
    INSERT INTO erasures (path) VALUES ('users/' || me) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE actor = (SELECT audit_actor FROM users WHERE id = me) AND detail IS NOT NULL;
    DELETE FROM users WHERE id = me;                    -- every table with a user_id follows
    RETURN true;
END $$;

-- Whether an entry is about something that was deleted. Such an entry keeps its body and never gets a detail.
CREATE FUNCTION ast_is_deleted(p_actor uuid, p_dataset uuid, p_detail text) RETURNS boolean LANGUAGE plpgsql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_ids json;
BEGIN
    IF p_actor IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users WHERE audit_actor = p_actor AND NOT erasing) THEN RETURN true; END IF;
    IF p_dataset IS NOT NULL AND NOT EXISTS (SELECT 1 FROM datasets WHERE id = p_dataset) THEN RETURN true; END IF;
    IF p_detail IS NULL OR NOT p_detail IS JSON OBJECT THEN RETURN false; END IF;
    IF p_detail::json ->> 'document_id' IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM documents WHERE id::text = p_detail::json ->> 'document_id') THEN RETURN true; END IF;
    v_ids := p_detail::json -> 'dataset_ids';           -- a question across several datasets
    RETURN json_typeof(v_ids) = 'array' AND EXISTS (SELECT 1 FROM json_array_elements_text(v_ids) i
                                                    WHERE NOT EXISTS (SELECT 1 FROM datasets WHERE id::text = i));
END $$;

CREATE OR REPLACE FUNCTION ast_audit_append(p_body text, p_detail text) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    said     json := p_body::json;
    v_actor  uuid := (said ->> 'actor')::uuid;
    v_detail text;
    v_salt   bytea;
    v_sha    text;
    v_seq    bigint;
    v_prev   text;
BEGIN
    IF said ->> 'event' IS NULL OR said ->> 'ts' IS NULL THEN RAISE EXCEPTION 'an audit entry needs an event and a time'; END IF;
    IF EXISTS (SELECT 1 FROM users WHERE id = v_actor) THEN RAISE EXCEPTION 'an audit entry names a user by the audit name only'; END IF;
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_is_deleted(v_actor, (said ->> 'dataset_id')::uuid, p_detail) THEN v_detail := p_detail; END IF;
    IF ast_detail_field(v_detail, 'document_id') IS NOT NULL THEN       -- only for the check above: it is not kept
        v_detail := nullif((v_detail::jsonb - 'document_id')::text, '{}');
    END IF;
    v_salt := CASE WHEN v_detail IS NOT NULL THEN uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()) END;
    v_sha := ast_audit_detail_hash(v_salt, v_detail);
    SELECT seq, hash INTO v_seq, v_prev FROM audit_entries ORDER BY seq DESC LIMIT 1;
    v_seq := coalesce(v_seq, 0) + 1;
    v_prev := coalesce(v_prev, 'GENESIS');
    INSERT INTO audit_entries (seq, created_at, actor, dataset_id, body, detail, detail_salt, detail_sha256, prev, hash)
        VALUES (v_seq, to_timestamp((said ->> 'ts')::float8), v_actor, (said ->> 'dataset_id')::uuid, p_body, v_detail, v_salt, v_sha,
                v_prev, ast_audit_hash(v_prev, v_seq, v_sha, p_body));
    RETURN v_seq;
END $$;

REVOKE EXECUTE ON FUNCTION ast_detail_field(text, text), ast_erase_details(uuid, text), ast_note_upload(text),
    ast_is_deleted(uuid, uuid, text) FROM PUBLIC;
