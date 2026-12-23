-- Deleting with teams (step A4 of docs/design/scale-enterprise.md). A team is deleted like an account: marked, then its work is stopped,
-- then its rows go in one transaction that notes its folder, then the folder goes. A stop at any point is finished at the next start.

-- ── a team ──────────────────────────────────────────────────────────────────
-- An owner begins it, with the name of the team. From here on nobody has a role in it: ast_workspace_role() is empty while it is marked.
CREATE FUNCTION ast_begin_erase_team(p_name text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE team uuid := ast_lock_team();
BEGIN
    IF team IS NULL OR ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    IF (SELECT name FROM workspaces WHERE id = team) IS DISTINCT FROM p_name THEN RETURN 'wrong name'; END IF;
    UPDATE workspaces SET erasing = true WHERE id = team;
    RETURN 'done';
END $$;
CREATE FUNCTION ast_teams_being_erased() RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT id FROM workspaces WHERE kind = 'team' AND erasing ORDER BY id
$$;
-- Finishes only what an owner has begun, so nobody has to be asked again: the next start does it for no one in particular.
CREATE FUNCTION ast_erase_team(p_team uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    PERFORM 1 FROM workspaces WHERE id = p_team AND kind = 'team' AND erasing FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    DELETE FROM erasures WHERE starts_with(path, 'workspaces/' || p_team || '/');       -- the whole folder goes
    INSERT INTO erasures (path) VALUES ('workspaces/' || p_team) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL WHERE workspace_id = p_team AND detail IS NOT NULL;
    DELETE FROM workspaces WHERE id = p_team;           -- and every row that names it
    RETURN true;
END $$;

-- ── one item, in a team ─────────────────────────────────────────────────────
-- Whether colleagues of the person of this transaction have made something of this dataset or document: answers, results, cleaned versions.
CREATE FUNCTION ast_others_use(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_workspace_role() IS NOT NULL AND EXISTS (
        SELECT created_by FROM history WHERE workspace_id = ast_current_workspace()
            AND CASE p_kind WHEN 'dataset' THEN dataset_id = p_id WHEN 'document' THEN document_id = p_id ELSE false END AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT r.created_by FROM results r JOIN result_sources s ON s.result_id = r.id AND s.workspace_id = r.workspace_id
            WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND r.workspace_id = ast_current_workspace() AND r.created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT created_by FROM dataset_versions WHERE p_kind = 'dataset' AND dataset_id = p_id AND version_no > 1
            AND workspace_id = ast_current_workspace() AND created_by IS DISTINCT FROM ast_current_user())
$$;
-- As in 0013, and an editor cannot take the work of colleagues away with an item of their own: that is for an owner.
CREATE OR REPLACE FUNCTION ast_may_erase(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE ast_workspace_role() WHEN 'owner' THEN true
                                 WHEN 'editor' THEN x.created_by = ast_current_user() AND NOT ast_others_use(p_kind, p_id) ELSE false END FROM (
        SELECT workspace_id, created_by FROM datasets WHERE p_kind = 'dataset' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM documents WHERE p_kind = 'document' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM history WHERE p_kind = 'history' AND id = p_id
        UNION ALL SELECT workspace_id, created_by FROM results WHERE p_kind = 'result' AND id = p_id) x
        WHERE x.workspace_id = ast_current_workspace()), false)
$$;
-- As in 0013, but an entry of a colleague that names a file without an id keeps its detail while something else in the team, added by
-- somebody else, has that name: it may be about that. An owner may delete either, so for an owner the name alone is enough.
CREATE OR REPLACE FUNCTION ast_erase_details(p_id uuid, p_name text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    team  uuid := (SELECT id FROM workspaces WHERE id = ast_current_workspace() AND kind = 'team');
    who   uuid := (SELECT audit_actor FROM users WHERE id = ast_current_user());
    names text[];
    alien text[];
BEGIN
    SELECT array_agg(DISTINCT n) INTO names FROM (
        SELECT left(p_name, 80) AS n
        UNION SELECT ast_detail_field(detail, 'filename') FROM audit_entries WHERE dataset_id = p_id) x WHERE n <> '';
    IF team IS NOT NULL AND ast_workspace_role() IS DISTINCT FROM 'owner' THEN
        SELECT array_agg(left(x.name, 80)) INTO alien FROM (
            SELECT id, name, created_by FROM datasets WHERE workspace_id = team UNION ALL SELECT id, name, created_by FROM documents WHERE workspace_id = team) x
            WHERE x.id <> p_id AND x.created_by IS DISTINCT FROM ast_current_user();
    END IF;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE detail IS NOT NULL AND (workspace_id = team OR (team IS NULL AND workspace_id IS NULL AND actor = who)) AND (
            dataset_id = p_id OR position(p_id::text IN detail) > 0
            OR (dataset_id IS NULL AND ast_detail_field(detail, 'filename') = ANY (names)
                AND (actor = who OR NOT ast_detail_field(detail, 'filename') = ANY (coalesce(alien, '{}')))));
END $$;

-- ── an account that is in teams ─────────────────────────────────────────────
-- The teams that would be left without an owner although somebody is still in them, with those who could take over.
CREATE FUNCTION ast_teams_to_settle() RETURNS TABLE (team uuid, name text, others json) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, w.name, (SELECT json_agg(json_build_object('id', o.user_id, 'email', u.email, 'role', o.role) ORDER BY o.added_at, u.email)
                          FROM workspace_members o JOIN users u ON u.id = o.user_id WHERE o.workspace_id = w.id AND o.user_id <> ast_current_user())
        FROM workspaces w WHERE w.kind = 'team' AND NOT w.erasing AND ast_is_last_owner(w.id, ast_current_user())
          AND EXISTS (SELECT 1 FROM workspace_members o WHERE o.workspace_id = w.id AND o.user_id <> ast_current_user()) ORDER BY lower(w.name), w.id
$$;
-- Marks the account. For each team of ast_teams_to_settle() the person has said who takes over ({"<team>": "<person>"}) or that it is
-- deleted too ({"<team>": "delete"}). One that is missing or wrong: 'choose', and nothing is changed. A team with nobody else in it goes.
CREATE FUNCTION ast_begin_erase_user(p_choices jsonb) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me   uuid := ast_current_user();
    t    uuid;
    said text;
BEGIN
    PERFORM 1 FROM users WHERE id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN 'gone'; END IF;
    PERFORM 1 FROM workspaces w WHERE w.kind = 'team' AND NOT w.erasing AND w.id IN (SELECT m.workspace_id FROM workspace_members m WHERE m.user_id = me AND m.role = 'owner')
        ORDER BY w.id FOR UPDATE;
    FOR t IN SELECT s.team FROM ast_teams_to_settle() s LOOP
        said := p_choices ->> t::text;
        IF said IS NULL OR (said <> 'delete' AND NOT EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = t AND m.user_id <> me AND m.user_id::text = lower(said))) THEN
            RETURN 'choose';
        END IF;
    END LOOP;
    FOR t IN SELECT s.team FROM ast_teams_to_settle() s LOOP
        said := p_choices ->> t::text;
        IF said = 'delete' THEN
            UPDATE workspaces SET erasing = true WHERE id = t;
        ELSE
            UPDATE workspace_members SET role = 'owner' WHERE workspace_id = t AND user_id::text = lower(said);
        END IF;
    END LOOP;
    PERFORM ast_erase_empty_teams(me);
    UPDATE users SET erasing = true WHERE id = me;
    RETURN 'done';
END $$;
CREATE FUNCTION ast_erase_empty_teams(p_person uuid) RETURNS void LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $$
    UPDATE workspaces w SET erasing = true WHERE w.kind = 'team' AND NOT w.erasing AND EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = w.id AND m.user_id = p_person)
        AND NOT EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = w.id AND m.user_id <> p_person)
$$;
-- Between the mark and this, other owners and members may have left. The deletion does not wait for a new choice: a team never loses its
-- last owner while somebody is in it, so the one who has been an editor (or else a member) for the longest takes over.
CREATE OR REPLACE FUNCTION ast_erase_user() RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me uuid := ast_current_user();
    t  uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    PERFORM 1 FROM users WHERE id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM 1 FROM workspaces w WHERE w.kind = 'team' AND w.id IN (SELECT m.workspace_id FROM workspace_members m WHERE m.user_id = me) ORDER BY w.id FOR UPDATE;
    FOR t IN SELECT s.team FROM ast_teams_to_settle() s LOOP
        UPDATE workspace_members SET role = 'owner' WHERE workspace_id = t AND user_id =
            (SELECT m.user_id FROM workspace_members m WHERE m.workspace_id = t AND m.user_id <> me ORDER BY m.role = 'editor' DESC, m.added_at, m.user_id LIMIT 1);
    END LOOP;
    PERFORM ast_erase_empty_teams(me);
    PERFORM ast_cancel_jobs(me, NULL);                  -- also those in teams
    DELETE FROM workspace_invitations WHERE invited_by = me;
    -- Those to an address that somebody else has verified too are for that person as well, and stay.
    DELETE FROM workspace_invitations i WHERE (i.email = ANY (ast_my_addresses()) OR i.email = (SELECT u.email FROM users u WHERE u.id = me))
        AND NOT EXISTS (SELECT 1 FROM identities d, unnest(d.verified_emails) e WHERE d.user_id <> me AND lower(e) = i.email);
    DELETE FROM erasures WHERE starts_with(path, 'users/' || me || '/');       -- the whole folder goes
    INSERT INTO erasures (path) VALUES ('users/' || me) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE actor = (SELECT audit_actor FROM users WHERE id = me) AND detail IS NOT NULL;
    DELETE FROM users WHERE id = me;                    -- the personal workspace goes with it. In teams created_by becomes empty: "a former member"
    RETURN true;
END $$;
-- The mark is set by the function above only.
REVOKE UPDATE (erasing) ON users FROM ast_app;
REVOKE EXECUTE ON FUNCTION ast_begin_erase_team(text), ast_teams_being_erased(), ast_erase_team(uuid), ast_teams_to_settle(), ast_begin_erase_user(jsonb),
    ast_erase_empty_teams(uuid), ast_others_use(text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_begin_erase_team(text), ast_teams_being_erased(), ast_erase_team(uuid), ast_teams_to_settle(), ast_begin_erase_user(jsonb), ast_others_use(text, uuid) TO ast_app;
