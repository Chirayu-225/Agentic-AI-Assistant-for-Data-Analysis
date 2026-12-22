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

- **Commit:** "The app runs two backends on one port with the worker"
- **Checks:** 156 of 156 test modules; eval gate 56 of 56 correct, 0 verified but wrong; type check and build without errors.
- **Safeguards broken:** 8, all caught.
- **Migration:** none.
- **Changes from the design:** the start command keeps the backends itself and does not use uvicorn's `--workers`, for two reasons found while testing. On Windows its way to end a process sends Ctrl+Break to every program in the same terminal. And when two processes wait for connections on one port, the one that comes too late can stand still until the next connection arrives, with every request it is answering. Now a thread of its own waits for connections in each backend.
- **Risks:** a backend that hangs without stopping is not replaced. Caches and the state of the breaker are kept by each process, and `/admin/stats` shows those of the process that answers. Two backends and the worker need about 5 GB of memory.
- **A test that failed twice:** `test_start` failed in the first two full runs, 155 of 156 passed. Two mistakes were found in the test, none in the start command:
  - With the processor kept busy on purpose it failed three times out of three. A worker that is started again loads the library of the model first, which took about 30 seconds then, and the test gave it 40 seconds for everything. It is now three checks, and the last one waits up to 120 seconds.
  - After the start command was killed, the test asked whether a backend still answers at the very moment the worker was gone. The backends end up to 2 seconds later (59 kills measured, the longest 3.2 seconds until the port was free). It now waits until all have ended, and also checks that the port is free.
  - What failed in the first run is not known, because the test runner showed only the last line of the output. It now names the checks that failed.
