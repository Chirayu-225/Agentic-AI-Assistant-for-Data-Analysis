-- The app's only way to the audit entries (step 5). It has no right on the table itself: it adds an entry, reads the entries of
-- the user named in the transaction, and asks for totals. Each function runs with the owner's rights.
--
-- hash = SHA-256 of: the hash before it, the entry's number, the SHA-256 of its salted detail, its body. The detail itself is
-- not in it, so erasing the detail and its salt leaves the chain whole. created_at, actor and dataset_id are copies of what the
-- body says, made here and compared again by ast_audit_verify().

CREATE FUNCTION ast_audit_hash(p_prev text, p_seq bigint, p_detail_sha256 text, p_body text) RETURNS text LANGUAGE sql IMMUTABLE
    SET search_path = pg_catalog, pg_temp AS $$
    SELECT encode(sha256(convert_to(p_prev || E'\n' || p_seq || E'\n' || coalesce(p_detail_sha256, '-') || E'\n' || p_body, 'UTF8')), 'hex')
$$;

CREATE FUNCTION ast_audit_detail_hash(p_salt bytea, p_detail text) RETURNS text LANGUAGE sql IMMUTABLE
    SET search_path = pg_catalog, pg_temp AS $$ SELECT encode(sha256(p_salt || convert_to(p_detail, 'UTF8')), 'hex') $$;

-- Adds one entry. The lock is held until the end of the transaction, so writers in any number of processes take turns and each
-- sees the entry before its own.
CREATE FUNCTION ast_audit_append(p_body text, p_detail text) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    said     json := p_body::json;
    v_actor  uuid := (said ->> 'actor')::uuid;
    v_salt   bytea := CASE WHEN p_detail IS NOT NULL THEN uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()) END;
    v_sha    text := ast_audit_detail_hash(v_salt, p_detail);
    v_seq    bigint;
    v_prev   text;
BEGIN
    IF said ->> 'event' IS NULL OR said ->> 'ts' IS NULL THEN RAISE EXCEPTION 'an audit entry needs an event and a time'; END IF;
    IF EXISTS (SELECT 1 FROM users WHERE id = v_actor) THEN RAISE EXCEPTION 'an audit entry names a user by the audit name only'; END IF;
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT seq, hash INTO v_seq, v_prev FROM audit_entries ORDER BY seq DESC LIMIT 1;
    v_seq := coalesce(v_seq, 0) + 1;
    v_prev := coalesce(v_prev, 'GENESIS');
    INSERT INTO audit_entries (seq, created_at, actor, dataset_id, body, detail, detail_salt, detail_sha256, prev, hash)
        VALUES (v_seq, to_timestamp((said ->> 'ts')::float8), v_actor, (said ->> 'dataset_id')::uuid, p_body, p_detail, v_salt, v_sha,
                v_prev, ast_audit_hash(v_prev, v_seq, v_sha, p_body));
    RETURN v_seq;
END $$;

-- The number of the new entry, or NULL while the chain has no first entry yet.
CREATE FUNCTION ast_audit_write(p_body text, p_detail text) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM audit_entries) THEN RETURN NULL; END IF;
    RETURN ast_audit_append(p_body, p_detail);
END $$;

-- The first entry, which says what the log files before it were. Does nothing when there is one, also when two processes try.
CREATE FUNCTION ast_audit_start(p_body text) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF EXISTS (SELECT 1 FROM audit_entries) THEN RETURN NULL; END IF;
    RETURN ast_audit_append(p_body, NULL);
END $$;

-- What an entry is about: its event, and for a request also which one.
CREATE FUNCTION ast_audit_kind(p_body text) RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT CASE WHEN b ->> 'event' = 'request' THEN 'request ' || coalesce(b ->> 'method', '') || ' ' || coalesce(b ->> 'path', '') ELSE b ->> 'event' END
    FROM (SELECT p_body::json AS b) x
$$;

-- The entries of the user named in the transaction, the newest first, with how many there are. No user: none.
CREATE FUNCTION ast_my_activity(p_kinds text[], p_limit integer, p_offset integer)
    RETURNS TABLE (seq bigint, created_at timestamptz, body text, detail text, erased boolean, total bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.seq, e.created_at, e.body, e.detail, e.detail IS NULL AND e.detail_sha256 IS NOT NULL, count(*) OVER ()
    FROM audit_entries e
    WHERE e.actor = (SELECT u.audit_actor FROM users u WHERE u.id = ast_current_user()) AND ast_audit_kind(e.body) = ANY (p_kinds)
    ORDER BY e.seq DESC LIMIT least(greatest(p_limit, 0), 20000) OFFSET greatest(p_offset, 0)
$$;

-- Recomputes the whole chain. Says where it breaks first, and nothing of what the entries say.
CREATE FUNCTION ast_audit_verify(OUT ok boolean, OUT entries bigint, OUT erased bigint, OUT first_bad bigint, OUT reason text, OUT last_hash text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    e audit_entries;
    said json;
BEGIN
    ok := true; entries := 0; erased := 0; last_hash := 'GENESIS';
    FOR e IN SELECT * FROM audit_entries ORDER BY seq LOOP
        IF e.seq <> entries + 1 OR e.prev <> last_hash THEN
            reason := 'an entry was removed, added or moved';
        ELSIF e.hash <> ast_audit_hash(e.prev, e.seq, e.detail_sha256, e.body) THEN
            reason := 'the entry was changed';
        ELSIF e.detail IS NOT NULL AND ast_audit_detail_hash(e.detail_salt, e.detail) IS DISTINCT FROM e.detail_sha256 THEN
            reason := 'the detail of the entry was changed';
        ELSE
            said := e.body::json;
            IF (e.created_at, e.actor, e.dataset_id) IS DISTINCT FROM
               (to_timestamp((said ->> 'ts')::float8), (said ->> 'actor')::uuid, (said ->> 'dataset_id')::uuid) THEN
                reason := 'the time, user or dataset of the entry was changed';
            END IF;
        END IF;
        IF reason IS NOT NULL THEN ok := false; first_bad := e.seq; RETURN; END IF;
        entries := entries + 1;
        last_hash := e.hash;
        IF e.detail IS NULL AND e.detail_sha256 IS NOT NULL THEN erased := erased + 1; END IF;
    END LOOP;
    reason := 'chain intact';
END $$;

CREATE FUNCTION ast_audit_counts() RETURNS TABLE (event text, entries bigint) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$ SELECT e.body::json ->> 'event', count(*) FROM audit_entries e GROUP BY 1 $$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_audit_write(text, text), ast_audit_start(text), ast_my_activity(text[], integer, integer), ast_audit_verify(),
    ast_audit_counts() TO ast_app;
