-- Row rules: a row is visible and writable only for the user named in the current transaction. No user named: no rows.
CREATE FUNCTION ast_current_user() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('ast.user_id', true), '')::uuid $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['datasets', 'dataset_versions', 'documents', 'history', 'results', 'result_sources', 'usage_daily'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY own_rows ON %I USING (user_id = ast_current_user()) WITH CHECK (user_id = ast_current_user())', t);
    END LOOP;
END $$;
ALTER TABLE audit_entries ENABLE ROW LEVEL SECURITY;   -- and no rule at all: closed to the app until its functions exist

-- Never changed: versions, history and audit entries.
CREATE FUNCTION ast_refuse_change() RETURNS trigger LANGUAGE plpgsql
    AS $$ BEGIN RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME; END $$;
CREATE FUNCTION ast_only_erase_detail() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.detail IS NULL AND NEW.detail_salt IS NULL
       AND (NEW.seq, NEW.created_at, NEW.actor, NEW.dataset_id, NEW.body, NEW.detail_sha256, NEW.prev, NEW.hash)
           IS NOT DISTINCT FROM (OLD.seq, OLD.created_at, OLD.actor, OLD.dataset_id, OLD.body, OLD.detail_sha256, OLD.prev, OLD.hash)
    THEN RETURN NEW; END IF;
    RAISE EXCEPTION 'audit_entries rows are immutable';
END $$;
CREATE TRIGGER dataset_versions_fixed BEFORE UPDATE ON dataset_versions FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER dataset_versions_kept BEFORE TRUNCATE ON dataset_versions FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER history_fixed BEFORE UPDATE ON history FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER history_kept BEFORE TRUNCATE ON history FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER audit_entries_fixed BEFORE UPDATE ON audit_entries FOR EACH ROW EXECUTE FUNCTION ast_only_erase_detail();
CREATE TRIGGER audit_entries_kept_row BEFORE DELETE ON audit_entries FOR EACH ROW EXECUTE FUNCTION ast_refuse_change();
CREATE TRIGGER audit_entries_kept BEFORE TRUNCATE ON audit_entries FOR EACH STATEMENT EXECUTE FUNCTION ast_refuse_change();

-- Rights of the app's role: exactly what it needs, and no DELETE on anything that belongs to a user.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ast_app;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_current_user() TO ast_app;

GRANT SELECT, INSERT (id, email, display_name, audit_actor, created_at), UPDATE (display_name, erasing) ON users TO ast_app;
GRANT SELECT, INSERT, UPDATE (email, verified_emails) ON identities TO ast_app;
GRANT SELECT, INSERT, UPDATE (last_seen, ended_at) ON sessions TO ast_app;
GRANT SELECT, INSERT, UPDATE (name, current_version_id) ON datasets TO ast_app;
GRANT SELECT, INSERT ON dataset_versions, history, result_sources TO ast_app;
GRANT SELECT, INSERT, UPDATE (title, response, redo_counts) ON results TO ast_app;
GRANT SELECT, INSERT, UPDATE (name, status, chunk_count, pii_report, tables) ON documents TO ast_app;
GRANT SELECT, INSERT, UPDATE (calls) ON usage_daily TO ast_app;
GRANT SELECT, DELETE ON erasures TO ast_app;            -- a to-do list of paths: crossed off once the files are gone
GRANT SELECT ON schema_migrations TO ast_app;
