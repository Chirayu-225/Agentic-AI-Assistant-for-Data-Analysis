# Build report: metrics, monitoring, briefs

One section for each step of section 13 in [the design](design/phase-2.md), in the order they were built. Every check used throwaway databases and folders, and stand-ins for the AI and for Google. The real database, `AST 2.0/data` and real models were never used.

"Checks" are the full backend suite, the eval gate, the type check and the build, on a copy of exactly what was committed. "Safeguards broken" means: one safeguard was taken out in a throwaway copy, and a test had to fail. Numbers of migrations begin at 0030, because the work on outside AI programs uses those from 0020 at the same time.

## P2: calculations

- **Commit:** `43df5e5`
- **Checks:** suite 171 of 173 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. The two others passed when they were run again: `test_readme_commands`, because the README gave the old number of test modules, and `test_two_workspaces`, whose port was still in use by the test before it.
- **Safeguards broken:** 16, all caught.
- **Migration:** none.
- **Changes from the design:** the tests of this branch use the ports 8200 and 3200 (8100 and 3100 again since the merge), and the check of migration numbers allows the gap from 0020 to 0029.
- **Corrected in tests:** a stopped test server now waits until its port is free. `test_long_jobs` counted an AI call a moment before it was written down, which failed on a busy computer in P1 and M2. It now waits for the call, and demands the same as before.
- **Risks:** a wrong definition gives a wrong figure that both computations agree on.

## P3: usual range and forecast

- **Commit:** `beb8e17`
- **Checks:** suite 173 of 174 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_sign_in` had found its port still in use by the test before it, and passed when it was run again.
- **Safeguards broken:** 7, all caught.
- **Migration:** none.
- **Changes from the design:** none.
- **Risks:** many real series are too short or too uneven, and then there is no forecast.

## P1: calls counted for each model

- **Commit:** `9d1ee43`
- **Checks:** suite 174 of 175 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_long_jobs` passed after the correction named under P2.
- **Safeguards broken:** 9, all caught.
- **Migration:** `0030_calls_of_each_model.sql`
- **Changes from the design:** none. 90 calls a day for each of the two main models (`LLM_MODEL_DAILY_LIMIT`), until the real limits are known.
- **Risks:** the real limits of the Groq account were not looked up.

## M1: regular tables

- **Commit:** `d3861ef`
- **Checks:** suite 175 of 177 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. The two others hold lists of all addresses, which did not know the new ones. Both passed after that was added.
- **Safeguards broken:** 12, all caught.
- **Migration:** `0031_regular_tables.sql`
- **Changes from the design:** none.
- **Isolation:** `test_bi_isolation.py` finds every address of the new pages by itself and tries another person's id in each place, so that a later address cannot be forgotten.
- **Risks:** a file that is wrong but looks normal is taken.

## M2: metrics

- **Commit:** `8ae5925`
- **Checks:** suite 177 of 178 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_long_jobs` passed after the correction named under P2.
- **Safeguards broken:** 10, all caught.
- **Migration:** `0032_metrics.sql`
- **Changes from the design:** one more table (`metric_runs`) keeps the end of each computation. There is no archive of metrics: one is changed or deleted. The whole history is computed again with a new version. Every metric uses the date column of its regular table.
- **Risks:** files over 50 MB cannot be used.

## M3: metrics from words and in questions

- **Commit:** `0d31738`
- **Checks:** suite 180 of 180; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 6, all caught.
- **Migration:** none.
- **Changes from the design:** a question uses one metric at a time, without another calculation beside it, and only when its name stands in the question. Questions about very large files do not use metrics.
- **Risks:** a real model was not tried, so how often it writes a usable definition is not known.

## K1: checks, watched figures, alerts

- **Commit:** `c85fb91`
- **Checks:** suite 181 of 181; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 8, all caught.
- **Migration:** `0033_monitoring.sql`
- **Changes from the design:** checks have their own lane in the queue. Only the last finished period raises an alert. A limit or an unusual value is not repeated while it stays outside. The value of a day is compared with the same day of the week.
- **Risks:** badly chosen limits give too many or too few alerts.

## K2: schedules and late data

- **Commit:** `720dacc`
- **Checks:** suite 181 of 182 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_load_rules` passed after the correction below.
- **Safeguards broken:** 6, all caught. One was caught only after a test was made stricter.
- **Migration:** `0034_schedules.sql`
- **Changes from the design:** a schedule whose person is no owner any more switches itself off, and says so. That of a paused person waits.
- **Corrected in a test:** the people of `test_load_rules` choose at random what they do, and one of them began a sixth job, where the test wanted five. It now compares the jobs that were done with those that somebody began.
- **Risks:** nothing happens while the worker is off; afterwards only the latest one is made up.

## M4: daily sheet

- **Commit:** `5fee6b8`
- **Checks:** suite 183 of 183; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 5. Four were caught. The fifth changed a function that nothing used, so the function was removed.
- **Migration:** `0035_daily_sheet.sql`
- **Changes from the design:** none.
- **Risks:** anybody with the link can read the sheet. Each changed file is kept as a dataset. A fetched file that is deleted comes back with the next fetch. No real Google address was used.

## W1: why did it change, and forecast

- **Commit:** `caf8508`
- **Checks:** suite 184 of 184; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 4, all caught.
- **Migration:** none.
- **Changes from the design:** none.
- **Risks:** it shows where a change is, not its cause. New spellings are found only in tables that were changed in the app.

## D1: dashboards

- **Commit:** `af89a68`
- **Checks:** suite 185 of 185; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 3, all caught.
- **Migration:** `0036_dashboards.sql`
- **Changes from the design:** whole Auto-Analyze reports cannot be pinned. An editor deletes a page only when they made it and everything on it. The order and the limit of an answer do not become part of a metric.
- **Risks:** a tile with a saved answer shows the answer as it was, with a note when the data has changed.

## W2: weekly brief

- **Commit:** `8a00590`
- **Checks:** suite 185 of 186 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_dataset_jobs` passed after the correction below.
- **Safeguards broken:** 9, all caught. One was caught only after a test was made stricter.
- **Migration:** `0037_briefs.sql`
- **Changes from the design:** *Make it without* a late table is an addition. There is one line for each metric. The groups are looked at for the three largest changes. Viewers see neither drafts nor their figures. A changed definition or target also counts as newer data.
- **Corrected in a test:** `test_dataset_jobs` compared two audit trails of data cleaning with the second in which each was put together. It now leaves that time out, and still compares all the rest.
- **Risks:** a person can approve without reading, and a downloaded PDF cannot be taken back.

## W3: sentences by the AI

- **Commit:** `d1e8bda`
- **Checks:** suite 186 of 187 in the full run; the eval gate (56 of 56 correct), the type check and the build passed. `test_roles` passed after the correction below.
- **Safeguards broken:** 7, all caught. One was caught only after a test was made stricter.
- **Migration:** `0038_written_by_ai.sql`
- **Changes from the design:** stricter than the design: beside the slots only words of a short fixed list may stand. After any failure of the AI the text of the app stays. Explanations are saved in the History under *Metrics*.
- **Corrected in a test:** `test_roles` now asks so many addresses for AI work, with no key, that the app makes its usual pause after repeated failures. The test ends that pause before its last part, which needs a call.
- **Risks:** a real model was not tried. The sentences are simple.

## R1: memory

- **Commit:** `5631255`
- **Checks:** suite 188 of 188; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 7, all caught. One was caught only after a test was made stricter.
- **Migration:** `0039_memory.sql`
- **Changes from the design:** rules count for questions about one table only, not for metric pages, alerts, briefs, joins, Auto-Analyze, documents or very large files. An entry is never changed, only switched off or deleted. The AI suggests none.
- **Risks:** a false note of a colleague can mislead answers; each answer shows what was used.

## R2: investigations

- **Commit:** `cec9a1f`
- **Checks:** suite 189 of 189; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 10, all caught. One was caught only after a test was made stricter.
- **Migration:** none.
- **Changes from the design:** the question is understood before the job begins, so that the job holds no text. It is about one saved metric, and about one day, week or month. The page says which stage the job is in, not which specialist is at work.
- **Risks:** a real model was not tried.

## After the attack

- **Checks:** suite 190 of 190; the eval gate (56 of 56 correct), the type check and the build passed.
- **Safeguards broken:** 17, all caught.
- **Migration:** `0040_after_the_attack.sql`
- **Changes from the design:** an addition: a separate agent attacked the finished steps, and this corrects what it found. A private column stays private in newer data. A column that is marked later is in no new explanation, brief or answer. Names of metrics and notes for every table are checked for personal data, and the AI that writes sentences is told no names. A waiting check goes to an owner when its person leaves. An editor does not delete a colleague's note, paragraph or daily sheet by deleting what it hangs on.
- **The attack again:** its scripts were run once more on this version. What they still report is named under the risks, or is small: with direct access to the database and a known id, a unique key tells whether an item of another workspace exists; and an editor who deletes a metric also takes its tile off a colleague's dashboard, as the design says.
- **Pages:** they were looked at in a browser with made-up data. The text of the charts on dashboards was too small, and the chosen period was not marked. Both are corrected here.
- **Risks:** a first name in small letters is not recognised. Explanations and briefs from before a column was marked keep what they say. Somebody who can run SQL as the app can set off schedules early, and as a viewer can read the link of a daily sheet; the app itself allows neither.
