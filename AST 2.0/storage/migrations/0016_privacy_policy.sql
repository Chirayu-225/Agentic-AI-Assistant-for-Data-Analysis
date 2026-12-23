-- What a workspace allows to be sent to the AI (step C1 of docs/design/scale-enterprise.md, section 6.4). A workspace without a row has
-- the starting values below. The app may only read, through one function; changing it comes with the levels (0017).
CREATE TABLE workspace_policy (
    workspace_id     uuid PRIMARY KEY REFERENCES workspaces (id) ON DELETE CASCADE,
    level            text NOT NULL DEFAULT 'standard' CHECK (level IN ('standard', 'strict', 'no_ai')),
    backup           text NOT NULL DEFAULT 'not_high' CHECK (backup IN ('always', 'not_high', 'never')),
    high_risk        text NOT NULL DEFAULT 'ask' CHECK (high_risk IN ('refuse', 'ask', 'allow')),
    viewers_download boolean NOT NULL DEFAULT false,
    changed_by       uuid REFERENCES users (id) ON DELETE SET NULL,
    changed_at       timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE workspace_policy ENABLE ROW LEVEL SECURITY;
CREATE POLICY members_read ON workspace_policy FOR SELECT USING (workspace_id = (SELECT ast_current_workspace()) AND (SELECT ast_workspace_role()) IS NOT NULL);
GRANT SELECT ON workspace_policy TO ast_app;
-- No row at all: this person has no role in the open workspace. Then nothing is sent.
CREATE FUNCTION ast_policy() RETURNS TABLE (level text, backup text, high_risk text, viewers_download boolean) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(p.level, 'standard'), coalesce(p.backup, 'not_high'), coalesce(p.high_risk, 'ask'), coalesce(p.viewers_download, false)
        FROM (SELECT ast_workspace_role() AS role) r LEFT JOIN workspace_policy p ON p.workspace_id = ast_current_workspace() WHERE r.role IS NOT NULL
$$;
REVOKE EXECUTE ON FUNCTION ast_policy() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_policy() TO ast_app;
