-- Document indexes in files of their own instead of Chroma (step S3).
-- index_id names the files of a document's current index: users/<user id>/index/<document id>/<index id>.npy and .json.
-- It is written last. Until then the document has its earlier index, or none (NULL).
ALTER TABLE documents ADD COLUMN index_id uuid;
GRANT UPDATE (index_id) ON documents TO ast_app;

-- As in 0007, and the document's index folder is noted. The user's old Chroma folder is still noted too: where it has not been
-- copied yet, it holds the text of the deleted document.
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
    INSERT INTO erasures (path) VALUES ('users/' || me || '/index/' || replace(p_document::text, '-', '')),
                                       ('users/' || me || '/chroma') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_details(p_document, v_name);
    DELETE FROM documents WHERE id = p_document AND user_id = me;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;
