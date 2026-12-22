-- Counters that every process of the app shares (step S1 of docs/design/scale-enterprise.md).

-- The AI calls of all users together, one row for each UTC day. It says nothing about anybody.
CREATE TABLE usage_all (
    day               date PRIMARY KEY,
    calls             integer NOT NULL DEFAULT 0 CHECK (calls >= 0),
    fallback_calls    integer NOT NULL DEFAULT 0 CHECK (fallback_calls >= 0),
    fallback_failures integer NOT NULL DEFAULT 0 CHECK (fallback_failures >= 0)
);
GRANT SELECT, INSERT, UPDATE (calls, fallback_calls, fallback_failures) ON usage_all TO ast_app;

-- Requests of the last minute and the last hour: one row for each user, kind of limit and length of time. The key is a hash,
-- so no file name or network address is in it. Not logged: after a crash of the database it starts empty, which is harmless.
-- Closed to the app, except through the function below. A user's rows go with the account.
CREATE UNLOGGED TABLE request_counts (
    limit_key   text NOT NULL CHECK (limit_key ~ '^[0-9a-f]{64}$'),
    window_s    integer NOT NULL CHECK (window_s > 0),
    user_id     uuid REFERENCES users (id) ON DELETE CASCADE,
    started     timestamptz NOT NULL,
    this_window integer NOT NULL DEFAULT 0 CHECK (this_window >= 0),
    last_window integer NOT NULL DEFAULT 0 CHECK (last_window >= 0),
    PRIMARY KEY (limit_key, window_s)
);
CREATE INDEX request_counts_user ON request_counts (user_id);
ALTER TABLE request_counts ENABLE ROW LEVEL SECURITY;

-- Counts one request of the user named in the transaction (or of nobody) under p_key, if every limit still allows it. Returns 0,
-- or the seconds to wait; then nothing was counted. How many there were in the last p_windows[i] seconds is estimated: this
-- window's count, and of the one before it the share that is not over yet. The rows stay locked until the end of the
-- transaction, so requests in any number of processes take turns.
CREATE FUNCTION ast_count_request(p_key text, p_limits integer[], p_windows integer[]) RETURNS double precision LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me     uuid := public.ast_current_user();
    v_key  text := encode(sha256(convert_to(coalesce(me::text, '-') || E'\n' || p_key, 'UTF8')), 'hex');
    v_now  timestamptz;
    v_wait double precision;
BEGIN
    IF me IS NOT NULL THEN
        PERFORM 1 FROM users WHERE id = me FOR KEY SHARE;
        IF NOT FOUND THEN RETURN 0; END IF;             -- deleted a moment ago: the request itself will find that out
    END IF;
    INSERT INTO request_counts AS r (limit_key, window_s, user_id, started)
        SELECT v_key, w, me, clock_timestamp() FROM unnest(p_windows) w ORDER BY w
        ON CONFLICT (limit_key, window_s) DO UPDATE SET limit_key = r.limit_key;       -- changes nothing, locks the row
    v_now := clock_timestamp();
    UPDATE request_counts SET
        last_window = CASE WHEN v_now < started + make_interval(secs => window_s) THEN last_window
                           WHEN v_now < started + make_interval(secs => 2 * window_s) THEN this_window ELSE 0 END,
        this_window = CASE WHEN v_now < started + make_interval(secs => window_s) THEN this_window ELSE 0 END,
        started     = CASE WHEN v_now < started + make_interval(secs => window_s) THEN started
                           WHEN v_now < started + make_interval(secs => 2 * window_s) THEN started + make_interval(secs => window_s) ELSE v_now END
        WHERE limit_key = v_key AND window_s = ANY (p_windows);
    SELECT max(CASE
            WHEN last_window * (1 - gone) <= room + 1e-9 THEN 0
            WHEN room >= 0 THEN (1 - room / last_window - gone) * window_s
            ELSE (1 - gone + greatest(0, 1 - (allowed - 1) / this_window)) * window_s END)
        INTO v_wait
        FROM (SELECT r.window_s, r.this_window::float8, r.last_window::float8, l.allowed::float8, l.allowed - 1 - r.this_window::float8 AS room,
                     extract(epoch FROM v_now - r.started)::float8 / r.window_s AS gone
              FROM request_counts r JOIN unnest(p_limits, p_windows) AS l (allowed, window_s) USING (window_s) WHERE r.limit_key = v_key) x;
    IF v_wait > 0 THEN RETURN greatest(v_wait, 0.001); END IF;
    UPDATE request_counts SET this_window = this_window + 1 WHERE limit_key = v_key AND window_s = ANY (p_windows);
    IF random() < 0.01 THEN                             -- now and then, rows that no longer count for anything
        DELETE FROM request_counts WHERE (limit_key, window_s) IN (SELECT limit_key, window_s FROM request_counts
            WHERE started < v_now - make_interval(secs => 2 * window_s) LIMIT 500 FOR UPDATE SKIP LOCKED);
    END IF;
    RETURN 0;
END $$;
GRANT EXECUTE ON FUNCTION ast_count_request(text, integer[], integer[]) TO ast_app;
