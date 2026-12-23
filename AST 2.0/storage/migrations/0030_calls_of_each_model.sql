-- The AI calls of each model, one row for each UTC day (step P1 of docs/design/phase-2.md). It says nothing about anybody.
-- The provider limits each model by itself, so one total for all of them would let it refuse long before the app does.
CREATE TABLE usage_models (
    day   date NOT NULL,
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 200),
    calls integer NOT NULL DEFAULT 0 CHECK (calls >= 0),
    PRIMARY KEY (day, model)
);
GRANT SELECT, INSERT, UPDATE (calls) ON usage_models TO ast_app;
