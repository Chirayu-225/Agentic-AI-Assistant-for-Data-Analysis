-- The only way out for a user's rows. Each function runs with the owner's rights, so it checks the owner itself: it acts
-- for the user named in the transaction and for nobody else. Someone else's id and an unknown id both return false.
-- Files to remove are noted in erasures in the same transaction, so none is forgotten if the app stops halfway.

CREATE FUNCTION ast_erase_result(p_result uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := public.ast_current_user();
BEGIN
    INSERT INTO erasures (path) SELECT file_path FROM results WHERE id = p_result AND user_id = me AND file_path IS NOT NULL
        ON CONFLICT DO NOTHING;
    DELETE FROM results WHERE id = p_result AND user_id = me;
    RETURN FOUND;
END $$;

CREATE FUNCTION ast_erase_history(p_entry uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM history WHERE id = p_entry AND user_id = public.ast_current_user();
    RETURN FOUND;
END $$;

CREATE FUNCTION ast_erase_document(p_document uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM documents WHERE id = p_document AND user_id = public.ast_current_user();
    RETURN FOUND;
END $$;

-- A dataset goes with its versions, its history and every result made from it: they contain its data.
CREATE FUNCTION ast_erase_dataset(p_dataset uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := public.ast_current_user();
BEGIN
    PERFORM 1 FROM datasets WHERE id = p_dataset AND user_id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) SELECT file_path FROM dataset_versions WHERE dataset_id = p_dataset AND user_id = me
        ON CONFLICT DO NOTHING;
    PERFORM ast_erase_result(s.result_id) FROM result_sources s WHERE s.dataset_id = p_dataset AND s.user_id = me;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE dataset_id = p_dataset AND actor = (SELECT audit_actor FROM users WHERE id = me);
    DELETE FROM datasets WHERE id = p_dataset AND user_id = me;
    RETURN true;
END $$;

CREATE FUNCTION ast_erase_user() RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := public.ast_current_user();
BEGIN
    PERFORM 1 FROM users WHERE id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) VALUES ('users/' || me) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL WHERE actor = (SELECT audit_actor FROM users WHERE id = me);
    DELETE FROM users WHERE id = me;                    -- every table above follows
    RETURN true;
END $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_erase_result(uuid), ast_erase_history(uuid), ast_erase_document(uuid), ast_erase_dataset(uuid),
    ast_erase_user() TO ast_app;
