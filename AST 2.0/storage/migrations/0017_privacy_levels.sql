-- Choosing the privacy level, private columns, and the yes to a file whose report says high (step C2 of docs/design/scale-enterprise.md,
-- section 6). The app changes these tables through the functions below only. Each says 'done', or 'not allowed' and nothing was changed.
CREATE FUNCTION ast_set_policy(p_level text, p_backup text, p_high_risk text, p_viewers_download boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    INSERT INTO workspace_policy AS p (workspace_id, level, backup, high_risk, viewers_download, changed_by, changed_at)
        VALUES (ast_current_workspace(), p_level, p_backup, p_high_risk, p_viewers_download, ast_current_user(), clock_timestamp())
        ON CONFLICT (workspace_id) DO UPDATE SET level = EXCLUDED.level, backup = EXCLUDED.backup, high_risk = EXCLUDED.high_risk,
            viewers_download = EXCLUDED.viewers_download, changed_by = EXCLUDED.changed_by, changed_at = EXCLUDED.changed_at;
    RETURN 'done';
END $$;

-- ── private columns ─────────────────────────────────────────────────────────
-- private: the values are never sent. Not private: an owner says that a column was recognised wrongly.
CREATE TABLE dataset_column_rules (
    dataset_id uuid NOT NULL REFERENCES datasets (id) ON DELETE CASCADE,
    name       text NOT NULL CHECK (length(name) BETWEEN 1 AND 500),         -- in small letters, spaces tidied
    private    boolean NOT NULL,
    set_by     uuid REFERENCES users (id) ON DELETE SET NULL,
    set_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_id, name)
);
ALTER TABLE dataset_column_rules ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON dataset_column_rules FOR SELECT USING (EXISTS (SELECT 1 FROM datasets d WHERE d.id = dataset_id
    AND d.workspace_id = (SELECT ast_current_workspace())) AND (SELECT ast_workspace_role()) IS NOT NULL);
GRANT SELECT ON dataset_column_rules TO ast_app;
CREATE FUNCTION ast_mark_column(p_dataset uuid, p_name text, p_private boolean) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE role text := ast_workspace_role();
BEGIN
    IF role IS NULL OR role = 'viewer' OR (NOT p_private AND role <> 'owner') THEN RETURN 'not allowed'; END IF;
    PERFORM 1 FROM datasets WHERE id = p_dataset AND workspace_id = ast_current_workspace() FOR UPDATE;
    IF NOT FOUND THEN RETURN 'no dataset'; END IF;
    IF (SELECT count(*) FROM dataset_column_rules WHERE dataset_id = p_dataset) >= 2000 THEN RETURN 'too many'; END IF;
    INSERT INTO dataset_column_rules (dataset_id, name, private, set_by) VALUES (p_dataset, p_name, p_private, ast_current_user())
        ON CONFLICT (dataset_id, name) DO UPDATE SET private = EXCLUDED.private, set_by = EXCLUDED.set_by, set_at = now();
    RETURN 'done';
END $$;
-- A dataset made from a join keeps the private columns of the datasets it was made from.
CREATE FUNCTION ast_keep_private_columns() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    INSERT INTO dataset_column_rules (dataset_id, name, private, set_by)
        SELECT DISTINCT ON (r.name) NEW.id, r.name, true, NULL::uuid FROM dataset_column_rules r
            JOIN result_sources s ON s.dataset_id = r.dataset_id AND s.workspace_id = NEW.workspace_id
            WHERE s.result_id = NEW.origin_result_id AND r.private ON CONFLICT DO NOTHING;
    RETURN NULL;
END $$;
CREATE TRIGGER datasets_keep_private_columns AFTER INSERT ON datasets FOR EACH ROW WHEN (NEW.origin_result_id IS NOT NULL) EXECUTE FUNCTION ast_keep_private_columns();

-- ── what the report of a dataset says ───────────────────────────────────────
-- Kept so that a question does not have to read the whole file for it. It is about the original file, which never changes.
ALTER TABLE datasets ADD COLUMN personal_data text CHECK (personal_data IN ('none', 'low', 'medium', 'high'));
CREATE FUNCTION ast_note_personal_data(p_dataset uuid, p_level text) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    UPDATE datasets SET personal_data = p_level WHERE id = p_dataset AND workspace_id = ast_current_workspace() AND personal_data IS NULL
        AND ast_workspace_role() IN ('owner', 'editor')
$$;

-- ── a yes to a file whose report says high ──────────────────────────────────
-- For one person and one item. It ends when the policy is changed.
CREATE TABLE ai_confirmations (
    person_id   uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    dataset_id  uuid REFERENCES datasets (id) ON DELETE CASCADE,
    document_id uuid REFERENCES documents (id) ON DELETE CASCADE,
    at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (num_nonnulls(dataset_id, document_id) = 1),
    UNIQUE NULLS NOT DISTINCT (person_id, dataset_id, document_id)
);
CREATE INDEX ai_confirmations_by_dataset ON ai_confirmations (dataset_id);
CREATE INDEX ai_confirmations_by_document ON ai_confirmations (document_id);
ALTER TABLE ai_confirmations ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON ai_confirmations FOR SELECT USING (person_id = ast_current_user());
GRANT SELECT ON ai_confirmations TO ast_app;
CREATE FUNCTION ast_confirm_ai(p_item uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    d uuid := (SELECT id FROM datasets WHERE id = p_item AND workspace_id = ast_current_workspace());
    o uuid := (SELECT id FROM documents WHERE id = p_item AND workspace_id = ast_current_workspace());
BEGIN
    IF coalesce(ast_workspace_role(), 'viewer') = 'viewer' OR coalesce(d, o) IS NULL THEN RETURN false; END IF;
    INSERT INTO ai_confirmations (person_id, dataset_id, document_id) VALUES (ast_current_user(), d, o)
        ON CONFLICT (person_id, dataset_id, document_id) DO UPDATE SET at = clock_timestamp();
    RETURN true;
END $$;
CREATE FUNCTION ast_ai_confirmed(p_items uuid[]) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT NOT EXISTS (SELECT 1 FROM unnest(p_items) i WHERE NOT EXISTS (SELECT 1 FROM ai_confirmations c WHERE c.person_id = ast_current_user()
        AND i IN (c.dataset_id, c.document_id) AND c.at > coalesce((SELECT p.changed_at FROM workspace_policy p WHERE p.workspace_id = ast_current_workspace()), '-infinity')))
$$;
REVOKE EXECUTE ON FUNCTION ast_set_policy(text, text, text, boolean), ast_mark_column(uuid, text, boolean), ast_keep_private_columns(), ast_note_personal_data(uuid, text),
    ast_confirm_ai(uuid), ast_ai_confirmed(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_set_policy(text, text, text, boolean), ast_mark_column(uuid, text, boolean), ast_note_personal_data(uuid, text),
    ast_confirm_ai(uuid), ast_ai_confirmed(uuid[]) TO ast_app;
