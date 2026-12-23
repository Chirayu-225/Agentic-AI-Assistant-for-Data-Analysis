-- Workspaces (step A1 of docs/design/scale-enterprise.md). What belonged to a user now belongs to a workspace.
-- Everybody has a personal workspace with THE SAME ID as the user. So every row and every file path is right as it is: user_id is
-- only renamed to workspace_id, and no file moves. created_by says who made a row; it becomes empty when that account is deleted.

CREATE TABLE workspaces (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
    kind       text NOT NULL CHECK (kind IN ('personal', 'team')),
    erasing    boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE workspace_members (
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    role         text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    added_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX workspace_members_by_user ON workspace_members (user_id);
CREATE TABLE workspace_invitations (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    email        text NOT NULL CHECK (email = lower(email) AND position('@' IN email) > 1 AND length(email) <= 320),
    role         text NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    invited_by   uuid REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL DEFAULT now() + interval '14 days',
    UNIQUE (workspace_id, email)
);
CREATE INDEX workspace_invitations_by_email ON workspace_invitations (email);

-- A personal workspace comes with its user, is being deleted when the user is, and goes first, with everything in it.
CREATE FUNCTION ast_personal_workspace() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO workspaces (id, name, kind, erasing, created_at) VALUES (NEW.id, 'Personal', 'personal', NEW.erasing, NEW.created_at);
        INSERT INTO workspace_members (workspace_id, user_id, role, added_at) VALUES (NEW.id, NEW.id, 'owner', NEW.created_at);
    ELSE
        UPDATE workspaces SET erasing = NEW.erasing WHERE id = NEW.id AND kind = 'personal';
    END IF;
    RETURN NULL;
END $$;
INSERT INTO workspaces (id, name, kind, erasing, created_at) SELECT id, 'Personal', 'personal', erasing, created_at FROM users;
INSERT INTO workspace_members (workspace_id, user_id, role, added_at) SELECT id, id, 'owner', created_at FROM users;
CREATE TRIGGER users_personal_workspace AFTER INSERT OR UPDATE OF erasing ON users FOR EACH ROW EXECUTE FUNCTION ast_personal_workspace();
CREATE FUNCTION ast_drop_personal_workspace() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM workspaces WHERE id = OLD.id AND kind = 'personal';
    RETURN OLD;
END $$;
CREATE TRIGGER users_personal_workspace_goes BEFORE DELETE ON users FOR EACH ROW EXECUTE FUNCTION ast_drop_personal_workspace();

-- The rename, and who made a row. The rows of dataset_versions and history refuse changes, so their triggers rest while the new
-- column is filled. Nothing else of any row is touched.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results', 'result_sources', 'jobs', 'job_results'] LOOP
        EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', t, t || '_user_id_fkey');
        EXECUTE format('ALTER TABLE %I RENAME COLUMN user_id TO workspace_id', t);
        EXECUTE format('ALTER TABLE %I ADD FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results', 'jobs'] LOOP
        EXECUTE format('ALTER TABLE %I ADD COLUMN created_by uuid', t);
        EXECUTE format('ALTER TABLE %I DISABLE TRIGGER USER', t);
        EXECUTE format('UPDATE %I SET created_by = workspace_id', t);
        EXECUTE format('ALTER TABLE %I ENABLE TRIGGER USER', t);
    END LOOP;
END $$;
SET CONSTRAINTS ALL IMMEDIATE;          -- the checks that the updates above put off
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results', 'jobs'] LOOP
        EXECUTE format('ALTER TABLE %I ALTER COLUMN created_by SET DEFAULT ast_current_user()', t);
        EXECUTE format('ALTER TABLE %I ADD FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL', t);
        EXECUTE format('CREATE INDEX %I ON %I (created_by)', t || '_by_maker', t);
    END LOOP;
END $$;

-- created_by is always the person of the transaction: the app may write every other column of a new row, not this one.
DO $$
DECLARE t text; names text;
BEGIN
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results'] LOOP
        SELECT string_agg(quote_ident(attname), ', ') INTO names FROM pg_attribute
            WHERE attrelid = t::regclass AND attnum > 0 AND NOT attisdropped AND attname <> 'created_by';
        EXECUTE format('REVOKE INSERT ON %I FROM ast_app', t);
        EXECUTE format('GRANT INSERT (%s) ON %I TO ast_app', names, t);
    END LOOP;
END $$;

-- The files of a team lie in workspaces/<its id>/, those of a personal workspace stay in users/<its id>/.
ALTER TABLE dataset_versions DROP CONSTRAINT dataset_versions_check;
ALTER TABLE dataset_versions ADD CONSTRAINT dataset_versions_file_path CHECK (position('..' IN file_path) = 0
    AND (starts_with(file_path, 'users/' || workspace_id || '/') OR starts_with(file_path, 'workspaces/' || workspace_id || '/')));
ALTER TABLE results DROP CONSTRAINT results_check;
ALTER TABLE results ADD CONSTRAINT results_file_path CHECK (position('..' IN file_path) = 0
    AND (starts_with(file_path, 'users/' || workspace_id || '/') OR starts_with(file_path, 'workspaces/' || workspace_id || '/')));
ALTER TABLE erasures DROP CONSTRAINT erasures_path_check;
ALTER TABLE erasures ADD CONSTRAINT erasures_path_check CHECK (position('..' IN path) = 0 AND (starts_with(path, 'users/') OR starts_with(path, 'workspaces/')));

-- One change to a fixed row is allowed: the name of the person who made it goes with the account.
CREATE FUNCTION ast_only_forget_person() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.created_by IS NULL THEN
        OLD.created_by := NULL;
        IF NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
    END IF;
    RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME;
END $$;
DROP TRIGGER dataset_versions_fixed ON dataset_versions;
DROP TRIGGER history_fixed ON history;
CREATE TRIGGER dataset_versions_fixed BEFORE UPDATE ON dataset_versions FOR EACH ROW EXECUTE FUNCTION ast_only_forget_person();
CREATE TRIGGER history_fixed BEFORE UPDATE ON history FOR EACH ROW EXECUTE FUNCTION ast_only_forget_person();

-- Until roles exist (0013) each person sees their personal workspace only.
ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_invitations ENABLE ROW LEVEL SECURITY;            -- and no rule: closed to the app
CREATE POLICY own_rows ON workspaces FOR SELECT USING (id = ast_current_user());
CREATE POLICY own_rows ON workspace_members FOR SELECT USING (user_id = ast_current_user());
GRANT SELECT ON workspaces, workspace_members TO ast_app;

-- The functions of 0004 to 0011 that name the renamed column. Otherwise they are as they were.
-- Jobs take turns by the person who started them (created_by), and none is taken while that account or the workspace is being deleted.
CREATE OR REPLACE FUNCTION ast_erase_result(p_result uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := public.ast_current_user();
BEGIN
    INSERT INTO erasures (path) SELECT file_path FROM results WHERE id = p_result AND workspace_id = me AND file_path IS NOT NULL
        ON CONFLICT DO NOTHING;
    DELETE FROM results WHERE id = p_result AND workspace_id = me;
    RETURN FOUND;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_history(p_entry uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM history WHERE id = p_entry AND workspace_id = public.ast_current_user();
    RETURN FOUND;
END $$;

CREATE OR REPLACE FUNCTION ast_note_upload(p_sha256 text) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := ast_current_user();
BEGIN
    IF EXISTS (SELECT 1 FROM datasets WHERE workspace_id = me AND left(file_sha256, 32) = left(p_sha256, 32))
       OR EXISTS (SELECT 1 FROM documents WHERE workspace_id = me AND left(file_sha256, 32) = left(p_sha256, 32)) THEN RETURN; END IF;
    INSERT INTO erasures (path) VALUES ('users/' || me || '/uploads/' || left(p_sha256, 32) || '.bin') ON CONFLICT DO NOTHING;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_dataset(p_dataset uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me     uuid := ast_current_user();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM datasets WHERE id = p_dataset AND workspace_id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) SELECT file_path FROM dataset_versions
        WHERE dataset_id = p_dataset AND workspace_id = me AND NOT starts_with(file_path, 'users/' || me || '/uploads/') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_result(s.result_id) FROM result_sources s WHERE s.dataset_id = p_dataset AND s.workspace_id = me;
    PERFORM ast_erase_details(p_dataset, v_name);
    DELETE FROM datasets WHERE id = p_dataset AND workspace_id = me;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_document(p_document uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    me     uuid := ast_current_user();
    v_name text;
    v_sha  text;
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    SELECT name, file_sha256 INTO v_name, v_sha FROM documents WHERE id = p_document AND workspace_id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO erasures (path) VALUES ('users/' || me || '/index/' || replace(p_document::text, '-', '')),
                                       ('users/' || me || '/chroma') ON CONFLICT DO NOTHING;
    PERFORM ast_erase_details(p_document, v_name);
    DELETE FROM documents WHERE id = p_document AND workspace_id = me;
    PERFORM ast_note_upload(v_sha);
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION ast_erase_user() RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE me uuid := ast_current_user();
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    PERFORM 1 FROM users WHERE id = me FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    DELETE FROM erasures WHERE starts_with(path, 'users/' || me || '/');       -- the whole folder goes
    INSERT INTO erasures (path) VALUES ('users/' || me) ON CONFLICT DO NOTHING;
    UPDATE audit_entries SET detail = NULL, detail_salt = NULL
        WHERE actor = (SELECT audit_actor FROM users WHERE id = me) AND detail IS NOT NULL;
    DELETE FROM users WHERE id = me;                    -- the personal workspace goes with it, and every table with a workspace_id
    RETURN true;
END $$;

CREATE OR REPLACE FUNCTION ast_waiting_jobs(p_lane text) RETURNS TABLE (job uuid, place bigint) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.id, row_number() OVER (ORDER BY w.round, w.served, w.created_at, w.id)
    FROM (SELECT j.id, j.created_at,
                 row_number() OVER (PARTITION BY j.created_by ORDER BY j.created_at, j.id)
                     + (SELECT count(*) FROM jobs r WHERE r.created_by = j.created_by AND r.lane = p_lane AND r.status = 'running') AS round,
                 coalesce((SELECT max(s.started_at) FROM jobs s WHERE s.created_by = j.created_by AND s.lane = p_lane), '-infinity') AS served
          FROM jobs j JOIN users u ON u.id = j.created_by AND NOT u.erasing JOIN workspaces o ON o.id = j.workspace_id AND NOT o.erasing
          WHERE j.status = 'waiting' AND j.lane = p_lane) w
$$;

CREATE OR REPLACE FUNCTION ast_take_job(p_lease_s integer, p_lane text, p_kinds text[])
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
                                 WHERE n.workspace_id = j.workspace_id AND n.kind = j.kind AND n.status = 'done' AND n.created_at > j.created_at
                                   AND coalesce(n.document_id, n.dataset_id, n.workspace_id) = coalesce(j.document_id, j.dataset_id, j.workspace_id)));
    SELECT j.id INTO chosen FROM jobs j JOIN ast_waiting_jobs(p_lane) w ON w.job = j.id
        WHERE j.status = 'waiting' AND j.kind = ANY (p_kinds) AND (j.not_before IS NULL OR j.not_before <= clock_timestamp())
          AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.created_by = j.created_by AND r.lane = p_lane AND r.status = 'running')
        ORDER BY w.place LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
    RETURN QUERY UPDATE jobs j SET status = 'running', attempt = j.attempt + 1, started_at = clock_timestamp(), not_before = NULL,
                                   lease_until = clock_timestamp() + make_interval(secs => p_lease_s)
        WHERE j.id = chosen RETURNING j.id, j.workspace_id, j.kind, j.document_id, j.attempt, j.dataset_id, j.settings;
END $$;

CREATE OR REPLACE FUNCTION ast_jobs_before(p_job uuid) RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT w.place - 1 + (SELECT count(*) FROM jobs r WHERE r.lane = j.lane AND r.status = 'running' AND r.lease_until > clock_timestamp())
    FROM jobs j CROSS JOIN LATERAL ast_waiting_jobs(j.lane) w
    WHERE w.job = j.id AND j.id = p_job AND j.workspace_id = ast_current_user()
$$;
