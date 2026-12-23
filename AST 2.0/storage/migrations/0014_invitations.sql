-- Invitations to a team (step A3 of docs/design/scale-enterprise.md). Nothing is mailed: an invitation is shown when somebody signs in
-- with that address, verified by Google or GitHub. It ends after 14 days. The table has no row rule, so it is closed to the app: the
-- functions below are the only way to it, and each looks up who asks.

-- Every address a provider has verified for this person at the latest sign-in. The address of the account alone is not enough: it can be old.
CREATE FUNCTION ast_my_addresses() RETURNS text[] LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT lower(e)), '{}') FROM identities i, unnest(i.verified_emails) e WHERE i.user_id = ast_current_user()
$$;

-- An owner asks somebody. Asked again, the role and the 14 days are new. It never says whether an address has an account here.
CREATE FUNCTION ast_invite(p_email text, p_role text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    team uuid := ast_lock_team();
    v_to text := lower(btrim(p_email));
BEGIN
    IF team IS NULL OR ast_workspace_role() IS DISTINCT FROM 'owner' OR p_role IS NULL OR p_role NOT IN ('owner', 'editor', 'viewer') THEN RETURN 'not allowed'; END IF;
    DELETE FROM workspace_invitations WHERE workspace_id = team AND expires_at <= clock_timestamp();
    -- Only the address the owner sees in the list of members. Another one of a member stays unsaid.
    IF EXISTS (SELECT 1 FROM workspace_members m JOIN users u ON u.id = m.user_id WHERE m.workspace_id = team AND u.email = v_to) THEN RETURN 'member'; END IF;
    IF (SELECT count(*) FROM workspace_invitations WHERE workspace_id = team AND email <> v_to) >= 50 THEN RETURN 'too many'; END IF;
    INSERT INTO workspace_invitations (workspace_id, email, role, invited_by) VALUES (team, v_to, p_role, ast_current_user())
        ON CONFLICT (workspace_id, email) DO UPDATE SET role = EXCLUDED.role, invited_by = EXCLUDED.invited_by, created_at = now(), expires_at = now() + interval '14 days';
    RETURN 'done';
END $$;

CREATE FUNCTION ast_withdraw_invitation(p_id uuid) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE team uuid := ast_lock_team();
BEGIN
    IF team IS NULL OR ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    DELETE FROM workspace_invitations WHERE id = p_id AND workspace_id = team;
    RETURN CASE WHEN FOUND THEN 'done' ELSE 'no invitation' END;
END $$;

-- An invitation is worth what its maker may do. When somebody leaves, is removed or is no owner any more, the invitations they made
-- end with it; and for whoever is not in the team any more, the ones to their own addresses. Otherwise a removed owner could come back
-- with one they had sent to a second address of theirs.
CREATE FUNCTION ast_end_invitations() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM workspace_invitations i WHERE i.workspace_id = OLD.workspace_id AND (i.invited_by = OLD.user_id
        OR (TG_OP = 'DELETE' AND i.email IN (SELECT lower(e) FROM identities d, unnest(d.verified_emails) e WHERE d.user_id = OLD.user_id)));
    RETURN NULL;
END $$;
CREATE TRIGGER end_invitations_with_member AFTER DELETE ON workspace_members FOR EACH ROW EXECUTE FUNCTION ast_end_invitations();
CREATE TRIGGER end_invitations_with_role AFTER UPDATE OF role ON workspace_members FOR EACH ROW
    WHEN (OLD.role = 'owner' AND NEW.role <> 'owner') EXECUTE FUNCTION ast_end_invitations();
-- The second look, at the moment of the answer: whether the one who asks is an owner of that team now.
CREATE FUNCTION ast_asked_by_owner(p_team uuid, p_by uuid) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM workspace_members WHERE workspace_id = p_team AND user_id = p_by AND role = 'owner')
$$;

-- For the owners of the open team.
CREATE FUNCTION ast_team_invitations() RETURNS TABLE (id uuid, email text, role text, expires_at timestamptz) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT i.id, i.email, i.role, i.expires_at FROM workspace_invitations i
        WHERE i.workspace_id = ast_current_workspace() AND ast_workspace_role() = 'owner' AND i.expires_at > clock_timestamp() ORDER BY i.email
$$;

-- For the one who is invited: the name of the team and who asks, nothing else of it.
CREATE FUNCTION ast_my_invitations() RETURNS TABLE (id uuid, team text, role text, invited_by text, expires_at timestamptz) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT i.id, w.name, i.role, u.email, i.expires_at
        FROM workspace_invitations i JOIN workspaces w ON w.id = i.workspace_id AND NOT w.erasing LEFT JOIN users u ON u.id = i.invited_by
        WHERE i.email = ANY (ast_my_addresses()) AND i.expires_at > clock_timestamp() AND ast_asked_by_owner(i.workspace_id, i.invited_by) ORDER BY i.created_at
$$;

-- Yes or no; either way the invitation is used up. Gives the workspace after a yes. Somebody who is already a member keeps the role.
CREATE FUNCTION ast_answer_invitation(p_id uuid, p_yes boolean) RETURNS TABLE (answered boolean, workspace uuid) LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_team uuid;
    v_role text;
BEGIN
    PERFORM 1 FROM users u WHERE u.id = ast_current_user() AND NOT u.erasing FOR SHARE;
    IF NOT FOUND THEN RETURN QUERY SELECT false, NULL::uuid; RETURN; END IF;
    SELECT i.workspace_id INTO v_team FROM workspace_invitations i WHERE i.id = p_id AND i.email = ANY (ast_my_addresses());
    PERFORM 1 FROM workspaces w WHERE w.id = v_team AND w.kind = 'team' AND NOT w.erasing FOR UPDATE;        -- the team first, as when an owner changes something
    IF NOT FOUND THEN RETURN QUERY SELECT false, NULL::uuid; RETURN; END IF;
    DELETE FROM workspace_invitations i WHERE i.id = p_id AND i.workspace_id = v_team AND i.email = ANY (ast_my_addresses()) AND i.expires_at > clock_timestamp()
        AND ast_asked_by_owner(v_team, i.invited_by) RETURNING i.role INTO v_role;
    IF v_role IS NULL THEN RETURN QUERY SELECT false, NULL::uuid; RETURN; END IF;
    IF p_yes THEN
        INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (v_team, ast_current_user(), v_role) ON CONFLICT DO NOTHING;
    END IF;
    RETURN QUERY SELECT true, CASE WHEN p_yes THEN v_team END;
END $$;

-- Who is in the open workspace, for its members. The address is the name people have here.
CREATE FUNCTION ast_members() RETURNS TABLE (person uuid, email text, role text, added_at timestamptz) LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT m.user_id, u.email, m.role, m.added_at FROM workspace_members m JOIN users u ON u.id = m.user_id
        WHERE m.workspace_id = ast_current_workspace() AND ast_workspace_role() IS NOT NULL ORDER BY m.added_at, u.email
$$;

REVOKE EXECUTE ON FUNCTION ast_my_addresses(), ast_invite(text, text), ast_withdraw_invitation(uuid), ast_team_invitations(), ast_my_invitations(),
    ast_answer_invitation(uuid, boolean), ast_members(), ast_end_invitations(), ast_asked_by_owner(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_invite(text, text), ast_withdraw_invitation(uuid), ast_team_invitations(), ast_my_invitations(),
    ast_answer_invitation(uuid, boolean), ast_members() TO ast_app;
