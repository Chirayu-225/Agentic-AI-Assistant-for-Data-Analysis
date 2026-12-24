-- What the first attack on the cleaning found in the rules of the database (docs/build-report-cleaning.md).
--   an owner gets the right only while a question really waits, for 7 days, in which the uploader did nothing: no answer, and no going back
--   the table in use cannot be taken away, or replaced by a list that holds a decision, by somebody who may not decide
--   the answers of a version can be completed: an answer that changes no cell gives no new version, and must not be lost

CREATE OR REPLACE FUNCTION ast_cleaning_right(p_dataset uuid) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce((SELECT CASE
        WHEN NOT ast_may_change() THEN ''
        WHEN d.created_by = ast_current_user() THEN 'uploader'
        WHEN ast_workspace_role() IS DISTINCT FROM 'owner' THEN ''
        WHEN m.role IS NULL THEN 'owner: uploader gone'
        WHEN m.role = 'viewer' THEN 'owner: uploader is a viewer'
        WHEN (SELECT min(coalesce(f.since, l.created_at))
                FROM (SELECT DISTINCT ON (p.question) p.question, p.waits, p.rule FROM cleaning_proposals p WHERE p.dataset_id = d.id ORDER BY p.question, p.id DESC) n
                LEFT JOIN LATERAL (SELECT c.choice, c.created_at FROM cleaning_decisions c WHERE c.dataset_id = d.id AND c.question = n.question ORDER BY c.id DESC LIMIT 1) l ON true
                LEFT JOIN LATERAL (SELECT min(p.created_at) AS since FROM cleaning_proposals p WHERE p.dataset_id = d.id AND p.question = n.question AND p.waits
                    AND p.id > coalesce((SELECT max(g.id) FROM cleaning_proposals g WHERE g.dataset_id = d.id AND g.question = n.question AND g.rule = 'gone'), 0)) f ON true
                WHERE n.rule <> 'gone' AND (l.choice = 'open' OR (l.choice IS NULL AND n.waits))) < now() - interval '7 days'
             AND NOT EXISTS (SELECT 1 FROM cleaning_decisions c WHERE c.dataset_id = d.id AND c.created_by = d.created_by AND c.created_at > now() - interval '7 days') THEN 'owner: 7 days'
        ELSE '' END
        FROM datasets d LEFT JOIN workspace_members m ON m.workspace_id = d.workspace_id AND m.user_id = d.created_by
        WHERE d.id = p_dataset AND d.workspace_id = ast_current_workspace()), '')
$$;

-- "decided" is what the app says about its list. The database looks at the list too: it has no answers, and only steps that may run without a person.
CREATE OR REPLACE FUNCTION ast_guard_current_version() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    was text;
    free boolean;
BEGIN
    IF NEW.current_version_id IS NOT DISTINCT FROM OLD.current_version_id OR session_user <> 'ast_app' OR ast_cleaning_right(OLD.id) <> '' THEN RETURN NEW; END IF;
    SELECT kind INTO was FROM dataset_versions WHERE id = OLD.current_version_id;
    IF NEW.current_version_id IS NULL AND NOT FOUND THEN RETURN NEW; END IF;          -- the version itself is gone, with its dataset
    SELECT v.kind = 'upload' OR coalesce((SELECT NOT l.decided AND l.answers = '{}' AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(l.ops) o
                WHERE o ->> 'op' NOT IN ('use_layout', 'name_columns', 'trim', 'set_blank', 'keep_text', 'parse_number', 'parse_date', 'parse_bool'))
            FROM cleaning_lists l WHERE l.version_id = v.id), false) INTO free
        FROM dataset_versions v WHERE v.id = NEW.current_version_id;
    IF coalesce(was, 'upload') = 'upload' AND coalesce(free, false) THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'only the person who added this data decides about its cleaning' USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE POLICY deciders_complete ON cleaning_lists FOR UPDATE USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_may_change()) AND ast_cleaning_right(dataset_id) <> '')
    WITH CHECK (workspace_id = (SELECT ast_current_workspace()));
GRANT UPDATE (answers) ON cleaning_lists TO ast_app;
