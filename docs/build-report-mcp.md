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

- **Checks:** backend suite 179 of 180 in the full run. `tests.jobs.test_long_jobs`, which this step does not touch, let an AI call go after a fixed 0.8 seconds and expected the deletion of the account to have begun by then; on the busy computer it had not. The call is now let go at the moment the deletion begins, which is stricter, and the module passes in four runs at once. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 12 of 12 caught, and the unbroken control passes.
- **Migration:** none.
- **Changes from the design:** none.
- **Risks:** names of people in a passage are not masked, as on the page. The text of a document can hold orders for the AI; it is marked, not removed.
