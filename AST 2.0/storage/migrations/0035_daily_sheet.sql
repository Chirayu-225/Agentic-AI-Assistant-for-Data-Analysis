-- A shared sheet that a regular table is read from once a day (step M4 of docs/design/phase-2.md). Only an owner sets the link, and it is
-- not shown in full again. What came of the last try is kept, so that the page can say it.
ALTER TABLE schedules
    ADD COLUMN link text CHECK (length(link) BETWEEN 20 AND 300),
    ADD COLUMN last_try timestamptz,
    ADD COLUMN last_state text CHECK (last_state IN ('new', 'same', 'held', 'failed')),
    ADD COLUMN last_said text NOT NULL DEFAULT '' CHECK (length(last_said) <= 400),
    ADD CONSTRAINT schedules_link CHECK (kind = 'fetch' OR link IS NULL);
CREATE OR REPLACE TRIGGER schedules_set BEFORE INSERT OR UPDATE OF weekday, at_time, time_zone, enabled, link ON schedules FOR EACH ROW EXECUTE FUNCTION ast_set_schedule();
GRANT INSERT (link), UPDATE (link, last_try, last_state, last_said) ON schedules TO ast_app;
