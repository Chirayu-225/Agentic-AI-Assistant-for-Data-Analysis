-- The weekly brief: a draft that is made from computed facts, and that a person approves (step W2 of docs/design/phase-2.md, section 6.1).
-- What may happen to a brief is decided here: the app cannot add one, approve one or change one that was decided, except through the functions below.
CREATE TABLE briefs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    week_start   date NOT NULL CHECK (extract(isodow FROM week_start) = 1),
    revision     integer NOT NULL CHECK (revision >= 1),
    state        text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'approved', 'rejected', 'expired', 'replaced')),
    facts        text NOT NULL CHECK (facts IS JSON OBJECT AND length(facts) <= 1000000),      -- every figure that is shown, as it was computed
    lines        text NOT NULL CHECK (lines IS JSON ARRAY AND length(lines) <= 100000),        -- the text: {"text"}, and {"by", "typed"} where a person wrote it
    metric_versions uuid[] NOT NULL,
    sha256       text NOT NULL,                                               -- of the text and the facts. Approving names it
    created_by   uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    decided_by   uuid REFERENCES users (id) ON DELETE SET NULL,
    decided_at   timestamptz,
    UNIQUE (workspace_id, week_start, revision),
    UNIQUE (id, workspace_id),
    CHECK ((decided_at IS NOT NULL) = (state IN ('approved', 'rejected')) OR state = 'replaced')
);
CREATE UNIQUE INDEX briefs_one_approved ON briefs (workspace_id, week_start) WHERE state = 'approved';
CREATE UNIQUE INDEX briefs_one_draft ON briefs (workspace_id, week_start) WHERE state = 'draft';
CREATE INDEX briefs_maker ON briefs (created_by);
CREATE INDEX briefs_decider ON briefs (decided_by);

CREATE TABLE brief_sources (
    brief_id     uuid NOT NULL,
    feed_id      uuid NOT NULL,                                               -- not linked: the regular table may go, the brief stays
    dataset_id   uuid NOT NULL,
    version_id   uuid NOT NULL,
    complete_to  date NOT NULL,
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    PRIMARY KEY (brief_id, feed_id),
    FOREIGN KEY (brief_id, workspace_id) REFERENCES briefs (id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (version_id, dataset_id, workspace_id) REFERENCES dataset_versions (id, dataset_id, workspace_id) ON DELETE CASCADE
);
CREATE INDEX brief_sources_version ON brief_sources (version_id);
CREATE INDEX brief_sources_dataset ON brief_sources (dataset_id);
CREATE INDEX brief_sources_workspace ON brief_sources (workspace_id);

-- Who wrote in a brief. Its text names the number, so that a deleted account leaves no trace in it.
CREATE TABLE brief_writers (
    brief_id     uuid NOT NULL,
    no           integer NOT NULL CHECK (no BETWEEN 1 AND 1000),
    workspace_id uuid NOT NULL REFERENCES workspaces (id) ON DELETE CASCADE,
    user_id      uuid DEFAULT ast_current_user() REFERENCES users (id) ON DELETE SET NULL,
    PRIMARY KEY (brief_id, no),
    FOREIGN KEY (brief_id, workspace_id) REFERENCES briefs (id, workspace_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX brief_writers_once ON brief_writers (brief_id, user_id);
CREATE INDEX brief_writers_person ON brief_writers (user_id);
CREATE INDEX brief_writers_workspace ON brief_writers (workspace_id);

-- The facts never change. The text changes while it is a draft. Afterwards only an approved one can become replaced, and a deleted account is taken out.
CREATE FUNCTION ast_guard_brief() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.id, NEW.workspace_id, NEW.week_start, NEW.revision, NEW.facts, NEW.metric_versions, NEW.created_at) IS DISTINCT FROM (OLD.id, OLD.workspace_id, OLD.week_start, OLD.revision, OLD.facts, OLD.metric_versions, OLD.created_at)
            OR (NEW.created_by IS DISTINCT FROM OLD.created_by AND NEW.created_by IS NOT NULL) THEN
            RAISE EXCEPTION 'the facts of a brief are fixed';
        END IF;
        IF OLD.state <> 'draft' AND (NEW.lines IS DISTINCT FROM OLD.lines OR NEW.decided_at IS DISTINCT FROM OLD.decided_at
            OR (NEW.decided_by IS DISTINCT FROM OLD.decided_by AND NEW.decided_by IS NOT NULL)
            OR (NEW.state <> OLD.state AND NOT (OLD.state = 'approved' AND NEW.state = 'replaced'))) THEN
            RAISE EXCEPTION 'a brief that was decided is fixed';
        END IF;
    END IF;
    NEW.sha256 := encode(sha256(convert_to(NEW.facts || E'\n' || NEW.lines, 'UTF8')), 'hex');
    RETURN NEW;
END $$;
CREATE TRIGGER briefs_guarded BEFORE INSERT OR UPDATE ON briefs FOR EACH ROW EXECUTE FUNCTION ast_guard_brief();
CREATE TRIGGER briefs_kept BEFORE TRUNCATE ON briefs FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();

-- A brief holds figures of its files, so it goes with each of them.
CREATE FUNCTION ast_brief_without_source() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    DELETE FROM briefs WHERE id = OLD.brief_id;
    RETURN NULL;
END $$;
CREATE TRIGGER brief_sources_gone AFTER DELETE ON brief_sources FOR EACH ROW EXECUTE FUNCTION ast_brief_without_source();

ALTER TABLE briefs ENABLE ROW LEVEL SECURITY;
ALTER TABLE brief_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE brief_writers ENABLE ROW LEVEL SECURITY;
-- Viewers see what was approved, also after a correction replaced it. A draft is not for them.
CREATE POLICY members_read ON briefs FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL
    AND ((SELECT ast_may_change()) OR state = 'approved' OR (state = 'replaced' AND decided_at IS NOT NULL)));
CREATE POLICY editors_change ON briefs FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND state = 'draft')
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()));
CREATE POLICY members_read ON brief_sources FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND EXISTS (SELECT 1 FROM briefs b WHERE b.id = brief_id));
CREATE POLICY members_read ON brief_writers FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND EXISTS (SELECT 1 FROM briefs b WHERE b.id = brief_id));
CREATE POLICY editors_add ON brief_writers FOR INSERT WITH CHECK (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change())
    AND EXISTS (SELECT 1 FROM briefs b WHERE b.id = brief_id AND b.state = 'draft'));
GRANT SELECT, UPDATE (lines) ON briefs TO ast_app;
GRANT SELECT ON brief_sources TO ast_app;
GRANT SELECT, INSERT (brief_id, no, workspace_id) ON brief_writers TO ast_app;

-- Whether everything a brief was computed from is still what counts: the files, up to when they are complete, the definitions and the targets.
CREATE FUNCTION ast_brief_is_current(p_brief uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_may_change() AND EXISTS (SELECT 1 FROM briefs b WHERE b.id = p_brief AND b.workspace_id = ast_current_workspace()
        AND NOT EXISTS (SELECT 1 FROM brief_sources s WHERE s.brief_id = b.id AND NOT EXISTS (
            SELECT 1 FROM feed_files x JOIN datasets d ON d.id = x.dataset_id WHERE x.feed_id = s.feed_id AND x.state = 'current' AND x.dataset_id = s.dataset_id
                AND x.complete_to = s.complete_to AND d.current_version_id = s.version_id))
        AND NOT EXISTS (SELECT 1 FROM unnest(b.metric_versions) AS v(id) WHERE NOT EXISTS (
            SELECT 1 FROM metric_versions m WHERE m.id = v.id AND m.version_no = (SELECT max(n.version_no) FROM metric_versions n WHERE n.metric_id = m.metric_id)))
        AND NOT EXISTS (SELECT 1 FROM kpis k JOIN metric_versions m ON m.metric_id = k.metric_id WHERE m.id = ANY (b.metric_versions) AND k.changed_at > b.created_at))
$$;

-- Adds a draft. Without p_again only when the week has none, so that two workers cannot make it twice. A draft that is there is replaced.
CREATE FUNCTION ast_add_brief(p_week date, p_facts text, p_lines text, p_metric_versions uuid[], p_sources json, p_again boolean) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    here uuid := ast_current_workspace();
    made uuid;
BEGIN
    IF NOT ast_may_change() THEN RETURN NULL; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('brief ' || here, 7215003));
    IF NOT p_again AND EXISTS (SELECT 1 FROM briefs WHERE workspace_id = here AND week_start = p_week) THEN RETURN NULL; END IF;
    UPDATE briefs SET state = 'replaced' WHERE workspace_id = here AND week_start = p_week AND state = 'draft';
    INSERT INTO briefs (workspace_id, week_start, revision, facts, lines, metric_versions, sha256)
        SELECT here, p_week, 1 + coalesce(max(revision), 0), p_facts, p_lines, p_metric_versions, '' FROM briefs WHERE workspace_id = here AND week_start = p_week RETURNING id INTO made;
    INSERT INTO brief_sources (brief_id, feed_id, dataset_id, version_id, complete_to, workspace_id)
        SELECT made, s.feed_id, s.dataset_id, s.version_id, s.complete_to, here FROM json_to_recordset(p_sources) AS s(feed_id uuid, dataset_id uuid, version_id uuid, complete_to date);
    RETURN made;
END $$;

-- Approves or rejects exactly what the person saw. The role, the state, the text, the facts and the data are looked at in one transaction.
CREATE FUNCTION ast_decide_brief(p_brief uuid, p_sha256 text, p_approve boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE b briefs;
BEGIN
    IF NOT ast_may_change() THEN RETURN 'not allowed'; END IF;
    SELECT * INTO b FROM briefs WHERE id = p_brief AND workspace_id = ast_current_workspace() FOR UPDATE;
    IF NOT FOUND THEN RETURN 'none'; END IF;
    IF b.state <> 'draft' THEN RETURN 'decided'; END IF;
    IF b.created_at < now() - interval '14 days' THEN
        UPDATE briefs SET state = 'expired' WHERE id = b.id;
        RETURN 'expired';
    END IF;
    IF b.sha256 <> p_sha256 THEN RETURN 'changed'; END IF;
    IF p_approve THEN
        IF NOT ast_brief_is_current(b.id) THEN RETURN 'data'; END IF;
        UPDATE briefs SET state = 'replaced' WHERE workspace_id = b.workspace_id AND week_start = b.week_start AND state = 'approved';
    END IF;
    UPDATE briefs SET state = CASE WHEN p_approve THEN 'approved' ELSE 'rejected' END, decided_by = ast_current_user(), decided_at = now() WHERE id = b.id;
    RETURN 'done';
END $$;

-- For a worker, once a minute: a draft that nobody approved ends after 14 days.
CREATE FUNCTION ast_end_briefs(p_now timestamptz) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n integer;
BEGIN
    UPDATE briefs SET state = 'expired' WHERE state = 'draft' AND created_at < p_now - interval '14 days';
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END $$;

CREATE FUNCTION ast_erase_brief(p_brief uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(7215002);
    IF ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN false; END IF;
    DELETE FROM briefs WHERE id = p_brief AND workspace_id = ast_current_workspace();
    RETURN FOUND;
END $$;
REVOKE EXECUTE ON FUNCTION ast_brief_is_current(uuid), ast_add_brief(date, text, text, uuid[], json, boolean), ast_decide_brief(uuid, text, boolean), ast_end_briefs(timestamptz), ast_erase_brief(uuid),
    ast_guard_brief(), ast_brief_without_source() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_brief_is_current(uuid), ast_add_brief(date, text, text, uuid[], json, boolean), ast_decide_brief(uuid, text, boolean), ast_end_briefs(timestamptz), ast_erase_brief(uuid) TO ast_app;

-- As in 0032. A brief that a colleague made or approved goes with its file too, so an editor cannot delete that file.
CREATE OR REPLACE FUNCTION ast_others_use(p_kind text, p_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT ast_workspace_role() IS NOT NULL AND EXISTS (
        SELECT created_by FROM history WHERE workspace_id = ast_current_workspace()
            AND CASE p_kind WHEN 'dataset' THEN dataset_id = p_id WHEN 'document' THEN document_id = p_id ELSE false END AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT r.created_by FROM results r JOIN result_sources s ON s.result_id = r.id AND s.workspace_id = r.workspace_id
            WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND r.workspace_id = ast_current_workspace() AND r.created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT created_by FROM dataset_versions WHERE p_kind = 'dataset' AND dataset_id = p_id AND version_no > 1
            AND workspace_id = ast_current_workspace() AND created_by IS DISTINCT FROM ast_current_user()
        UNION ALL SELECT f.created_by FROM feeds f JOIN feed_files x ON x.feed_id = f.id WHERE p_kind = 'dataset' AND x.dataset_id = p_id AND x.state = 'current'
            AND f.workspace_id = ast_current_workspace() AND NOT ast_may_erase_feed(f.id)
        UNION ALL SELECT b.created_by FROM briefs b JOIN brief_sources s ON s.brief_id = b.id WHERE p_kind = 'dataset' AND s.dataset_id = p_id AND b.workspace_id = ast_current_workspace()
            AND (b.created_by IS DISTINCT FROM ast_current_user() OR (b.decided_at IS NOT NULL AND b.decided_by IS DISTINCT FROM ast_current_user())))
$$;
