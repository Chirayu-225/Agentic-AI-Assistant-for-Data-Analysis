-- How much each access token took on each day (step X3 of docs/design/mcp-a2a.md): calls that were answered, and the lines that left with them.
CREATE TABLE usage_outside (
    token_id uuid NOT NULL REFERENCES outside_tokens (id) ON DELETE CASCADE,
    day      date NOT NULL,
    calls    integer NOT NULL DEFAULT 0,
    rows     integer NOT NULL DEFAULT 0,
    PRIMARY KEY (token_id, day)
);
ALTER TABLE usage_outside ENABLE ROW LEVEL SECURITY;

-- Asked right before a result leaves. 'rows': with them all programs of this person would have more than p_most today, and nothing is
-- counted. It is for the person, not for each token: otherwise a new token would start again at zero. 'gone': the token ended while the result was made.
CREATE FUNCTION ast_count_outside(p_token uuid, p_rows integer, p_most integer) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE today date := (clock_timestamp() AT TIME ZONE 'UTC')::date;
BEGIN
    IF p_rows IS NULL OR p_rows < 0 THEN RETURN 'rows'; END IF;
    PERFORM 1 FROM outside_tokens t WHERE t.id = p_token AND t.user_id = ast_current_user() AND t.workspace_id = ast_current_workspace()
        AND t.ended_at IS NULL AND t.expires_at > clock_timestamp() AND ast_workspace_role() IS NOT NULL FOR SHARE;
    IF NOT FOUND THEN RETURN 'gone'; END IF;
    PERFORM pg_advisory_xact_lock(7215022, hashtext(ast_current_user()::text));         -- one after the other for each person
    IF (SELECT coalesce(sum(u.rows), 0) FROM usage_outside u JOIN outside_tokens t ON t.id = u.token_id WHERE t.user_id = ast_current_user() AND u.day = today) + p_rows > p_most THEN
        RETURN 'rows';
    END IF;
    INSERT INTO usage_outside AS u (token_id, day, calls, rows) VALUES (p_token, today, 1, p_rows) ON CONFLICT (token_id, day) DO UPDATE SET calls = u.calls + 1, rows = u.rows + p_rows;
    RETURN 'done';
END $$;
REVOKE EXECUTE ON FUNCTION ast_count_outside(uuid, integer, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_count_outside(uuid, integer, integer) TO ast_app;
