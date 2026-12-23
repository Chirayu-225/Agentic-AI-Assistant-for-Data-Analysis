-- Calculations that an AI program outside of the app asked for (step X5 of docs/design/mcp-a2a.md). They are saved like the other results, with
-- the access token they came through. Deleting the dataset deletes them, as it does with every result made from it.
ALTER TABLE results DROP CONSTRAINT results_kind_check;
ALTER TABLE results ADD CONSTRAINT results_kind_check CHECK (kind IN ('auto_analyze', 'join', 'outside_calculation'));
ALTER TABLE results ADD COLUMN outside_token uuid REFERENCES outside_tokens (id) ON DELETE SET NULL;
ALTER TABLE results ADD CONSTRAINT results_from_outside CHECK (outside_token IS NULL OR kind = 'outside_calculation');
CREATE INDEX results_by_outside_token ON results (outside_token) WHERE outside_token IS NOT NULL;
GRANT INSERT (outside_token) ON results TO ast_app;              -- set when it is saved, and never changed by the app
