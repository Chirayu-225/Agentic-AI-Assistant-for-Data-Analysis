-- Work that comes back by itself: the weekly brief and the daily look at a shared sheet, and the alert that newer data is late
-- (step K2 of docs/design/phase-2.md). A worker asks once a minute (jobs/clock.py). When each one is due is decided here, in one place.
CREATE TABLE schedules (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('brief', 'fetch')),
    feed_id      uuid,                                                        -- the regular table of a 'fetch'
    weekday      integer CHECK (weekday BETWEEN 1 AND 7),                     -- 1 is Monday. Empty: every day
    at_time      time NOT NULL,
    time_zone    text NOT NULL,
    enabled      boolean NOT NULL DEFAULT true,
    run_as       uuid REFERENCES users (id) ON DELETE SET NULL,               -- the owner who switched it on. It works with the rights of that person
    next_due     timestamptz,
    last_due     timestamptz,
    stopped      text NOT NULL DEFAULT '' CHECK (stopped IN ('', 'role')),    -- why it switched itself off
    CHECK ((feed_id IS NULL) = (kind = 'brief')),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (feed_id, workspace_id) REFERENCES feeds (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX schedules_once ON schedules (workspace_id, kind, coalesce(feed_id, workspace_id));
CREATE INDEX schedules_due ON schedules (next_due) WHERE enabled;
CREATE INDEX schedules_person ON schedules (run_as);

-- The first time after p_after. An hour that a change of the clocks skips or repeats is settled by the time zone rules of PostgreSQL.
CREATE FUNCTION ast_next_due(p_weekday integer, p_time time, p_zone text, p_after timestamptz) RETURNS timestamptz LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT min(d.t) FROM (SELECT (day + p_time) AT TIME ZONE p_zone AS t, extract(isodow FROM day)::integer AS weekday
                          FROM (SELECT (p_after AT TIME ZONE p_zone)::date + n AS day FROM generate_series(0, 8) n) x) d
    WHERE d.t > p_after AND (p_weekday IS NULL OR d.weekday = p_weekday)
$$;
-- Whoever switches it on is the one it works for, and nobody can name somebody else.
CREATE FUNCTION ast_set_schedule() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.enabled THEN
        NEW.run_as := ast_current_user();
        NEW.stopped := '';
        NEW.next_due := ast_next_due(NEW.weekday, NEW.at_time, NEW.time_zone, clock_timestamp());
    ELSE
        NEW.next_due := NULL;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER schedules_set BEFORE INSERT OR UPDATE OF weekday, at_time, time_zone, enabled ON schedules FOR EACH ROW EXECUTE FUNCTION ast_set_schedule();

ALTER TABLE schedules ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON schedules FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
CREATE POLICY owners_add ON schedules FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) = 'owner');
CREATE POLICY owners_change ON schedules FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) = 'owner')
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) = 'owner');
GRANT SELECT, INSERT (id, workspace_id, kind, feed_id, weekday, at_time, time_zone, enabled), UPDATE (weekday, at_time, time_zone, enabled) ON schedules TO ast_app;

-- For a worker: puts a job into the queue for everything that is due, once, and sets the next time. After a long pause it is one job, for
-- the latest time, and not one for every time that was missed. A schedule whose person is no owner any more switches itself off.
CREATE FUNCTION ast_run_due(p_now timestamptz) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    s record;
    n integer := 0;
    latest timestamptz;
BEGIN
    FOR s IN SELECT x.*, (SELECT m.role FROM workspace_members m WHERE m.workspace_id = x.workspace_id AND m.user_id = x.run_as) AS role
             FROM schedules x JOIN workspaces w ON w.id = x.workspace_id AND NOT w.erasing LEFT JOIN users u ON u.id = x.run_as
             WHERE x.enabled AND x.next_due <= p_now AND u.paused_at IS NULL AND NOT coalesce(u.erasing, false) ORDER BY x.next_due FOR UPDATE OF x SKIP LOCKED LOOP
        IF s.role IS DISTINCT FROM 'owner' THEN
            UPDATE schedules SET enabled = false, stopped = 'role' WHERE id = s.id;
            CONTINUE;
        END IF;
        SELECT max(t) INTO latest FROM (SELECT s.next_due AS t UNION ALL
            SELECT ast_next_due(s.weekday, s.at_time, s.time_zone, p_now - make_interval(days => k)) FROM generate_series(1, 8) k) x WHERE t <= p_now;
        INSERT INTO jobs (workspace_id, created_by, kind, lane, retries, settings)
            VALUES (s.workspace_id, s.run_as, CASE s.kind WHEN 'brief' THEN 'make_brief' ELSE 'fetch_feed' END, 'checks', 2,
                    jsonb_build_object('schedule', s.id, 'due', extract(epoch FROM latest)::bigint) || CASE WHEN s.feed_id IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('feed', s.feed_id) END)
            ON CONFLICT DO NOTHING;
        UPDATE schedules SET last_due = latest, next_due = ast_next_due(s.weekday, s.at_time, s.time_zone, p_now) WHERE id = s.id;
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;

-- For a worker: an alert for every regular table whose newer data did not come by the expected day. Once for each such day.
CREATE FUNCTION ast_note_late(p_today date) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    f record;
    rule uuid;
    n integer := 0;
    added integer;
BEGIN
    FOR f IN SELECT t.id, t.workspace_id, t.name, x.dataset_id, x.complete_to, x.complete_to + t.expected_every AS due
             FROM feeds t JOIN feed_files x ON x.feed_id = t.id AND x.workspace_id = t.workspace_id AND x.state = 'current' JOIN workspaces w ON w.id = t.workspace_id AND NOT w.erasing
             WHERE t.expected_every IS NOT NULL AND x.complete_to + t.expected_every < p_today
               AND NOT EXISTS (SELECT 1 FROM alerts a JOIN alert_rules r ON r.id = a.rule_id WHERE r.feed_id = t.id AND r.kind = 'late' AND a.period_start = x.complete_to + t.expected_every) LOOP
        INSERT INTO alert_rules (workspace_id, feed_id, kind) VALUES (f.workspace_id, f.id, 'late') ON CONFLICT DO NOTHING;
        SELECT r.id INTO rule FROM alert_rules r WHERE r.feed_id = f.id AND r.kind = 'late' AND r.kpi_id IS NULL;
        INSERT INTO alerts (workspace_id, rule_id, dataset_id, period_start, facts)
            VALUES (f.workspace_id, rule, f.dataset_id, f.due, json_build_object('feed', f.name, 'completeTo', f.complete_to)) ON CONFLICT DO NOTHING;
        GET DIAGNOSTICS added = ROW_COUNT;
        n := n + added;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION ast_run_due(timestamptz), ast_note_late(date), ast_set_schedule(), ast_next_due(integer, time, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_run_due(timestamptz), ast_note_late(date), ast_next_due(integer, time, text, timestamptz) TO ast_app;
