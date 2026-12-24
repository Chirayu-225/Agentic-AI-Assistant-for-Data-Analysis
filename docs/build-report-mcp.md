# Build report: outside AI programs over MCP

One section for each step X1 to X6 of [the design](design/mcp-a2a.md). Every check used throwaway databases and folders, and stand-ins for the AI. The real database, `AST 2.0/data`, real models and the settings of any AI program on this computer were not used.

"Checks" are the full backend suite, the eval gate, the type check and the build, run together before the commit. "Safeguards broken" means: one safeguard was taken out in a copy of the project, and the tests had to fail.

## X1: what may leave

- **Checks:** backend suite 174 of 174, eval gate 56 of 56 with 0 verified-wrong, type check pass, build pass. In the first full run `test_two_workspaces` met another test on port 8100: it was missing from the runner's list of tests that take turns. That was so before this step. It is on the list now, and it passed.
- **Safeguards broken:** 30, all caught. One was missed at first (a single group of exactly 4 rows); the test now tries it.
- **Migration:** `0020_outside_switch.sql`: the owner's switch, *off* for every workspace.
- **Changes from the design:**
  - A column is also private when its cells hold personal data, not only by its name or because somebody marked it. An owner can say that it is not.
  - The median is refused together with the smallest and largest value, in files with private columns.
  - A filter that leaves *out* 1 to 4 rows is refused too, and a figure needs 5 filled cells.
  - When there is only one small group, the next larger one is joined with it. Otherwise the total would show it.
  - At most 3 columns to group by, and 12 figures.
  - Allowing more ends every earlier "Allow the AI for this file", because that yes was for the app's own AI.
- **Risks:** many calculations over large groups can still be compared with each other. Names of people in ordinary text cells are not recognised.

## X2: access tokens

- **Checks:** backend suite 176 of 176, eval gate 56 of 56 with 0 verified-wrong, type check pass, build pass. The Account and Privacy pages were looked at in a browser with made-up people. After the full run only one check was added to `test_outside_tokens.py`; that module was run again and passed.
- **Safeguards broken:** 25, all caught. One was missed at first: without a lock, a sixth token could be made at the same moment. Eight threads did not show it reliably, so the test now holds one unfinished token open while a second one is asked for.
- **Migration:** `0021_outside_tokens.sql`.
- **Changes from the design:**
  - The app has no right at all on the table of tokens. It makes, lists, ends and checks them through four functions in the database.
  - Switching outside programs off ends every token of the workspace for good. Switching it on again does not bring them back.
  - A token is for the workspace that is open when it is made. There is no list to choose another one from.
  - The right `ask` does not exist yet, because step X7 is not built.
  - The page offers 7, 30 or 90 days.
  - `Sign out everywhere` says on the page that it also ends the access of these programs.
- **Risks:** somebody who ends a token and makes a new one starts again with the limits that count for each token (X3). The 300 requests a minute of the person stay.

## X3: reading

- **Checks:** 177 modules: 176 passed in the full run, and `test_dataset_jobs` failed on a check that compared two build times to the second. The check was corrected (see below) and the module then passed 6 of 6 runs. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 37 of 37 caught; two unbroken controls passed.
- **Migration:** `0022_outside_usage.sql`: calls and lines of each token on each day.
- **Changes from the design:**
  - A file that waits for "Allow the AI for this file" is listed with that state, and nothing is said about its columns. The yes is each person's own, as in the app.
  - `list_answers` has no search by words. A search would tell what is in a title that is not given.
  - The search in `list_data` looks at the names as they are given, after masking.
  - A title is given only when every dataset behind the answer was checked and has no personal data. Otherwise only kind, date, file name and link.
  - Of a saved answer only calculated summaries are given: a single number, or a table with at most 50 groups. For joins, follow-ups and Auto-Analyze reports only the title and the link, not the findings, because their words can quote a cell.
  - Of a file with a private column in any of its versions, not even the masked question is given. The design allowed the masked title.
  - The 5,000 lines a day are for the person, not for each token. Otherwise a new token would start at zero.
  - A file whose first line looks like data is refused, because its values would leave as names of columns.
  - A call that the token's own limit refuses is not counted for the person, so a program in a loop cannot lock the person out of the pages.
  - A file over 50 MB is not described. The page works on such files in another way.
- **Found while building:** the first version could write no audit entry for the personal workspace, because its id is the person's own and no entry may hold that. So nothing was given there. Entries now name teams only.
- **An older test corrected:** `test_dataset_jobs` compared two audit trails with the second in which each was built, so it failed whenever a second passed in between. It now compares everything else and checks that both have a time. It has nothing to do with this step.
- **Separate reviewer:** an agent that did not write the code tried to get more than allowed. Sign-in, roles, other workspaces, the switch, the levels and the limits held. It got data out in six ways, all through saved answers and names. Each is fixed and has a check of its own:
  1. Names of people in old questions and tables, when the report about the file had missed the column.
  2. Single rows, when a column was itself called `SUM(amount)`.
  3. Names in the masked question, after the column with the names was removed from the file.
  4. Phone numbers, email addresses and tax numbers in unusual forms: other countries, other scripts, dots and underscores.
  5. One cell as a "calculated" number.
  6. The first line of a file without names of columns.

  Four smaller points are fixed too: a column marked private during a call, the answer to somebody who is removed during a call, the new token that started at zero, and the number of columns of a file that waits.
- **Risks:** a name of a person in a file without any private column is not recognised, for example when somebody typed it into a question. File names are given to the outside program, and a name of a person in one is not recognised either. A first line of data that holds only words looks like names of columns.

## X4: the bridge

- **Checks:** 178 modules: 177 passed in the full run. `test_readme_commands` did not know the new commands in the README; it now checks them too and passes. Eval gate 56/56 with 0 verified-wrong, type check and build pass. The connection page was looked at in the browser.
- **Safeguards broken:** 20 of 20 caught; two unbroken controls passed.
- **Migration:** none.
- **Package:** `mcp` 2.3.0 of 2 October 2026, with 28 others, all with exact versions and hashes. Versions 2.4.0 and 2.4.1 were five days and one day old, so they were not taken. No known security problem was listed for any of the 29.
- **Changes from the design:**
  - The names of the package changed with version 2. The bridge uses its low-level server, where every description and field is written out, so nothing is made from the code.
  - The settings text and the command are made in the browser. The web app's server only says where the folder is.
  - Results are text only. The package could send them a second time in another form, which would double what the AI reads.
- **Found while building:** a stray print could reach standard output when the bridge ended, because Python kept it in a buffer. The test shows it, and it is fixed.
- **Risks:** not tried with Claude Desktop or Claude Code, because their settings are yours. The steps are in the manual checklist. `claude mcp add` puts the token into the history of PowerShell, and the page says so.

## X5: calculating

- **Checks:** 179 modules: 178 passed in the full run. `test_history` failed on a comparison of two times while the computer was busy, and passed 3 of 3 times alone. Its check no longer uses a clock: saving is now held up on purpose, and the answer has to arrive before it ends. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 23 of 23 caught, and one more for the changed check in `test_history`; the unbroken controls passed.
- **Migration:** `0023_outside_calculations.sql`: a new kind of saved result, with the access token it came through.
- **Same figures as the page:** the four evaluation files give 36 plans. 33 gave exactly the page's figures. The other 3 list rows, so they are refused.
- **Changes from the design:**
  - A calculation has its own tab in History, *AI programs*. The page says which program asked.
  - A title says what was calculated, but no value of a condition, because it could name a person.
  - Grouped by a text that is different in almost every row, a summary would list the rows. That is refused when more than 50 groups, and more than half of them, are a single row.
  - The smallest, largest and middle value are values of one cell, so personal data in them is masked.
  - The switch of the owner is asked again just before saving.
  - The bridge does not mark this tool as reading only, because it adds an entry to History. An AI program may therefore ask for permission more often.
- **Risks:** a calculation that takes longer than 30 seconds is not stopped, only its answer. It keeps the person's turn until it ends.

## X6: searching documents

- **Checks:** backend suite 179 of 180 in the full run. `tests.jobs.test_long_jobs`, which this step does not touch, failed. The first explanation, a wait of 0.8 seconds that was too short, was not the whole cause: see the second review below. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 12 of 12 caught, and the unbroken control passes.
- **Migration:** none.
- **Changes from the design:** none.
- **Risks:** names of people in a passage are not masked, as on the page. The text of a document can hold orders for the AI; it is marked, not removed.

## Second review, after X6

A separate agent that did not write the code tried again to get more than allowed. Sign-in, roles, other workspaces, the switch, the levels, changes during a call and deletion held: 576 combinations of right, role, switch, level and file gave what the design says, each with an audit entry. The rules for calculations did not hold. All eleven findings are fixed.

- **Checks:** backend suite 180 of 181 in the last full run. The one that failed only said that the README named the old number of test modules in one place; corrected, it passes. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 22 of 22 caught, 3 of them for the deletion described at the end, and all 5 unbroken controls pass.
- **Migration:** none.

| Found | Fixed by |
|---|---|
| **High.** One person's salary, by saying the same condition twice | The new rule below |
| **High.** One person's salary, as the difference between ordinary calculations (by team, and by team and sex; below, above and all) | The new rule below |
| **Medium.** A figure that was left empty, as the total less the others | The new rule below |
| **Medium.** All rows of a file without private columns, 50 at a time | Lists are also looked for without the conditions. Order numbers count like texts |
| **Medium.** One very long line held the app up for 8 seconds | Every pattern has an end, and long texts are cut sooner |
| **Low.** Numbers over a line break, account numbers and "name [at] example" were not masked | More forms are known |
| **Low.** Some web addresses stayed, with a full stop of another script or without a scheme | More forms are known |
| **Low.** The sum of one row showed a phone number | It is masked like the value of a cell |
| **Low.** A refusal showed a hidden number in the name of a column | Names are cleaned there too |
| **Low.** An owner's *never send such files* was missed when it came during a calculation | Asked again at the end, for searches too |
| **Low.** A call that failed inside left no audit entry | It is noted as refused |

**The new rule for files about people.** Which columns may be used for groups and conditions is worked out from the file, never from the question. Columns are taken one after the other, those with the fewest values first, as long as every combination of their values has no row or at least five filled rows. Small values of a text column are first put together under one name. Every calculation is then about whole combinations, so no sum or difference of calculations is about fewer than five rows. Because the choice does not depend on the question, a refusal tells nothing about a row.

- **What it costs:** in a file about people, ages, dates and amounts cannot be used for groups or conditions, and sometimes only one of two columns can. The refusal names the columns that work.
- **Left, on purpose:**
  - The rule holds for one version of a file. Comparing two versions, with a few rows added between them, can still show those rows.
  - Five rows can belong to one person who appears five times.
  - In a file without private columns, a condition can choose a single row, and its numbers can be calculated. The descriptions of the tools now say "rows are never listed" instead of "never given".
  - A whole document can be read with many questions. The Privacy page now says so.
  - Very long lines still take about half a second in the app's own older masking.
  - The total of one row in an answer that a person saved on the page is not recognised as one.

**Found on the way: AI calls during a deletion.** `tests.jobs.test_long_jobs` counted one AI call too many when an account was deleted, in a few runs on a busy computer.

- The extra call was the job's first one. A job says that it is about to ask, and the test counted before it had asked. The test now waits for the call itself, and passes in 18 of 18 runs, six at a time.
- Looking for it showed a small gap in the app that no test had hit. An account or a team is first marked to be deleted, and the processes are told a moment later. In between, a job could still have made an AI call. Now the counter that every AI call passes looks for the mark in the same statement, so no call is made after it.

**A slow test.** `tests.api.test_ai_gate` ran into its limit of 300 seconds once in a full run. Its 30 sandbox processes each loaded the web test tools for nothing, which they no longer do, and the checks for code that fails first are now in `test_ai_gate_retries.py`. The same checks run, and the longer half takes 75 seconds. The limit was not raised.

## Merge with the metrics pages

The branch with metrics, monitoring and briefs (`docs/build-report-phase-2.md`) was merged. This is about the places where the two meet.

**Checks on the final code:** the whole backend suite in one run, 203 of 203 modules, none skipped; the eval gate 56 of 56 with 0 verified and wrong; the type check and the build pass.

**Broken safeguards:** 35 of 35 breaks are caught. In the first run 3 were missed because of weak tests, which were corrected; those 3 were then run again.

**After the last fixes** the agent did not attack again.

- **Migration:** `0041_people_in_regular_tables`. 0020 to 0023 are unchanged. A new database, and one at 0023 with saved results of every kind an outside program can make or read, end with the same tables, rules, functions and rights, and no row changes (`test_merge_migrations.py`).
- **Kinds of saved results:** all five are allowed after every migration.

A separate agent that had not written the code attacked the first version. That version compared the files of a regular table and refused differences of 1 to 4 rows. It did not hold.

| Found | Fixed by |
|---|---|
| **High.** One person's amount from three files of a regular table, each pair far apart | One file gives figures, see below |
| **High.** The same with a group that is small in one file only, a new name of the amount, new names of the groups, a deleted file or table, two tables that share a file | The same |
| **High.** Marking a column as private let another column split the same rows | The columns that may split a figure are remembered and only get fewer |
| **Medium.** Names of metrics and targets in the titles of saved answers | No typed question and no answer to one in a workspace with metrics, regular tables, dashboards or remembered words |
| **Medium.** A dataset made from a join forgot that it is about people | It is marked when it is made, also when a column of its source is marked later. Older ones are marked by the migration, in doubt too |
| **Medium.** Cleaning the first file, or figures given before a file belonged to the table | What was given is remembered with the version, for every file |
| **Medium.** Slow with many files | Nothing is compared any more |
| **Low.** The number of rows of a refused file was shown | Not given for files about people in a regular table, nor blanks and different values |
| **Low.** More ways to write an email, a phone number or a web address | Masked |

The same agent then attacked the new rule. The ways above were closed, and it found others:

| Found | Fixed by |
|---|---|
| **High.** Two columns whose names differ only in a space or a capital letter counted as one, so the second could be used after all | The exact names are compared |
| **High.** A file that was cleaned during a call gave its new figures under the old version | The table must be of the recorded version, and the version is compared again at the end |
| **Medium.** A dataset from a join stayed open when its source became about people later, in four ways | One function in the database passes the state on: to every file of the family, to what was made from them, and from there on |
| **Medium.** The same join saved a second time, or a file of that name that was there before | The state is set on the dataset that is there |
| **Medium.** Names in a later version of one file did not count for the others | Every version is looked at before figures are given |
| **Medium.** A refused file uploaded again was a new file | The content is recognised by its SHA-256 |
| **Low.** Refusals before the first figure told whether a group had 5 rows | The first question counts, not the first answer |
| **Low.** Regular tables from before the migration were not covered | The migration puts their files together |

**The rule now.** Files that belong together are one family: the files of a regular table, of tables that share a file, and a second upload of one of them. The first file about people of a family that is asked for a figure, in the version it has then, is the only one that ever gives any. The database remembers it, also after a deletion, as ids and SHA-256 only.

- **What it costs:** an outside program cannot calculate newer data about people once an earlier file was asked. The app itself can. Files that are not about people are not limited.
- **An owner's "not private"** counts for that one file, which then leaves the rule.
- **Left, on purpose:** two files that were uploaded separately and both gave figures before they came into one table; two versions of a file outside of a regular table; the limits of the second review.

A third round repeated everything. All of the second round was closed. It found gaps in how the state is passed on, and these are fixed too:

| Found | Fixed by |
|---|---|
| **Medium.** The way from a file to a join was lost when a file in between was deleted | A join remembers the family of its sources and the sources of its sources |
| **Medium.** A version that could not be read counted as looked at when that file was asked first | It is looked at again the next time |
| **Medium.** The first question about a table with 40 files reached the time limit | The files are looked at when they arrive |
| **Low.** A mark did not count for the same content under another name outside of a regular table | The same content is one family everywhere |
| **Low, from reading.** Two uploads of the same content at the same moment; the number of rows of a file whose sibling has a new version | One lock for both; no number until somebody looked |

- **Also left:** when a regular table and all its files are deleted, nothing about them is remembered. A file that was refused gives figures if it is uploaded again after that.
- **Also left:** while the stored file of one member cannot be read, the others count as about people. The message does not say why.
