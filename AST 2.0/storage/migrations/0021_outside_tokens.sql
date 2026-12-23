-- Access tokens for AI programs outside of this app (step X2 of docs/design/mcp-a2a.md, section 6). One token: one person, one workspace.
-- Only the SHA-256 is kept, as with sessions. The app has no right on the table: it makes, lists, ends and checks tokens through these functions.
CREATE TABLE outside_tokens (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
    token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    rights       text[] NOT NULL CHECK (cardinality(rights) BETWEEN 1 AND 3 AND rights <@ ARRAY['read', 'compute', 'documents']),
    created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at   timestamptz NOT NULL,
    ended_at     timestamptz,
    last_used_at timestamptz,
    CHECK (expires_at <= created_at + interval '90 days 1 minute'),
    FOREIGN KEY (workspace_id, user_id) REFERENCES workspace_members (workspace_id, user_id) ON DELETE CASCADE      -- leaving ends it for good
);
CREATE INDEX outside_tokens_user ON outside_tokens (user_id);
CREATE INDEX outside_tokens_member ON outside_tokens (workspace_id, user_id);
ALTER TABLE outside_tokens ENABLE ROW LEVEL SECURITY;

-- For the person who asks, in the open workspace. Says how it went, and why nothing was made.
CREATE FUNCTION ast_make_outside_token(p_sha256 text, p_name text, p_rights text[], p_days integer, OUT how text, OUT id uuid, OUT expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me      uuid := ast_current_user();
    mine    text;
    allowed text;
BEGIN
    PERFORM 1 FROM users u WHERE u.id = me AND NOT u.erasing AND u.paused_at IS NULL FOR UPDATE;       -- one at a time: at most five
    mine := ast_workspace_role();
    IF NOT FOUND OR mine IS NULL THEN how := 'not allowed'; RETURN; END IF;
    SELECT p.outside_ai INTO allowed FROM workspace_policy p WHERE p.workspace_id = ast_current_workspace() FOR SHARE;      -- an owner who switches it off waits, and ends this one too
    IF coalesce(allowed, 'off') = 'off' THEN how := 'switched off'; RETURN; END IF;
    IF p_days IS NULL OR p_days < 1 OR p_days > 90 THEN how := 'days'; RETURN; END IF;
    IF mine = 'viewer' AND 'compute' = ANY (p_rights) THEN how := 'viewer'; RETURN; END IF;
    DELETE FROM outside_tokens t WHERE t.user_id = me AND least(t.ended_at, t.expires_at) < clock_timestamp() - interval '90 days';
    IF (SELECT count(*) FROM outside_tokens t WHERE t.user_id = me AND t.ended_at IS NULL AND t.expires_at > clock_timestamp()) >= 5 THEN how := 'too many'; RETURN; END IF;
    INSERT INTO outside_tokens AS t (user_id, workspace_id, name, token_sha256, rights, expires_at)
        VALUES (me, ast_current_workspace(), btrim(p_name), p_sha256, p_rights, clock_timestamp() + make_interval(days => p_days)) RETURNING t.id, t.expires_at INTO id, expires_at;
    how := 'done';
END $$;

CREATE FUNCTION ast_my_outside_tokens() RETURNS TABLE (id uuid, name text, workspace uuid, team text, rights text[], created_at timestamptz, expires_at timestamptz, last_used_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT t.id, t.name, t.workspace_id, CASE WHEN w.kind = 'team' THEN w.name END, t.rights, t.created_at, t.expires_at, t.last_used_at
        FROM outside_tokens t JOIN workspaces w ON w.id = t.workspace_id
        WHERE t.user_id = ast_current_user() AND t.ended_at IS NULL AND t.expires_at > clock_timestamp() ORDER BY t.created_at DESC, t.id
$$;

-- Ends one of the person's own tokens, or all of them (NULL). Gives the ones that it ended.
CREATE FUNCTION ast_end_outside_tokens(p_id uuid) RETURNS TABLE (id uuid, name text) LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM 1 FROM users u WHERE u.id = ast_current_user() FOR UPDATE;      -- one that is being made at this moment is ended too
    RETURN QUERY UPDATE outside_tokens t SET ended_at = clock_timestamp()
        WHERE t.user_id = ast_current_user() AND t.ended_at IS NULL AND t.expires_at > clock_timestamp() AND (p_id IS NULL OR t.id = p_id) RETURNING t.id, t.name;
END $$;

-- Who comes with this token. It is asked before the person is known. `state` is for the audit log: the caller of the app gets one answer for all of them.
CREATE FUNCTION ast_outside_token(p_sha256 text) RETURNS TABLE (state text, id uuid, name text, person uuid, workspace uuid, role text, rights text[], actor uuid)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    RETURN QUERY SELECT CASE WHEN t.ended_at IS NOT NULL THEN 'ended' WHEN t.expires_at <= clock_timestamp() THEN 'expired' WHEN u.erasing OR w.erasing THEN 'being_deleted'
                             WHEN u.paused_at IS NOT NULL THEN 'account_paused' WHEN m.role IS NULL THEN 'no_member'
                             WHEN coalesce(p.outside_ai, 'off') = 'off' THEN 'switched_off' ELSE 'good' END,
                        t.id, t.name, t.user_id, t.workspace_id, m.role, t.rights, u.audit_actor
        FROM outside_tokens t JOIN users u ON u.id = t.user_id JOIN workspaces w ON w.id = t.workspace_id
             LEFT JOIN workspace_members m ON m.workspace_id = t.workspace_id AND m.user_id = t.user_id LEFT JOIN workspace_policy p ON p.workspace_id = t.workspace_id
        WHERE t.token_sha256 = p_sha256;
    UPDATE outside_tokens t SET last_used_at = clock_timestamp() WHERE t.token_sha256 = p_sha256 AND t.ended_at IS NULL AND t.expires_at > clock_timestamp()
        AND (t.last_used_at IS NULL OR t.last_used_at < clock_timestamp() - interval '1 minute');
END $$;

-- As in 0020, and: switching it off ends every token of the workspace. Switching it on again does not bring them back.
CREATE OR REPLACE FUNCTION ast_set_outside(p_outside text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    INSERT INTO workspace_policy AS p (workspace_id, outside_ai, changed_by, changed_at)
        VALUES (ast_current_workspace(), p_outside, ast_current_user(), clock_timestamp())
        ON CONFLICT (workspace_id) DO UPDATE SET outside_ai = EXCLUDED.outside_ai, changed_by = EXCLUDED.changed_by,
            changed_at = CASE WHEN EXCLUDED.outside_ai IN ('off', p.outside_ai) THEN p.changed_at ELSE EXCLUDED.changed_at END;
    IF p_outside = 'off' THEN
        UPDATE outside_tokens SET ended_at = clock_timestamp() WHERE workspace_id = ast_current_workspace() AND ended_at IS NULL;
    END IF;
    RETURN 'done';
END $$;
REVOKE EXECUTE ON FUNCTION ast_make_outside_token(text, text, text[], integer), ast_my_outside_tokens(), ast_end_outside_tokens(uuid), ast_outside_token(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_make_outside_token(text, text, text[], integer), ast_my_outside_tokens(), ast_end_outside_tokens(uuid), ast_outside_token(text) TO ast_app;
