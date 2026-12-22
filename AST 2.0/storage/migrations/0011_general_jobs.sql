-- Jobs of any kind (step S5 of docs/design/scale-enterprise.md). A new kind of job needs no migration: what it is about, its lane
-- and how often it is started again after a crash are in its row. The kinds themselves are listed in storage/job_queue.py.
--   lane       jobs of different lanes do not wait for each other: indexing is 'short', Auto-Analyze and the cleaning agent are 'long'
--   retries    how often a job whose worker is gone is started again by itself. 0 for a job that calls the AI, so no call is made twice
--   settings   ids, numbers, switches and single key words. The database refuses any other text, so no name, question or content
ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check;
ALTER TABLE jobs
    ADD CONSTRAINT jobs_kind_check CHECK (kind ~ '^[a-z_]{1,40}$'),
    ALTER COLUMN document_id DROP NOT NULL,
    ADD COLUMN dataset_id uuid,
    ADD COLUMN lane text NOT NULL DEFAULT 'short' CHECK (lane ~ '^[a-z]{1,20}$'),
    ADD COLUMN retries integer NOT NULL DEFAULT 1 CHECK (retries BETWEEN 0 AND 5),
    ADD COLUMN settings jsonb NOT NULL DEFAULT '{}' CONSTRAINT jobs_settings_plain CHECK (
        jsonb_typeof(settings) = 'object' AND length(settings::text) <= 4000
        AND NOT jsonb_path_exists(settings, '$.** ? (@.type() == "string" && !(@ like_regex "^([0-9a-f-]{32,36}|[a-z_]{1,40})$"))')
        AND NOT jsonb_path_exists(settings, '$.** ? (@.type() == "object").keyvalue().key ? (!(@ like_regex "^[a-z_]{1,40}$"))')),
    ADD CONSTRAINT jobs_about_one_thing CHECK (num_nonnulls(document_id, dataset_id) <= 1),
    ADD UNIQUE (id, user_id),
    ADD FOREIGN KEY (dataset_id, user_id) REFERENCES datasets (id, user_id) ON DELETE CASCADE;
DROP INDEX jobs_one_for_a_document;
CREATE UNIQUE INDEX jobs_once ON jobs (user_id, kind, coalesce(document_id, dataset_id, user_id), settings) WHERE status IN ('waiting', 'running');
CREATE INDEX jobs_by_dataset ON jobs (dataset_id, created_at);
GRANT INSERT (dataset_id, lane, retries, settings) ON jobs TO ast_app;

-- What a job answered, for the page that asks later: the answer itself, or the saved report it made. It goes with the job, and
-- so with the dataset, the document, the report or the account it is about.
CREATE TABLE job_results (
    job_id    uuid PRIMARY KEY,
    user_id   uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    response  bytea,
    result_id uuid,
    CHECK (num_nonnulls(response, result_id) = 1),
    FOREIGN KEY (job_id, user_id) REFERENCES jobs (id, user_id) ON DELETE CASCADE,
    FOREIGN KEY (result_id, user_id) REFERENCES results (id, user_id) ON DELETE CASCADE
);
CREATE INDEX job_results_by_result ON job_results (result_id);
ALTER TABLE job_results ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON job_results USING (user_id = ast_current_user()) WITH CHECK (user_id = ast_current_user());
GRANT SELECT, INSERT ON job_results TO ast_app;

DROP FUNCTION ast_jobs_before(uuid);
DROP FUNCTION ast_take_job(integer);
DROP FUNCTION ast_waiting_jobs();

-- As in 0010, for one lane.
CREATE FUNCTION ast_waiting_jobs(p_lane text) RETURNS TABLE (job uuid, place bigint) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, row_number() OVER (ORDER BY w.round, w.served, w.created_at, w.id)
    FROM (SELECT j.id, j.created_at,
                 row_number() OVER (PARTITION BY j.user_id ORDER BY j.created_at, j.id)
                     + (SELECT count(*) FROM jobs r WHERE r.user_id = j.user_id AND r.lane = p_lane AND r.status = 'running') AS round,
                 coalesce((SELECT max(s.started_at) FROM jobs s WHERE s.user_id = j.user_id AND s.lane = p_lane), '-infinity') AS served
          FROM jobs j JOIN users u ON u.id = j.user_id AND NOT u.erasing
          WHERE j.status = 'waiting' AND j.lane = p_lane) w
$$;

-- For a worker: the next job of this lane, of a user who has none running in it. p_kinds: the kinds this worker knows, so that one
-- of an earlier version leaves the others alone. Finished jobs are kept for a day, and the last good answer about each thing longer.
CREATE FUNCTION ast_take_job(p_lease_s integer, p_lane text, p_kinds text[])
    RETURNS TABLE (job uuid, owner uuid, job_kind text, document uuid, number integer, dataset uuid, job_settings jsonb)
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
                                 WHERE n.user_id = j.user_id AND n.kind = j.kind AND n.status = 'done' AND n.created_at > j.created_at
                                   AND coalesce(n.document_id, n.dataset_id, n.user_id) = coalesce(j.document_id, j.dataset_id, j.user_id)));
    SELECT j.id INTO chosen FROM jobs j JOIN ast_waiting_jobs(p_lane) w ON w.job = j.id
        WHERE j.status = 'waiting' AND j.kind = ANY (p_kinds) AND (j.not_before IS NULL OR j.not_before <= clock_timestamp())
          AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.user_id = j.user_id AND r.lane = p_lane AND r.status = 'running')
        ORDER BY w.place LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
    RETURN QUERY UPDATE jobs j SET status = 'running', attempt = j.attempt + 1, started_at = clock_timestamp(), not_before = NULL,
                                   lease_until = clock_timestamp() + make_interval(secs => p_lease_s)
        WHERE j.id = chosen RETURNING j.id, j.user_id, j.kind, j.document_id, j.attempt, j.dataset_id, j.settings;
END $$;
GRANT EXECUTE ON FUNCTION ast_take_job(integer, text, text[]) TO ast_app;

-- How many jobs of its lane come before this waiting job of the user named in the transaction, running ones included. Only the
-- number: nothing about whose they are. NULL when the user has no such waiting job.
CREATE FUNCTION ast_jobs_before(p_job uuid) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.place - 1 + (SELECT count(*) FROM jobs r WHERE r.lane = j.lane AND r.status = 'running' AND r.lease_until > clock_timestamp())
    FROM jobs j CROSS JOIN LATERAL ast_waiting_jobs(j.lane) w
    WHERE w.job = j.id AND j.id = p_job AND j.user_id = ast_current_user()
$$;
GRANT EXECUTE ON FUNCTION ast_jobs_before(uuid) TO ast_app;
