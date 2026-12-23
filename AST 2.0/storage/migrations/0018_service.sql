-- The administrator's page (step B1 of docs/design/scale-enterprise.md, section 5). Both tables are closed to the app: it writes totals
-- through ast_process_seen() and reads through the ast_admin_ functions, which ask whether the person of the transaction is an
-- administrator. There is no rule that lets an administrator see rows: the functions return the columns named here and nothing else.
CREATE TABLE processes (
    id        uuid PRIMARY KEY,
    kind      text NOT NULL CHECK (kind IN ('backend', 'worker')),
    started   timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    main      text NOT NULL CHECK (main IN ('closed', 'half_open', 'open', 'none')),        -- how this process finds the AI providers
    backup    text NOT NULL CHECK (backup IN ('closed', 'half_open', 'open', 'none'))
);
-- Totals of a day (UTC), of all users together. No person, no workspace.
CREATE TABLE service_daily (
    day    date NOT NULL,
    what   text NOT NULL CHECK (what IN ('questions', 'failures', 'refused', 'jobs', 'jobs_failed', 'waited_s')),
    number bigint NOT NULL CHECK (number >= 0),
    PRIMARY KEY (day, what)
);
ALTER TABLE processes ENABLE ROW LEVEL SECURITY;
ALTER TABLE service_daily ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION ast_process_seen(p_id uuid, p_kind text, p_main text, p_backup text, p_counts jsonb) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE today date := (clock_timestamp() AT TIME ZONE 'UTC')::date;
BEGIN
    INSERT INTO processes AS p (id, kind, main, backup) VALUES (p_id, p_kind, p_main, p_backup)
        ON CONFLICT (id) DO UPDATE SET last_seen = clock_timestamp(), main = EXCLUDED.main, backup = EXCLUDED.backup;
    INSERT INTO service_daily AS s (day, what, number) SELECT today, c.key, c.value::bigint FROM jsonb_each_text(p_counts) c ORDER BY c.key
        ON CONFLICT (day, what) DO UPDATE SET number = s.number + EXCLUDED.number;
    DELETE FROM processes WHERE last_seen < clock_timestamp() - interval '1 day';
    DELETE FROM service_daily WHERE day < today - 400;
END $$;
CREATE FUNCTION ast_process_gone(p_id uuid) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    DELETE FROM processes WHERE id = p_id
$$;

CREATE FUNCTION ast_admin_only() RETURNS void LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = ast_current_user() AND is_admin AND NOT erasing) THEN
        RAISE EXCEPTION 'only an administrator can see this' USING ERRCODE = 'insufficient_privilege';
    END IF;
END $$;
CREATE FUNCTION ast_admin_processes() RETURNS TABLE (kind text, started timestamptz, last_seen timestamptz, main text, backup text) LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    RETURN QUERY SELECT p.kind, p.started, p.last_seen, p.main, p.backup FROM processes p WHERE p.last_seen > clock_timestamp() - interval '40 seconds' ORDER BY p.kind, p.started;
END $$;
CREATE FUNCTION ast_admin_database_bytes() RETURNS bigint LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    RETURN pg_database_size(current_database());
END $$;
CREATE FUNCTION ast_admin_days(p_days integer) RETURNS TABLE (day date, what text, number bigint) LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE first date := (clock_timestamp() AT TIME ZONE 'UTC')::date - least(greatest(p_days, 1), 400) + 1;
BEGIN
    PERFORM ast_admin_only();
    RETURN QUERY SELECT s.day, s.what, s.number FROM service_daily s WHERE s.day >= first
        UNION ALL SELECT u.day, v.what, v.number::bigint FROM usage_all u, LATERAL (VALUES ('ai_calls', u.calls), ('backup', u.fallback_calls), ('backup_failed', u.fallback_failures)) v(what, number)
            WHERE u.day >= first;
END $$;
-- What a person added, counted: never its name.
CREATE FUNCTION ast_admin_people(p_search text, p_from integer, p_many integer) RETURNS TABLE (person uuid, email text, last_seen timestamptz, calls integer,
    call_limit integer, items bigint, is_admin boolean, together bigint) LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    RETURN QUERY SELECT u.id, u.email, (SELECT max(s.last_seen) FROM sessions s WHERE s.user_id = u.id),
            coalesce((SELECT d.calls FROM usage_daily d WHERE d.user_id = u.id AND d.day = (clock_timestamp() AT TIME ZONE 'UTC')::date), 0), u.daily_call_limit,
            (SELECT count(*) FROM datasets x WHERE x.created_by = u.id) + (SELECT count(*) FROM documents x WHERE x.created_by = u.id)
                + (SELECT count(*) FROM history x WHERE x.created_by = u.id) + (SELECT count(*) FROM results x WHERE x.created_by = u.id),
            u.is_admin, count(*) OVER ()
        FROM users u WHERE NOT u.erasing AND position(lower(p_search) IN lower(u.email)) > 0
        ORDER BY 3 DESC NULLS LAST, u.email LIMIT least(greatest(p_many, 1), 100) OFFSET greatest(p_from, 0);
END $$;
CREATE FUNCTION ast_admin_jobs(p_many integer) RETURNS TABLE (kind text, status text, created_at timestamptz, started_at timestamptz, ended_at timestamptz, attempt integer)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM ast_admin_only();
    RETURN QUERY SELECT j.kind, j.status, j.created_at, j.started_at, j.ended_at, j.attempt FROM jobs j
        ORDER BY j.status IN ('waiting', 'running') DESC, j.created_at DESC LIMIT least(greatest(p_many, 1), 100);
END $$;
REVOKE EXECUTE ON FUNCTION ast_process_seen(uuid, text, text, text, jsonb), ast_process_gone(uuid), ast_admin_only(), ast_admin_processes(), ast_admin_database_bytes(),
    ast_admin_days(integer), ast_admin_people(text, integer, integer), ast_admin_jobs(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_process_seen(uuid, text, text, text, jsonb), ast_process_gone(uuid), ast_admin_processes(), ast_admin_database_bytes(),
    ast_admin_days(integer), ast_admin_people(text, integer, integer), ast_admin_jobs(integer) TO ast_app;
