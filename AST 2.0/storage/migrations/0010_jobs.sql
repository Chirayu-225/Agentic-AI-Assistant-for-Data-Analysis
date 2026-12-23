-- The job queue (step S4 of docs/design/scale-enterprise.md). For now it holds one kind of job: indexing a document.
-- A row holds ids, the state and how far the job is: never a file name, a content or a question. Why a job failed is kept with
-- its document (documents.error), as the sentence the user sees.
CREATE TABLE jobs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('index_document')),
    document_id uuid NOT NULL,
    status      text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'running', 'done', 'failed', 'interrupted', 'cancelled')),
    attempt     integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),    -- a result counts only with the number of the current attempt
    crashes     integer NOT NULL DEFAULT 0 CHECK (crashes >= 0),    -- how often its lease ran out
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    not_before  timestamptz,                                        -- put back, to be taken again a little later
    started_at  timestamptz,
    lease_until timestamptz,                                        -- of a running job: after it the job belongs to nobody
    ended_at    timestamptz,
    stage       text CHECK (stage ~ '^[a-z]{1,20}$'),
    stage_done  integer,
    stage_total integer,
    CHECK (status <> 'running' OR (lease_until IS NOT NULL AND started_at IS NOT NULL)),
    FOREIGN KEY (document_id, user_id) REFERENCES documents (id, user_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX jobs_one_for_a_document ON jobs (user_id, document_id) WHERE status IN ('waiting', 'running');
CREATE INDEX jobs_by_user ON jobs (user_id, created_at);
CREATE INDEX jobs_by_document ON jobs (document_id, created_at);
CREATE INDEX jobs_open ON jobs (status) WHERE status IN ('waiting', 'running');

ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON jobs USING (user_id = ast_current_user()) WITH CHECK (user_id = ast_current_user());
GRANT SELECT, INSERT (user_id, kind, document_id, status, attempt, started_at, lease_until),
      UPDATE (status, not_before, lease_until, ended_at, stage, stage_done, stage_total) ON jobs TO ast_app;

-- The waiting jobs in the order in which they are taken. Users take turns: first everybody's first job, then everybody's second.
-- Within a round the user who was served longest ago comes first. A job that is running is its user's turn in the first round.
-- So one person with many documents does not make the others wait, also with one worker. Not for the app: it is about all users.
CREATE FUNCTION ast_waiting_jobs() RETURNS TABLE (job uuid, place bigint) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, row_number() OVER (ORDER BY w.round, w.served, w.created_at, w.id)
    FROM (SELECT j.id, j.created_at,
                 row_number() OVER (PARTITION BY j.user_id ORDER BY j.created_at, j.id)
                     + (SELECT count(*) FROM jobs r WHERE r.user_id = j.user_id AND r.status = 'running') AS round,
                 coalesce((SELECT max(s.started_at) FROM jobs s WHERE s.user_id = j.user_id), '-infinity') AS served
          FROM jobs j JOIN users u ON u.id = j.user_id AND NOT u.erasing
          WHERE j.status = 'waiting') w
$$;

-- For a worker: the next job of a user who has none running, now marked as running with a new attempt number. No row: nothing to do.
-- First it looks after jobs whose worker is gone: the first time the job waits again, the second time it is interrupted.
-- Workers take turns here, so a job is taken once. Finished jobs are kept for a day.
CREATE FUNCTION ast_take_job(p_lease_s integer) RETURNS TABLE (job uuid, owner uuid, job_kind text, document uuid, number integer)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    lost record;
    chosen uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(7215003);
    FOR lost IN SELECT j.id, j.document_id FROM jobs j WHERE j.status = 'running' AND j.lease_until < clock_timestamp() LOOP
        PERFORM 1 FROM documents d WHERE d.id = lost.document_id FOR UPDATE;       -- the document first, as everywhere
        UPDATE jobs j SET crashes = j.crashes + 1, lease_until = NULL, stage = NULL, stage_done = NULL, stage_total = NULL,
                          status = CASE WHEN j.crashes = 0 THEN 'waiting' ELSE 'interrupted' END,
                          ended_at = CASE WHEN j.crashes = 0 THEN NULL ELSE clock_timestamp() END
            WHERE j.id = lost.id AND j.status = 'running' AND j.lease_until < clock_timestamp();
        UPDATE documents d SET status = CASE WHEN d.index_id IS NULL THEN 'interrupted' ELSE 'ready' END
            FROM jobs j WHERE j.id = lost.id AND j.status = 'interrupted' AND d.id = lost.document_id AND d.status = 'indexing';
    END LOOP;
    DELETE FROM jobs j WHERE j.ended_at < clock_timestamp() - interval '1 day' AND j.status NOT IN ('waiting', 'running');
    SELECT j.id INTO chosen FROM jobs j JOIN ast_waiting_jobs() w ON w.job = j.id
        WHERE j.status = 'waiting' AND (j.not_before IS NULL OR j.not_before <= clock_timestamp())
          AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.user_id = j.user_id AND r.status = 'running')
        ORDER BY w.place LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
    RETURN QUERY UPDATE jobs j SET status = 'running', attempt = j.attempt + 1, started_at = clock_timestamp(), not_before = NULL,
                                   lease_until = clock_timestamp() + make_interval(secs => p_lease_s)
        WHERE j.id = chosen RETURNING j.id, j.user_id, j.kind, j.document_id, j.attempt;
END $$;
GRANT EXECUTE ON FUNCTION ast_take_job(integer) TO ast_app;

-- How many jobs come before the waiting job of this document of the user named in the transaction, running ones included.
-- Only the number: nothing about whose they are. NULL when the user has no such waiting job.
CREATE FUNCTION ast_jobs_before(p_document uuid) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.place - 1 + (SELECT count(*) FROM jobs r WHERE r.status = 'running' AND r.lease_until > clock_timestamp())
    FROM jobs j JOIN ast_waiting_jobs() w ON w.job = j.id
    WHERE j.document_id = p_document AND j.user_id = ast_current_user()
$$;
GRANT EXECUTE ON FUNCTION ast_jobs_before(uuid) TO ast_app;

-- What was being indexed, or was interrupted, when the app was updated: it is indexed when the first worker runs.
INSERT INTO jobs (user_id, kind, document_id, created_at)
    SELECT user_id, 'index_document', id, coalesce(started_at, created_at) FROM documents WHERE status IN ('indexing', 'interrupted');
UPDATE documents SET status = 'indexing', error = NULL WHERE status = 'interrupted';
