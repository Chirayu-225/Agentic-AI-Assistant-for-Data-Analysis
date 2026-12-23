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

- **Commit:** the one with this section
- **Checks:** 157 of 158 test modules in the full run. The other one, the load test's rules, was too slow on a busy computer to send enough questions; it now goes on until it is held back, and passed. Eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 11, all caught.
- **Migration:** `0012_workspaces.sql`. **Copy the database and `AST 2.0\data` first; it cannot be undone.**
- **Changes from the design:** none.
- **Also in this commit:** a test that is started by hand no longer sees a key of an AI provider that is set in the shell. One test (`test_cleaning_agent_failure`) could reach the real backup provider that way, with made-up data; `run_tests.py` had always removed the key.
- **Risks:** a mistake here would show data to the wrong person; the next step puts the roles on top.
