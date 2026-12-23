-- The one AI call of a weekly brief, and explanations that are saved (steps W3 and R2 of docs/design/phase-2.md, sections 6.1, 7.2 and 8).
-- A call is written down before it is made, so that nothing that breaks in between makes it twice.
ALTER TABLE briefs ADD COLUMN ai_calls integer NOT NULL DEFAULT 0 CHECK (ai_calls BETWEEN 0 AND 4);         -- one by itself, and three when a person asks
CREATE FUNCTION ast_note_brief_call(p_brief uuid, p_by_hand boolean) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NOT ast_may_change() THEN RETURN false; END IF;
    UPDATE briefs SET ai_calls = ai_calls + 1 WHERE id = p_brief AND workspace_id = ast_current_workspace() AND state = 'draft' AND ai_calls < CASE WHEN p_by_hand THEN 4 ELSE 1 END;
    RETURN FOUND;
END $$;
REVOKE EXECUTE ON FUNCTION ast_note_brief_call(uuid, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ast_note_brief_call(uuid, boolean) TO ast_app;

-- 'outside_calculation' belongs to the access for AI programs outside of the app (0023). It is named here so that it stays allowed whichever of the two comes first.
ALTER TABLE results DROP CONSTRAINT results_kind_check;
ALTER TABLE results ADD CONSTRAINT results_kind_check CHECK (kind IN ('auto_analyze', 'join', 'outside_calculation', 'explanation', 'investigation'));
