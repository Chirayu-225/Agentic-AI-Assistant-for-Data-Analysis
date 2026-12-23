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
