-- The administrator's two actions (step B2 of docs/design/scale-enterprise.md): a person's daily limit, and pausing an account.
-- The app has no right to change these columns. The two functions check who asks, and nobody can pause themselves.
ALTER TABLE users ADD COLUMN paused_at timestamptz;

-- A paused person has no role anywhere, so the row rules show and change nothing for them. Others in their teams notice nothing.
CREATE OR REPLACE FUNCTION ast_workspace_role() RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT m.role FROM workspace_members m JOIN workspaces w ON w.id = m.workspace_id AND NOT w.erasing JOIN users u ON u.id = m.user_id AND u.paused_at IS NULL
        WHERE m.workspace_id = ast_current_workspace() AND m.user_id = ast_current_user()
$$;
CREATE OR REPLACE FUNCTION ast_waiting_jobs(p_lane text) RETURNS TABLE (job uuid, place bigint) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, row_number() OVER (ORDER BY w.round, w.served, w.created_at, w.id)
    FROM (SELECT j.id, j.created_at,
                 row_number() OVER (PARTITION BY j.created_by ORDER BY j.created_at, j.id)
                     + (SELECT count(*) FROM jobs r WHERE r.created_by = j.created_by AND r.lane = p_lane AND r.status = 'running') AS round,
                 coalesce((SELECT max(s.started_at) FROM jobs s WHERE s.created_by = j.created_by AND s.lane = p_lane), '-infinity') AS served
          FROM jobs j JOIN users u ON u.id = j.created_by AND NOT u.erasing AND u.paused_at IS NULL JOIN workspaces o ON o.id = j.workspace_id AND NOT o.erasing
               JOIN workspace_members m ON m.workspace_id = j.workspace_id AND m.user_id = j.created_by AND m.role IN ('owner', 'editor')
          WHERE j.status = 'waiting' AND j.lane = p_lane) w
$$;

CREATE OR REPLACE FUNCTION ast_admin_only() RETURNS void LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = ast_current_user() AND is_admin AND NOT erasing AND paused_at IS NULL) THEN
        RAISE EXCEPTION 'only an administrator can see this' USING ERRCODE = 'insufficient_privilege';
    END IF;
END $$;

-- Each says how it went: 'done', or why nothing was changed.
CREATE FUNCTION ast_admin_set_limit(p_person uuid, p_limit integer) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    IF p_limit < 0 OR p_limit > 1000000 THEN RETURN 'limit'; END IF;
    UPDATE users SET daily_call_limit = p_limit WHERE id = p_person AND NOT erasing;
    RETURN CASE WHEN FOUND THEN 'done' ELSE 'unknown' END;
END $$;
CREATE FUNCTION ast_admin_pause(p_person uuid, p_pause boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215018);         -- two administrators cannot pause each other at the same moment
    PERFORM ast_admin_only();
    IF p_person = ast_current_user() THEN RETURN 'yourself'; END IF;
    UPDATE users SET paused_at = CASE WHEN p_pause THEN coalesce(paused_at, clock_timestamp()) END WHERE id = p_person AND NOT erasing;
    IF NOT FOUND THEN RETURN 'unknown'; END IF;
    IF p_pause THEN PERFORM ast_cancel_jobs(p_person, NULL); END IF;
    RETURN 'done';
END $$;

DROP FUNCTION ast_admin_people(text, integer, integer);
CREATE FUNCTION ast_admin_people(p_search text, p_from integer, p_many integer) RETURNS TABLE (person uuid, email text, last_seen timestamptz, calls integer,
    call_limit integer, items bigint, is_admin boolean, paused boolean, together bigint) LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    RETURN QUERY SELECT u.id, u.email, (SELECT max(s.last_seen) FROM sessions s WHERE s.user_id = u.id),
            coalesce((SELECT d.calls FROM usage_daily d WHERE d.user_id = u.id AND d.day = (clock_timestamp() AT TIME ZONE 'UTC')::date), 0), u.daily_call_limit,
            (SELECT count(*) FROM datasets x WHERE x.created_by = u.id) + (SELECT count(*) FROM documents x WHERE x.created_by = u.id)
                + (SELECT count(*) FROM history x WHERE x.created_by = u.id) + (SELECT count(*) FROM results x WHERE x.created_by = u.id),
            u.is_admin, u.paused_at IS NOT NULL, count(*) OVER ()
        FROM users u WHERE NOT u.erasing AND position(lower(p_search) IN lower(u.email)) > 0
        ORDER BY 3 DESC NULLS LAST, u.email LIMIT least(greatest(p_many, 1), 100) OFFSET greatest(p_from, 0);
END $$;
REVOKE EXECUTE ON FUNCTION ast_admin_set_limit(uuid, integer), ast_admin_pause(uuid, boolean), ast_admin_people(text, integer, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_admin_set_limit(uuid, integer), ast_admin_pause(uuid, boolean), ast_admin_people(text, integer, integer) TO ast_app;
