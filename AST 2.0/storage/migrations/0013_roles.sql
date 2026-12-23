-- Roles (step A2 of docs/design/scale-enterprise.md). A transaction names a person (ast.user_id) and a workspace (ast.workspace_id).
-- The browser only wishes for a workspace: the role is looked up here, in every transaction. No role, no rows.
--   read           any member
--   add, change    editor and owner
--   delete         only through the functions below: an owner everything, an editor what that person added

CREATE FUNCTION ast_current_workspace() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('ast.workspace_id', true), '')::uuid $$;
CREATE FUNCTION ast_workspace_role() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT m.role FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id AND NOT w.erasing
        WHERE m.workspace_id = ast_current_workspace() AND m.user_id = ast_current_user()
$$;
CREATE FUNCTION ast_may_change() RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(ast_workspace_role() IN ('owner', 'editor'), false)
$$;
GRANT EXECUTE ON FUNCTION ast_current_workspace(), ast_workspace_role(), ast_may_change() TO ast_app;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results', 'result_sources', 'jobs', 'job_results'] LOOP
        EXECUTE format('DROP POLICY own_rows ON %I', t);
        EXECUTE format('CREATE POLICY members_read ON %I FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL)', t);
        EXECUTE format('CREATE POLICY editors_add ON %I FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
        EXECUTE format('CREATE POLICY editors_change ON %I FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())) '
                       'WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()))', t);
    END LOOP;
END $$;
-- A person sees the workspaces they are in, and who else is in the one that is open.
DROP POLICY own_rows ON workspaces;
DROP POLICY own_rows ON workspace_members;
CREATE POLICY members_read ON workspaces FOR SELECT USING (EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = id AND m.user_id = ast_current_user()));
CREATE POLICY members_read ON workspace_members FOR SELECT USING (
    user_id = ast_current_user() OR (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL));

-- ── members ─────────────────────────────────────────────────────────────────
-- The app has no right to change these tables. Each function says how it went: 'done', or why nothing was changed.

CREATE FUNCTION ast_cancel_jobs(p_person uuid, p_workspace uuid) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE d uuid;
BEGIN
    FOR d IN SELECT document_id FROM jobs WHERE created_by = p_person AND (p_workspace IS NULL OR workspace_id = p_workspace)
             AND status IN ('waiting', 'running') AND document_id IS NOT NULL ORDER BY document_id LOOP
        UPDATE documents SET status = CASE WHEN index_id IS NULL THEN 'interrupted' ELSE 'ready' END WHERE id = d AND status = 'indexing';
    END LOOP;
    UPDATE jobs SET status = 'cancelled', ended_at = clock_timestamp(), lease_until = NULL
        WHERE created_by = p_person AND (p_workspace IS NULL OR workspace_id = p_workspace) AND status IN ('waiting', 'running');
END $$;

CREATE FUNCTION ast_make_workspace(p_name text) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me   uuid := ast_current_user();
    made uuid;
BEGIN
    PERFORM 1 FROM users WHERE id = me AND NOT erasing FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF (SELECT count(*) FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id WHERE m.user_id = me AND m.role = 'owner' AND w.kind = 'team') >= 20 THEN
        RETURN NULL;
    END IF;
    INSERT INTO workspaces (name, kind) VALUES (btrim(p_name), 'team') RETURNING id INTO made;
    INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (made, me, 'owner');
    RETURN made;
END $$;

-- The workspace's row is locked first, so two owners cannot both step down at the same moment.
CREATE FUNCTION ast_lock_team() RETURNS uuid LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT id FROM workspaces WHERE id = ast_current_workspace() AND kind = 'team' AND NOT erasing FOR UPDATE
$$;
CREATE FUNCTION ast_is_last_owner(p_workspace uuid, p_person uuid) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM workspace_members WHERE workspace_id = p_workspace AND user_id = p_person AND role = 'owner')
       AND NOT EXISTS (SELECT 1 FROM workspace_members WHERE workspace_id = p_workspace AND user_id <> p_person AND role = 'owner')
$$;

CREATE FUNCTION ast_set_role(p_person uuid, p_role text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE team uuid := ast_lock_team();
BEGIN
    IF team IS NULL OR ast_workspace_role() IS DISTINCT FROM 'owner' OR p_role IS NULL OR p_role NOT IN ('owner', 'editor', 'viewer') THEN RETURN 'not allowed'; END IF;
    IF p_role <> 'owner' AND ast_is_last_owner(team, p_person) THEN RETURN 'last owner'; END IF;
    UPDATE workspace_members SET role = p_role WHERE workspace_id = team AND user_id = p_person;
    IF NOT FOUND THEN RETURN 'no member'; END IF;
    IF p_role = 'viewer' THEN PERFORM ast_cancel_jobs(p_person, team); END IF;
    RETURN 'done';
END $$;

CREATE FUNCTION ast_remove_member(p_person uuid) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    team uuid := ast_lock_team();
    mine text := ast_workspace_role();
BEGIN
    IF team IS NULL OR mine IS NULL OR (mine <> 'owner' AND p_person IS DISTINCT FROM ast_current_user()) THEN RETURN 'not allowed'; END IF;
    IF ast_is_last_owner(team, p_person) THEN RETURN 'last owner'; END IF;
    DELETE FROM workspace_members WHERE workspace_id = team AND user_id = p_person;
    IF NOT FOUND THEN RETURN 'no member'; END IF;
    PERFORM ast_cancel_jobs(p_person, team);
    RETURN 'done';
END $$;

CREATE FUNCTION ast_rename_workspace(p_name text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE team uuid := ast_lock_team();
BEGIN
    IF team IS NULL OR ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    UPDATE workspaces SET name = btrim(p_name) WHERE id = team;
    RETURN 'done';
END $$;
GRANT EXECUTE ON FUNCTION ast_make_workspace(text), ast_set_role(uuid, text), ast_remove_member(uuid), ast_rename_workspace(text) TO ast_app;

-- ── what the app must know without a person: at start-up, and for locks ─────
CREATE FUNCTION ast_workspace_state(p_workspace uuid) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT CASE WHEN erasing THEN 'erasing' ELSE 'there' END FROM workspaces WHERE id = p_workspace
$$;
-- The files that belong to a workspace, as paths inside its folder: hashes and random numbers, no name and no content.
CREATE FUNCTION ast_recorded_files(p_workspace uuid) RETURNS TABLE (path text) LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT 'uploads/' || left(file_sha256, 32) || '.bin' FROM datasets WHERE workspace_id = p_workspace
    UNION SELECT 'uploads/' || left(file_sha256, 32) || '.bin' FROM documents WHERE workspace_id = p_workspace
    UNION SELECT 'versions/' || split_part(file_path, '/', 4) FROM dataset_versions WHERE workspace_id = p_workspace AND split_part(file_path, '/', 3) = 'versions'
    UNION SELECT 'results/' || split_part(file_path, '/', 4) FROM results WHERE workspace_id = p_workspace AND file_path IS NOT NULL
    UNION SELECT 'index/' || replace(id::text, '-', '') || coalesce('/' || replace(index_id::text, '-', ''), '') FROM documents WHERE workspace_id = p_workspace
$$;
GRANT EXECUTE ON FUNCTION ast_workspace_state(uuid), ast_recorded_files(uuid) TO ast_app;

-- ── audit entries say in which team something was done ──────────────────────
-- Nothing is said of a personal workspace: its id is the user's id, which no audit entry may hold. Old entries stay as they are.
ALTER TABLE audit_entries ADD COLUMN workspace_id uuid;
CREATE INDEX audit_entries_by_workspace ON audit_entries (workspace_id) WHERE workspace_id IS NOT NULL;
CREATE OR REPLACE FUNCTION ast_only_erase_detail() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.detail IS NULL AND NEW.detail_salt IS NULL
       AND (NEW.seq, NEW.created_at, NEW.actor, NEW.dataset_id, NEW.workspace_id, NEW.body, NEW.detail_sha256, NEW.prev, NEW.hash)
           IS NOT DISTINCT FROM (OLD.seq, OLD.created_at, OLD.actor, OLD.dataset_id, OLD.workspace_id, OLD.body, OLD.detail_sha256, OLD.prev, OLD.hash)
    THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'audit_entries rows are immutable';
END $$;
-- Whether an entry is about something that was deleted: now looked up in the workspace of the entry only. Otherwise the entry would show
-- whether an id exists somewhere else. An entry without a team is about the person's own workspace.
DROP FUNCTION ast_is_deleted(uuid, uuid, text);
CREATE FUNCTION ast_is_deleted(p_actor uuid, p_team uuid, p_dataset uuid, p_detail text) RETURNS boolean LANGUAGE plpgsql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_ids   json;
    v_place uuid := coalesce(p_team, (SELECT id FROM users WHERE audit_actor = p_actor));
BEGIN
    IF p_actor IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users WHERE audit_actor = p_actor AND NOT erasing) THEN RETURN true; END IF;
    IF p_dataset IS NOT NULL AND NOT EXISTS (SELECT 1 FROM datasets WHERE id = p_dataset AND workspace_id = v_place) THEN RETURN true; END IF;
    IF p_detail IS NULL OR NOT p_detail IS JSON OBJECT THEN RETURN false; END IF;
    IF p_detail::json ->> 'document_id' IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM documents WHERE id::text = p_detail::json ->> 'document_id' AND workspace_id = v_place) THEN RETURN true; END IF;
    v_ids := p_detail::json -> 'dataset_ids';           -- a question across several datasets
    RETURN json_typeof(v_ids) = 'array' AND EXISTS (SELECT 1 FROM json_array_elements_text(v_ids) i
                                                    WHERE NOT EXISTS (SELECT 1 FROM datasets WHERE id::text = i AND workspace_id = v_place));
END $$;
REVOKE EXECUTE ON FUNCTION ast_is_deleted(uuid, uuid, uuid, text) FROM PUBLIC;
CREATE OR REPLACE FUNCTION ast_audit_append(p_body text, p_detail text) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    said     json := p_body::json;
    v_actor  uuid := (said ->> 'actor')::uuid;
    v_team   uuid := (said ->> 'workspace_id')::uuid;
    v_detail text;
    v_salt   bytea;
    v_sha    text;
    v_seq    bigint;
    v_prev   text;
BEGIN
    IF said ->> 'event' IS NULL OR said ->> 'ts' IS NULL THEN RAISE EXCEPTION 'an audit entry needs an event and a time'; END IF;
    IF EXISTS (SELECT 1 FROM users WHERE id IN (v_actor, v_team)) THEN RAISE EXCEPTION 'an audit entry names a user by the audit name only'; END IF;
    PERFORM pg_advisory_xact_lock(7215002);
    IF NOT ast_is_deleted(v_actor, v_team, (said ->> 'dataset_id')::uuid, p_detail)
       AND (v_team IS NULL OR EXISTS (SELECT 1 FROM workspaces WHERE id = v_team AND NOT erasing)) THEN v_detail := p_detail; END IF;
    IF ast_detail_field(v_detail, 'document_id') IS NOT NULL THEN       -- only for the check above: it is not kept
        v_detail := nullif((v_detail::jsonb - 'document_id')::text, '{}');
    END IF;
    v_salt := CASE WHEN v_detail IS NOT NULL THEN uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()) END;
    v_sha := ast_audit_detail_hash(v_salt, v_detail);
    SELECT seq, hash INTO v_seq, v_prev FROM audit_entries ORDER BY seq DESC LIMIT 1;
    v_seq := coalesce(v_seq, 0) + 1;
    v_prev := coalesce(v_prev, 'GENESIS');
    INSERT INTO audit_entries (seq, created_at, actor, dataset_id, workspace_id, body, detail, detail_salt, detail_sha256, prev, hash)
        VALUES (v_seq, to_timestamp((said ->> 'ts')::float8), v_actor, (said ->> 'dataset_id')::uuid, v_team, p_body, v_detail, v_salt, v_sha,
                v_prev, ast_audit_hash(v_prev, v_seq, v_sha, p_body));
    RETURN v_seq;
END $$;
CREATE OR REPLACE FUNCTION ast_audit_verify(OUT ok boolean, OUT entries bigint, OUT erased bigint, OUT first_bad bigint, OUT reason text, OUT last_hash text)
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
            IF (e.created_at, e.actor, e.dataset_id, e.workspace_id) IS DISTINCT FROM (to_timestamp((said ->> 'ts')::float8), (said ->> 'actor')::uuid,
                (said ->> 'dataset_id')::uuid, (said ->> 'workspace_id')::uuid) THEN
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

-- ── deleting ────────────────────────────────────────────────────────────────
CREATE FUNCTION ast_folder(p_workspace uuid) RETURNS text LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT CASE kind WHEN 'personal' THEN 'users/' ELSE 'workspaces/' END || id FROM workspaces WHERE id = p_workspace
$$;
-- Whether the person of this transaction may delete this item: the owner every one, an editor what that person added.
CREATE FUNCTION ast_may_erase(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true WHEN 'editor' THEN x.created_by = ast_current_user() ELSE false END FROM (
        SELECT workspace_id, created_by FROM datasets WHERE p_kind = 'dataset' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM documents WHERE p_kind = 'document' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM history WHERE p_kind = 'history' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM results WHERE p_kind = 'result' AND id = p_id) x
        WHERE x.workspace_id = ast_current_workspace()), false)
$$;
GRANT EXECUTE ON FUNCTION ast_may_erase(text, uuid) TO ast_app;

-- Takes a result away with its file. Not for the app: it does not ask who wants it.
CREATE FUNCTION ast_drop_result(p_result uuid) RETURNS boolean LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    INSERT INTO erasures (path) SELECT file_path FROM results WHERE id = p_result AND file_path IS NOT NULL ON CONFLICT DO NOTHING;
    DELETE FROM results WHERE id = p_result;
    RETURN FOUND;
END $$;
CREATE OR REPLACE FUNCTION ast_erase_result(p_result uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT ast_may_erase('result', p_result) THEN RETURN false; END IF;
    RETURN ast_drop_result(p_result);
END $$;
CREATE OR REPLACE FUNCTION ast_erase_history(p_entry uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT ast_may_erase('history', p_entry) THEN RETURN false; END IF;
    DELETE FROM history WHERE id = p_entry AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
-- In a team the details go from the entries of every member. In a personal workspace they are those of its user, outside any team.
CREATE OR REPLACE FUNCTION ast_erase_details(p_id uuid, p_name text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    team  uuid := (SELECT id FROM workspaces WHERE id = ast_current_workspace() AND kind = 'team');
    who   uuid := (SELECT audit_actor FROM users WHERE id = ast_current_user());
    names text[];
BEGIN
    SELECT array_agg(DISTINCT n) INTO names FROM (
        SELECT left(p_name, 80) AS n
        UNION SELECT ast_detail_field(detail, 'filename') FROM audit_entries WHERE dataset_id = p_id) x WHERE n <> '';
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE detail IS NOT NULL AND (workspace_id = team OR (team IS NULL AND workspace_id IS NULL AND actor = who)) AND (
            dataset_id = p_id OR position(p_id::text IN detail) > 0
            OR (dataset_id IS NULL AND ast_detail_field(detail, 'filename') = ANY (names)));
END $$;
CREATE OR REPLACE FUNCTION ast_note_upload(p_sha256 text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE here uuid := ast_current_workspace();
BEGIN
    IF EXISTS (SELECT 1 FROM datasets WHERE workspace_id = here AND left(file_sha256, 32) = left(p_sha256, 32))
       OR EXISTS (SELECT 1 FROM documents WHERE workspace_id = here AND left(file_sha256, 32) = left(p_sha256, 32)) THEN RETURN; END IF;
    INSERT INTO erasures (path) VALUES (ast_folder(here) || '/uploads/' || left(p_sha256, 32) || '.bin') ON CONFLICT DO NOTHING;
END $$;
CREATE OR REPLACE FUNCTION ast_erase_dataset(p_dataset uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    here   uuid := ast_current_workspace();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM datasets WHERE id = p_dataset AND workspace_id = here FOR UPDATE;
    IF NOT FOUND OR NOT ast_may_erase('dataset', p_dataset) THEN RETURN false; END IF;
    INSERT INTO erasures (path) SELECT file_path FROM dataset_versions
        WHERE dataset_id = p_dataset AND workspace_id = here AND NOT starts_with(file_path, ast_folder(here) || '/uploads/') ON CONFLICT DO NOTHING;
    PERFORM ast_drop_result(s.result_id) FROM result_sources s WHERE s.dataset_id = p_dataset AND s.workspace_id = here;
    PERFORM ast_erase_details(p_dataset, v_name);
    DELETE FROM datasets WHERE id = p_dataset AND workspace_id = here;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;
CREATE OR REPLACE FUNCTION ast_erase_document(p_document uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    here   uuid := ast_current_workspace();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM documents WHERE id = p_document AND workspace_id = here FOR UPDATE;
    IF NOT FOUND OR NOT ast_may_erase('document', p_document) THEN RETURN false; END IF;
    INSERT INTO erasures (path) SELECT ast_folder(here) || '/index/' || replace(p_document::text, '-', '')
        UNION ALL SELECT 'users/' || here || '/chroma' WHERE EXISTS (SELECT 1 FROM workspaces WHERE id = here AND kind = 'personal') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_details(p_document, v_name);
    DELETE FROM documents WHERE id = p_document AND workspace_id = here;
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
    PERFORM ast_cancel_jobs(me, NULL);                  -- also those in teams
    DELETE FROM erasures WHERE starts_with(path, 'users/' || me || '/');       -- the whole folder goes
    INSERT INTO erasures (path) VALUES ('users/' || me) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE actor = (SELECT audit_actor FROM users WHERE id = me) AND detail IS NOT NULL;
    DELETE FROM users WHERE id = me;                    -- the personal workspace goes with it, and every table with a workspace_id
    RETURN true;
END $$;

-- ── jobs ────────────────────────────────────────────────────────────────────
-- A job is done for the person who started it, in its workspace, and only while that person may change things there.
CREATE OR REPLACE FUNCTION ast_waiting_jobs(p_lane text) RETURNS TABLE (job uuid, place bigint) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, row_number() OVER (ORDER BY w.round, w.served, w.created_at, w.id)
    FROM (SELECT j.id, j.created_at,
                 row_number() OVER (PARTITION BY j.created_by ORDER BY j.created_at, j.id)
                     + (SELECT count(*) FROM jobs r WHERE r.created_by = j.created_by AND r.lane = p_lane AND r.status = 'running') AS round,
                 coalesce((SELECT max(s.started_at) FROM jobs s WHERE s.created_by = j.created_by AND s.lane = p_lane), '-infinity') AS served
          FROM jobs j JOIN users u ON u.id = j.created_by AND NOT u.erasing JOIN workspaces o ON o.id = j.workspace_id AND NOT o.erasing
               JOIN workspace_members m ON m.workspace_id = j.workspace_id AND m.user_id = j.created_by AND m.role IN ('owner', 'editor')
          WHERE j.status = 'waiting' AND j.lane = p_lane) w
$$;
CREATE FUNCTION ast_my_waiting_jobs(p_lane text) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT count(*) FROM jobs WHERE created_by = ast_current_user() AND lane = p_lane AND status = 'waiting'
$$;
CREATE OR REPLACE FUNCTION ast_jobs_before(p_job uuid) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.place - 1 + (SELECT count(*) FROM jobs r WHERE r.lane = j.lane AND r.status = 'running' AND r.lease_until > clock_timestamp())
    FROM jobs j CROSS JOIN LATERAL ast_waiting_jobs(j.lane) w
    WHERE w.job = j.id AND j.id = p_job AND j.workspace_id = ast_current_workspace() AND ast_workspace_role() IS NOT NULL
$$;
DROP FUNCTION ast_take_job(integer, text, text[]);
CREATE FUNCTION ast_take_job(p_lease_s integer, p_lane text, p_kinds text[])
    RETURNS TABLE (job uuid, workspace uuid, person uuid, member_role text, job_kind text, document uuid, number integer, dataset uuid, job_settings jsonb)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    lost record;
    chosen uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7215003);
    FOR lost IN SELECT j.id, j.document_id FROM jobs j WHERE j.status = 'running' AND j.lease_until < clock_timestamp() LOOP
        PERFORM 1 FROM documents d WHERE d.id = lost.document_id FOR UPDATE;       -- the document first, as everywhere
        UPDATE jobs j SET crashes = j.crashes + 1, lease_until = NULL, stage = NULL, stage_done = NULL, stage_total = NULL,
                          status = CASE WHEN j.crashes < j.retries THEN 'waiting' ELSE 'interrupted' END,
                          ended_at = CASE WHEN j.crashes < j.retries THEN NULL ELSE clock_timestamp() END
            WHERE j.id = lost.id AND j.status = 'running' AND j.lease_until < clock_timestamp();
        UPDATE documents d SET status = CASE WHEN d.index_id IS NULL THEN 'interrupted' ELSE 'ready' END
            FROM jobs j WHERE j.id = lost.id AND j.status = 'interrupted' AND d.id = lost.document_id AND d.status = 'indexing';
    END LOOP;
    DELETE FROM jobs j WHERE j.ended_at < clock_timestamp() - interval '1 day' AND j.status NOT IN ('waiting', 'running')
        AND NOT (j.status = 'done' AND EXISTS (SELECT 1 FROM job_results a WHERE a.job_id = j.id)
                 AND NOT EXISTS (SELECT 1 FROM jobs n JOIN job_results a ON a.job_id = n.id
                                 WHERE n.workspace_id = j.workspace_id AND n.kind = j.kind AND n.status = 'done' AND n.created_at > j.created_at
                                   AND coalesce(n.document_id, n.dataset_id, n.workspace_id) = coalesce(j.document_id, j.dataset_id, j.workspace_id)));
    SELECT j.id INTO chosen FROM jobs j JOIN ast_waiting_jobs(p_lane) w ON w.job = j.id
        WHERE j.status = 'waiting' AND j.kind = ANY (p_kinds) AND (j.not_before IS NULL OR j.not_before <= clock_timestamp())
          AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.created_by = j.created_by AND r.lane = p_lane AND r.status = 'running')
        ORDER BY w.place LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
    RETURN QUERY UPDATE jobs j SET status = 'running', attempt = j.attempt + 1, started_at = clock_timestamp(), not_before = NULL,
                                   lease_until = clock_timestamp() + make_interval(secs => p_lease_s)
        WHERE j.id = chosen RETURNING j.id, j.workspace_id, j.created_by,
            (SELECT m.role FROM workspace_members m WHERE m.workspace_id = j.workspace_id AND m.user_id = j.created_by),
            j.kind, j.document_id, j.attempt, j.dataset_id, j.settings;
END $$;
GRANT EXECUTE ON FUNCTION ast_take_job(integer, text, text[]), ast_my_waiting_jobs(text) TO ast_app;
