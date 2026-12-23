# Build report: scale, workspaces, policy, dashboard

One section for each step of section 8 in [the design](design/scale-enterprise.md). Every check used throwaway databases and folders, and stand-ins for the AI. The real database, `AST 2.0/data` and real models were never used. S1 to S4 were reported when they were built.

"Checks" are the full backend suite, the eval gate, the type check and the build, run together before the commit. "Safeguards broken" means: one safeguard was taken out in a copy of the project, and the tests had to fail.

## S5: Auto-Analyze and the Data Quality Agent as jobs

- **Commit:** `081be04`
- **Checks:** 155 of 155 test modules; eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 26, all caught. One was missed at first; the test was made stricter.
- **Migration:** `0011_general_jobs.sql`
- **Changes from the design:** two lanes, so that a long job does not hold up documents; the agent saves only at the end; a table for the results of jobs.
- **Risks:** an AI call that is on its way is not cut off. A real model was not tried.

## S6: several backends

- **Commit:** `f9b5ff9`
- **Checks:** 156 of 156 test modules; eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 8, all caught.
- **Migration:** none.
- **Changes from the design:** the start command keeps the backends itself and does not use uvicorn's `--workers`, for two reasons found while testing. On Windows its way to end a process sends Ctrl+Break to every program in the same terminal. And when two processes wait for connections on one port, the one that comes too late can stand still until the next connection arrives, with every request it is answering. Now a thread of its own waits for connections in each backend.
- **Risks:** a backend that hangs without stopping is not replaced. Caches and the state of the breaker are kept by each process, and `/admin/stats` shows those of the process that answers. Two backends and the worker need about 5 GB of memory.
- **A test that failed twice:** `test_start` failed in the first two full runs, 155 of 156 passed. Two mistakes were found in the test, none in the start command:
  - With the processor kept busy on purpose it failed three times out of three. A worker that is started again loads the library of the model first, which took about 30 seconds then, and the test gave it 40 seconds for everything. It is now three checks, and the last one waits up to 120 seconds.
  - After the start command was killed, the test asked whether a backend still answers at the very moment the worker was gone. The backends end up to 2 seconds later (59 kills measured, the longest 3.2 seconds until the port was free). It now waits until all have ended, and also checks that the port is free.
  - What failed in the first run is not known, because the test runner showed only the last line of the output. It now names the checks that failed.

## S7: load test

- **Commit:** `5ed75b6`
- **Checks:** 157 of 157 test modules; eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 15, all caught.
- **Migration:** none.
- **Results:** 1 to 40 people at once, in [load-test-results.md](load-test-results.md).
- **Two mistakes found in the app, both corrected:** the first AI calls of a day could be refused although nothing was used up, and a connection was closed after five quiet seconds, sometimes together with the request that was just sent.
- **Mistakes found in the load test itself:** its rule for failed AI calls was wrong; it called a job that had stopped at the daily limit a fault; and on Windows two threads could write over each other in its list of calls. The runs concerned were done again. The first long run was lost, because other tests were using up the memory of the computer at the same time.
- **Changes from the design:** more runs than planned, with a slow, failing and refusing AI and with the daily limit reached. The targets were set after measuring.
- **Risks:** the numbers are for one computer that also plays the people. Real answers were not measured.

## A1: tables for workspaces

- **Commit:** `d9ab7ed`
- **Checks:** 157 of 158 test modules in the full run. The other one, the load test's rules, was too slow on a busy computer to send enough questions; it now goes on until it is held back, and passed. Eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 11, all caught.
- **Migration:** `0012_workspaces.sql`. **Copy the database and `AST 2.0\data` first; it cannot be undone.**
- **Changes from the design:** none.
- **Also in this commit:** a test that is started by hand no longer sees a key of an AI provider that is set in the shell. One test (`test_cleaning_agent_failure`) could reach the real backup provider that way, with made-up data; `run_tests.py` had always removed the key.
- **Risks:** a mistake here would show data to the wrong person; the next step puts the roles on top.

## A2: roles

- **Commit:** `6003223`
- **Checks:** 158 of 160 test modules in the last full run. The two others were mistakes of the tests that show on a busy computer: `test_long_jobs.py` counted the AI calls a moment too early, and `test_index_files.py` took it for a mistake of ours when Chroma missed a near passage. Both were corrected and pass. Eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 18. The first round missed three, because no test asked for them: whether removing a member cancels their waiting job, whether a job of somebody who may only look is taken, and whether an audit entry may name a personal workspace. With three more checks all 18 are caught.
- **Migration:** `0013_roles.sql`
- **Attack by a separate reviewer** who had not written the code: 58 routes (all 50 that touch data were attacked), 44 database functions and 19 tables. No way was found to read or change data of another workspace. Found and corrected, each with a test in `test_role_changes.py`:
  1. A file that could not be recorded was removed even when a colleague had the same file.
  2. The limit of uploads a minute did not count in a team.
  3. *My activity* showed whether a document id exists in somebody else's workspace.
  4. A file stayed on the disk when somebody was removed from the team during an upload.
- **Left as they are:** a former member still sees, in their own *My activity*, the names of files they worked with; a request that was running when somebody was removed still shows its answer, but nothing is saved.
- **Changes from the design:** none.
- **Risks:** whoever knows the password of the database owner can read everything.

## A3: pages for teams

- **Commit:** `1279863`
- **Checks:** backend suite 163 of 163, eval gate 56/56 with 0 verified-wrong, type check and build pass. Afterwards one sentence on the sign-in page was corrected (it said that nobody else sees your files, which is not so in a team), and the four test modules about it passed again.
- **Safeguards broken:** 14 of 14 caught. One was tried against the wrong test module at first.
- **Migration:** `0014_invitations.sql`
- **Changes from the design:** the design did not say what happens to an invitation when the owner who made it leaves or loses the role. A review showed that a removed owner could come back with one sent to a second address of their own. Now such invitations end at once, and an answer is only taken while the one who invited is still an owner. An address with coded letters, such as `/%61pi/`, is refused, because the checks look at the address as it is written.
- **Older bug found by the load test:** while the same file was uploaded a second time, Windows did not let a question read it for an instant, and the app said that the file was gone. Without the correction 1,312 of 4,230 reads failed in a test made for it, with it none.
- **Risks:** no email is sent, so the owner must tell people that they are invited.

## A4: deleting with workspaces

- **Commit:** `9c9f1c5`
- **Checks:** backend suite: 163 of 164 in the full run. `test_multi_table_service` reached a 10-second limit while the computer was busy with other tests, and passed when run again by itself. Eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 17 of 17 caught.
- **Migration:** `0015_deleting_teams.sql`
- **Changes from the design:** the design says that an editor deletes "what they added". It did not say what happens when colleagues have worked with it. Until now their answers and join results would have gone too. The safe choice was taken: an editor is refused then, by the page and by the database, and an owner can still delete it.
- **Second review, by somebody who did not write the code** (about 4,000 checks over every route and 57 database functions). No stranger, former member or owner of another team could read, change or delete anything of a team. Found and corrected, each with a test:
  - A removed or demoted owner could come back with an invitation they had made themselves (corrected in A3).
  - Deleting an account also deleted an invitation meant for somebody else with the same verified address.
  - An editor could erase the detail of a colleague's audit entry by using the same file name. For this they renamed the colleague's document by sending the same file again, which is no longer possible either.
  - Uploads during the deletion of a team, and odd characters in an invitation or a choice, gave a general error instead of a proper sentence.
- **Left as it is:** a former member still sees the names of files in their own entries in My activity
- **Risks:** there is no undo.

## C1: the gate to the AI

- **Commit:** `26d8a98`
- **Checks:** backend suite 167 of 167, eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 11 of 11 caught.
- **Migration:** `0016_privacy_policy.sql`
- **Changes from the design:** error messages from calculations are cleaned of values before they go to the AI or into the audit log. The app's policy at this step is fixed (the start values of 6.2).
- **Risks:** a caller that declares the wrong kind; tested with marker texts for each feature that exists today.

## C2: privacy levels and switches

- **Commit:** `01b4d35`
- **Checks:** backend suite 169 of 169, eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 13 of 13 caught. Three were missed in the first round: one was tried with the wrong test, and for two the test was too weak. Two checks were added, and the three were caught when run again.
- **Migration:** `0017_privacy_levels.sql`
- **Changes from the design:** a document without a personal-data report counts as *high*. When the settings cannot be read because the database is down, the usual sentence about the database is shown.
- **Risks:** not every kind of personal data is recognised. Answers at Strict were not tried with a real model. A private column stays private in a dataset made from a join only under the same name. If the join gives it another name, it must be marked again.

## B1: the Service page

- **Commit:** `8957e31`
- **Checks:** backend suite 171 of 171, eval gate 56/56 with 0 verified-wrong, type check and build pass.
- **Safeguards broken:** 11 of 11 caught.
- **Migration:** `0018_service.sql`
- **Changes from the design:** the state of the AI providers is kept with each process in `processes`, because each has its own. Space of a person is the folder of their personal workspace; what they added to teams is counted as items.
- **Risks:** a killed process loses the totals of its last ten seconds.

## B2: limit and pause

- **Commit:** the one with this section
- **Checks:** backend suite 172 of 172, eval gate 56/56 with 0 verified-wrong, type check and build pass. The new pages were looked at once in a browser with made-up people.
- **Safeguards broken:** 12 of 12 caught.
- **Migration:** `0019_limit_and_pause.sql`
- **Changes from the design:** a pause cancels waiting and running jobs instead of keeping them waiting. Also signing in is refused, with the reason. An administrator can pause another administrator, but at least one always stays.
- **Risks:** an AI call on its way is not cut off.
