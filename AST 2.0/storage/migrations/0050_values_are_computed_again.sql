-- A metric read "up to 31 March" as the first moment of that day when its date column holds times, and subtotals such as "East Total" and 1.200 in a
-- file with semicolons were counted wrongly. The rules are right now (docs/report-notes.md), but values that were kept before are not, and a kept value
-- is never computed again. So they go. The next check, or the page of the metric, computes them from the same files.
DELETE FROM metric_runs;
