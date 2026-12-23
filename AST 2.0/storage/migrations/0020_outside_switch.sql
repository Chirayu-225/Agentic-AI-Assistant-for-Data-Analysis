-- Whether AI programs outside of this app may get anything from a workspace (step X1 of docs/design/mcp-a2a.md, section 7.1).
-- off: nothing. figures: names, counts and calculated figures. figures_and_text: also passages of documents. The level still counts above it.
ALTER TABLE workspace_policy ADD COLUMN outside_ai text NOT NULL DEFAULT 'off' CHECK (outside_ai IN ('off', 'figures', 'figures_and_text'));

DROP FUNCTION ast_policy();
CREATE FUNCTION ast_policy() RETURNS TABLE (level text, backup text, high_risk text, viewers_download boolean, outside_ai text) LANGUAGE sql STABLE
    SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT coalesce(p.level, 'standard'), coalesce(p.backup, 'not_high'), coalesce(p.high_risk, 'ask'), coalesce(p.viewers_download, false), coalesce(p.outside_ai, 'off')
        FROM (SELECT ast_workspace_role() AS role) r LEFT JOIN workspace_policy p ON p.workspace_id = ast_current_workspace() WHERE r.role IS NOT NULL
$$;

-- For an owner. Allowing more ends every yes to a file with a high report (ast_ai_confirmed looks at changed_at): those were for the app's own AI.
CREATE FUNCTION ast_set_outside(p_outside text) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF ast_workspace_role() IS DISTINCT FROM 'owner' THEN RETURN 'not allowed'; END IF;
    INSERT INTO workspace_policy AS p (workspace_id, outside_ai, changed_by, changed_at)
        VALUES (ast_current_workspace(), p_outside, ast_current_user(), clock_timestamp())
        ON CONFLICT (workspace_id) DO UPDATE SET outside_ai = EXCLUDED.outside_ai, changed_by = EXCLUDED.changed_by,
            changed_at = CASE WHEN EXCLUDED.outside_ai IN ('off', p.outside_ai) THEN p.changed_at ELSE EXCLUDED.changed_at END;
    RETURN 'done';
END $$;
REVOKE EXECUTE ON FUNCTION ast_policy(), ast_set_outside(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_policy(), ast_set_outside(text) TO ast_app;
