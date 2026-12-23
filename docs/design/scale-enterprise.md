# Design: scale, workspaces, admin dashboard and private-data policy

Status: **design accepted on 22 December 2026, with every recommended answer in section 9**. The steps in section 8 say what is built. It continues [login-persistence.md](login-persistence.md). Limits: this computer only, no Docker, free tools and free tiers only.

Facts marked *measured* were tried on this computer (16 logical processors, 15.7 GB of memory) with throwaway data. Numbers marked *start value* are a first guess, to be changed after the load test.

## 1. In short

| Part | What a user gets |
|---|---|
| **Scale** | Long work (indexing, Auto-Analyze, the cleaning agent) waits in a visible queue, goes on when the page is closed, and does not slow down other people. If one process fails, the others go on |
| **Workspaces and roles** | A team shares datasets, documents and answers. Each member is an owner, an editor or a viewer |
| **Admin dashboard** | The person who runs the app sees whether it is healthy and who uses how many AI calls. Never anyone's files, questions or answers |
| **Private-data policy** | The owner of a workspace decides what may be sent to the AI provider. The app enforces it in one place and shows it before sending |

**Order:** scale, then workspaces, then the policy, then the dashboard. Workspaces change who owns a row, so the queue should already exist and be simple. The policy belongs to a workspace. The dashboard shows figures that the other three produce.

## 2. What breaks today with more than one backend

The app assumes one process. Two processes on one port do work on Windows (*measured*: `uvicorn --workers 2` shared the requests, 17 to 43 of 60, and replaced one that was killed). These parts would then be wrong:

| Part | Where | What goes wrong | Answer |
|---|---|---|---|
| Stopping running work before a delete | `storage/in_use.py` | Process A deletes while B still works on the item. The database refuses B's rows, but B can leave a file behind, and A removes files that B has open | Shared locks, 3.3 |
| AI calls of all users | `logs/llm_usage.json` | Each process counts in memory and overwrites the file. *Measured*: two processes with 50 calls each, the file said 50 instead of 100. The cap of 400 becomes 400 for each process | One counter row, 3.4 |
| Requests a minute | `security/rate_limiter.py` | Each process counts alone: the limit is multiplied | Shared counter, 3.4 |
| Redone charts | `logs/chart_redos.json` | As with the AI calls | Shared counter, 3.4 |
| Document index | `rag/rag_engine.py` (Chroma) | Chroma is [not safe for several processes on one folder](https://cookbook.chromadb.dev/core/system_constraints/). *Measured*: after another process added a passage, the first one counted it but did not find it, without any error. Its open files also blocked renaming the folder, which every document delete needs | No Chroma, 3.5 |
| Progress of an indexing job | `rag/index_jobs.py` | A question about progress reaches the process that does not know the job | Job table, 3.2 |
| Jobs marked "interrupted" at start | `storage/documents.py` | A process that starts, or is replaced, marks the running jobs of the others as interrupted | Lease per job, 3.2 |
| Finishing deletions at start | `erasure/erase.py` | Two processes finish the same deletion at once | Shared locks, 3.3 |
| Files being put in place | `storage/local_store.py` | An upload in A and a delete in B of the same bytes: the lock holds in one process only | Shared locks, 3.3 |
| Caches after a delete | `cache_layer`, `session_cache`, `result_store`, AI replies | B keeps deleted data in memory: tables and results for up to 30 minutes, AI replies for up to an hour. It is not shown, because the database is asked first, but it is there | Signal to forget, 3.3 |

Already right with several processes: sign-in and sessions, row rules, the daily limit per user, the audit chain, versions. Left per process on purpose: the circuit breaker (each process learns within three failures that a provider is down) and the caches themselves.

## 3. Scale

### 3.1 Processes

```
browser -> web app (3000) -> backend, 2 processes on one port (8000) -> PostgreSQL
                                                                          ^
                                    worker, 1 process (no port) ----------+
```

- The backend answers everything short, including ordinary questions. The worker does only queued jobs.
- One start command, `python -m start`, starts two backends and the worker, and stops all. `--backends 1` changes the number. While developing, one process with `--reload` still works; the two options cannot be used together.
- As built in S6: the start command keeps the backends itself instead of using uvicorn's `--workers`. On Windows, uvicorn ends its processes with a Ctrl+Break that reached every program in the same terminal. Now each process has a pipe to the start command and ends when it closes. A process that stops is started again; one that hangs is not noticed.
- **Memory decides the number.** *Measured*: a backend takes about 0.6 GB, and 1.6 GB once the embedding model is loaded. Two backends and one worker need about 5 GB, before the sandboxes.
- Database connections: at most 10 for each process plus one for signals. Three processes stay far below PostgreSQL's usual 100.

### 3.2 Job queue

One table, no extra program. Several workers take jobs with [`FOR UPDATE SKIP LOCKED`](https://neon.com/guides/queue-system). *Measured*: three processes took 300 jobs, each exactly once.

**What goes in the queue:** indexing a document first; then Auto-Analyze (up to 300 s) and the cleaning agent (up to 180 s). Questions, joins and uploads stay as they are.

**Life of a job:** `waiting`, `running`, then `done`, `failed`, `interrupted` or `cancelled`.

- **Taking:** the oldest waiting job of a user who has none running. So one person with ten documents does not block the others.
- **Lease:** the worker renews `lease_until` every 10 s, to 45 s ahead (*start values*). A job whose lease ran out belongs to nobody.
- **After a crash:** indexing is started again by itself, once; it makes no AI call. Jobs that call the AI are marked interrupted, with a button to run them again, so a crash never spends calls twice.
- **Late results:** each attempt has a number. A worker that lost its lease cannot save: the update asks for the same number.
- **Waking up:** `NOTIFY` when a job is added, and a look every 2 s in case the signal was missed.
- **Too many:** at most 5 waiting jobs for each user (*start value*), then a plain sentence.
- A job holds ids and settings, never file contents or a question. An error is stored as the sentence shown to the user.
- The page shows "2 jobs before yours", the stage and the time, and a Cancel button. Closing the page changes nothing.

As built in S4 (migration 0010, `storage/job_queue.py`, `jobs/`), with these differences:
- *Fair order*: "the oldest job of a user who has none running" would still let one person's ten documents go first when there is one worker. So users take turns: everybody's first job, then everybody's second; the user served longest ago comes first.
- Taking a job is one database function with a lock, because the app's role may not see other users' jobs. It also looks after jobs whose worker is gone.
- A job has no field for settings yet: indexing needs none. The error is kept with the document only.
- Whether a worker runs is known by a shared lock that it holds. The page says when there is none.
- A worker that is told to end puts its job back; that is not counted as a crash.
- A document that is indexed again can be asked about meanwhile, with its earlier index.
- `python -m start` starts one backend and one worker. Several backends came with S6.
- *Measured*: the worker takes 0.55 GB before the model is loaded, 1.6 GB with it, and at most 1.9 GB while indexing 500 passages.

As built in S5 (migration 0011, `jobs/dataset_jobs.py`), with these differences:
- *Any kind of job*: a kind is a line in `job_queue.KINDS` (its lane, and how often it is started again after a crash) and a function in the worker. A job has a dataset, a document or neither, and settings. The database accepts ids, numbers, switches and single key words there, and nothing else.
- *Lanes*: jobs of different lanes do not wait for each other, and "one running job for each user" and "5 waiting" hold for each lane. A worker is one process that does one short job (indexing) and two long ones at a time. A second worker process would have cost 1.5 GB more for the libraries and the model.
- *Results*: `job_results` holds the agent's answer, or the id of the saved report. The last good one for each dataset is kept; other finished jobs go after a day.
- *The agent saves at the end*, not after each of its two steps, so a cancelled or lost job changes nothing.
- *Told to end*: a job that has asked the AI is marked interrupted. One that has not goes back into the queue.
- *Tables in memory* are used only while they are the dataset's current version, because the worker makes versions that the backend has not seen.
- `/auto-analyze` and `/clean/agent` still do the work in the request, for scripts and tests. The page does not use them.
- *Measured* with a table of 150,000 rows: the worker takes at most 2.2 GB with two long jobs and a document, and each calculation 0.6 GB in a process of its own; 3.2 GB in all. Indexing one document took 3.5 s alone, 4.3 s beside one long job and 5.1 s beside two.

### 3.3 Locks and signals between processes

- **Work lock.** Each process keeps one extra connection. Work on a user or document takes a *shared* PostgreSQL advisory lock for it there; a delete asks for the *exclusive* one and waits up to 20 s, as today. *Measured*: a delete is refused while another process works, and gets the lock 0.01 s after that process was killed. A lock does not stop the process that holds it itself, so the count in `in_use.py` stays for work inside one process.
- **If that connection is lost**, its locks are gone. The process then starts no new work until it has them again, and running work is checked again before it writes a file.
- **Stop and forget.** A delete sends `NOTIFY` with the id. Every process ends that work at its next step and empties its caches for it. After a lost connection a process empties all its caches, because it may have missed a signal.
- **One finisher.** Whoever finishes a deletion holds an exclusive lock for that account; the others skip it.

As built in S2 (no migration, `storage/work_locks.py`): besides the work lock, a delete holds a *stop* lock that new work asks for in passing, so nothing begins while the signal is still on its way. The same connection holds the locks for one deletion of a user at a time, for putting a file in place or removing it, and for an open document index: a delete asks the other processes to close theirs. If a delete loses its connection before the rows are gone, it deletes nothing and says so. If work on a deleted account was still running after 20 s, the folder is removed again once that work has ended. Whether a document "is being indexed" is still known only to the process that indexes it, and a process that starts marks the running jobs of others as interrupted: that is S4.

### 3.4 Shared counters

- **All users' AI calls:** one row for each day, counted in the same transaction as the user's own call: first the user's row, then the row for all. Always the same order, so two calls cannot block each other for ever. The transaction ends before the model is asked. The old file is read once, on the day of the change.
- **Requests a minute:** one row for each user and kind of limit, changed by one statement. It keeps the count of this minute and of the last one, and estimates between them. That is slightly less exact than today's list of times.
- **Redone charts** are counted on the saved report (`results.redo_counts` exists already).

As built in S1 (migration 0008): a minute starts with a user's first request, and someone who used all 4 heavy requests at once waits up to 75 s instead of 60. When the database cannot be asked, requests are limited per process. A redo is counted before the chart is drawn and given back if it could not run. Only a chart whose report could not be saved is still counted in memory. Tools run by hand, such as `evaluation/`, keep counting in `logs/llm_usage.json`; the app reads that file once a day, before its first call.

### 3.5 Document index without Chroma

Each document gets its own files, written once and never changed: `index/<document id>/<index id>.npy` (the vectors) and `.json` (the passages). A search compares the question with every passage of the one document that was asked.

- *Measured* with stand-in vectors, reading the file included: 2 ms for 300 passages, 7 ms for 5,000, 44 ms for 50,000. An index for speed is not needed.
- Nothing is open between two requests, so several processes can read at the same time.
- **Deleting becomes simple**: remove the files of that document. Today every other document of the user has to be copied into a new folder.
- An index is written under a new id, and the database row is switched to it last. A stop in between leaves the old index working.
- Existing indexes are copied over once, without computing them again, and compared before the old folder goes.
- It searches exactly, where Chroma's index is approximate. Answers can differ slightly, so the document tests and `evaluation.eval_rag` run before and after. `eval_rag` calls the real model: you decide when.

As built in S3 (migration 0009, `rag/index_files.py` and `rag/old_chroma.py`): `documents.index_id` names the current files. A document that is indexed again keeps answering from its earlier index when that is interrupted or fails. Old folders are copied at start in the background, or when a document is asked about first. *Measured*: some damaged Chroma folders end the process that opens them without an error, so they are read in a process of their own. If a document is deleted while the user's old folder is still there because another index in it could not be copied, the folder is removed all the same: it holds the deleted text. On 384 questions with stand-in vectors the passages were the same as Chroma's, apart from ties. On 5,000 random vectors Chroma missed about a quarter of the nearest passages and the files none. Chroma can go from the requirements once no `chroma` folder is left under `data/users`.

### 3.6 Load test with Locust

- Locust is free. It is installed from a separate `requirements-load.txt`, so the app does not depend on it.
- **No quota is used.** `python -m loadtest.site` starts the app on 8200 with a throwaway database, a temporary data folder and a fake model in the same program. It removes every model key from its own settings, reads no `.env`, and refuses any connection that leaves this computer. If a real address is called, the run fails.
- The fake model waits 0.5 to 3 s, and can be told to be slow, to fail or to refuse.
- **People in the test:** 70% ask questions, 15% open saved things, 10% upload a small file, 5% index a document or start Auto-Analyze. Each is a different test user.
- **Runs:** 1, 5, 10, 20 and 40 people for 3 minutes each; one with a worker killed in the middle; one with one user sending far too much.
- **What must hold** (correct first, fast second): no error 500; no counter over its limit; every job ends exactly once; nobody receives another user's marker text; memory stops growing. Times are measured first, and targets are written down from that.
- Locust cannot start several processes by itself [on Windows](https://docs.locust.io/en/stable/running-distributed.html); one is enough for these sizes. The result says how this computer copes, not how a server would.

As built in S7: `python -m loadtest.run` does all runs one after the other, each with a new site, and `loadtest/checks.py` holds the rules. Also added: runs in which the stand-in is slow, fails or refuses, one in which the cap of all users is reached, and one that is three times as long, for the memory. Results and targets are in [load-test-results.md](../load-test-results.md).

## 4. Enterprise A: workspaces and roles

### 4.1 What a user sees

- Everybody has a **personal workspace**: what they have today, visible to nobody else. It cannot be shared.
- Anyone can create a **team workspace** and invite people by email address. There is no free mail service in this app, so nothing is sent: the invitation is shown when that person signs in with that verified address. It ends after 14 days.
- A switch in the header shows which workspace is open. The address of the page contains it, so two tabs can show two workspaces.

| | Viewer | Editor | Owner |
|---|---|---|---|
| Open datasets, documents, saved answers and reports | yes | yes | yes |
| Download | if the policy allows it | yes | yes |
| Upload, clean, index, ask the AI | no | yes | yes |
| Delete | no | what they added | everything |
| Members, roles, policy, delete the workspace | no | no | yes |

A workspace always has at least one owner. AI calls count for the person who asks, never for the workspace.

### 4.2 Database

```
workspaces             id, name, kind (personal, team), erasing, created_at
workspace_members      workspace_id, user_id, role (owner, editor, viewer), added_at
workspace_invitations  id, workspace_id, email, role, invited_by, expires_at
```

In `datasets`, `dataset_versions`, `documents`, `history`, `results`, `result_sources` and `jobs`:

- `user_id` is **renamed to `workspace_id`** and points at `workspaces`.
- `created_by` is added: who made it.

**The personal workspace gets the same id as its user.** So every existing row and file path is already right, and no file has to move. This matters because versions and history refuse every change to a row. Team files go to `data/workspaces/<id>/`, personal ones stay in `data/users/<id>/`.

`usage_daily` stays with the user. `audit_entries` gets a workspace id in new entries; old entries and their hashes stay as they are.

### 4.3 Row rules

Today a row is visible when its `user_id` is the user of the transaction. New:

- Each transaction names the user **and** the workspace.
- `ast_workspace_role()` looks up that user's role there. Not a member: nothing.
- **Read:** the row is in that workspace, and there is a role.
- **Add or change:** the same, and the role is editor or owner.
- **Delete:** still only through functions, which check the role, and for an editor `created_by`.
- The app has no direct right to change `workspace_members`. Functions do it, and refuse to remove the last owner.

The browser says which workspace it wants. That is only a wish: the database checks the membership in every transaction. So a removed member is out with the next request, without signing out. An id of a workspace one is not in gets the same answer as an id that never existed.

In the code, what is called "owner" today becomes the workspace (files, caches, jobs, indexes). Limits and audit entries keep the person. A mix-up here is the biggest risk of this part, so both become types of their own and a wrong use does not pass the tests.

### 4.4 Deleting

| Delete | What happens |
|---|---|
| One item | As today, for everybody in the workspace. The confirmation says so and names who added it. An editor cannot delete their own item once colleagues have saved answers, results or cleaned versions of it: that is for an owner |
| A team workspace | Owner only, by typing its name. The same steps as for an account today: mark, refuse, stop work, rows, files. Finished at the next start after a stop |
| Leaving | What the member added stays |
| "Delete my data" | The personal workspace goes completely, and so do teams where nobody else is a member. In other teams the items stay and show "a former member" |
| The last owner deletes their account | The page asks them to choose for each such team: hand it to another member, or delete it. It never blocks the deletion for good |

- Removing the name changes `created_by` on rows that refuse changes. Their trigger gets exactly one exception: `created_by` becoming empty, as audit details have today.
- Details of audit entries are erased by workspace, not only by the person who wrote them. Otherwise a colleague's entry keeps a deleted file's name.

## 5. Enterprise B: admin dashboard

### 5.1 What the administrator sees

A page **Service**, shown only to accounts marked with `python -m auth.make_admin`:

- **Now:** backend and worker processes, database, both AI providers, space used, whether the last audit check was fine.
- **Today and the last 30 days:** AI calls against the cap, how many the backup answered, questions, failures, refused requests, waiting time in the queue.
- **People:** email, last seen, AI calls today and their limit, space used, number of items.
- **Jobs:** kind, state, age. No file name.

**Never:** file names, questions, answers, contents, workspace names. The page says this, and a test searches every reply for planted marker texts.

**Actions** (question 8): change a person's daily limit, and pause or resume an account. Each is an audit entry that the person also sees in My activity. Making an administrator stays a command on the machine.

### 5.2 Database

- `service_daily`: day, what was counted, number. Totals only, no person. Kept for 400 days.
- `processes`: id, kind, started, last seen.
- `users.paused_at`.
- An administrator is still an ordinary user for the row rules. The figures come from `ast_admin_*` functions, which check `is_admin` of the user of the transaction and return only the columns above. There is no "administrator sees all rows" rule: it would open the contents too.

**Deleting:** a deleted account disappears from People at once. Totals stay, as the total number of calls does today; section 10 of the login design gets that sentence.

## 6. Enterprise C: private-data policy

**I searched the repository and found no description of it.** This is a proposal, for you to confirm or change (questions 9 to 11).

### 6.1 What exists today

- Emails, phone and card numbers and identity numbers are masked, and columns *named* like personal data are withheld, before anything goes to the AI. One setting for the whole app switches the second part off.
- A report shows what was found before the first AI step.

**What is missing:**
- Nobody can choose anything for their own data.
- A personal column with an unusual name is not recognised.
- ~~The question you type is sent as it is.~~ Fixed before step S1: the typed question is masked with the rules of the data, and the real value is put back only on this computer (`security/question_mask.py`).
- The free backup provider follows other rules. Google's [terms for unpaid use](https://ai.google.dev/gemini-api/terms-archive/terms_11_20_25) say that content may be used to improve its products and read by people, and ask not to send personal data. This was read in archived versions, so check the current one.

### 6.2 Proposal

The owner chooses one level for the workspace:

| Level | What may go to the AI provider | What the user notices |
|---|---|---|
| **Standard** | As today | Nothing new |
| **Strict** | Column names, types and counts, and the question, masked. No values from cells, no text of documents | Questions about tables still work, sometimes less well. Written insights, follow-ups and questions about documents are off, and the page says why |
| **No AI** | Nothing | Profile, rule-based cleaning, data checks, joins already made and saved answers still work |

And three switches:

- **Backup provider:** always, not for files whose report says *high*, or never. Start: not for *high*. With Strict: never.
- **High-risk files:** when the report says *high*, refuse every AI step, ask first, or allow. Start: ask first.
- **Viewers may download.** Start: no.

For one dataset, an editor can mark a column **private** (treated like a recognised one) and an owner can unmark one that was recognised wrongly. A dataset can be stricter than its workspace, never looser.

Before the first AI step a line says what will be sent: "Goes to the AI: 12 column names and types, 3 sample rows without *email* and *phone*." It is made from the text that is really sent.

### 6.3 One gate

All model calls already pass through `llm/llm_provider.py`. The gate goes there:

- Every caller must say what its text contains: question, column names, cell values, computed results, document text. **A call that says nothing is refused**, so a new feature cannot go round it by mistake.
- The gate reads the level of the workspace from the database, at the call and not when a job was queued.
- It masks the text once more, chooses which providers are allowed, and writes an audit entry with the kinds that were sent, never the text.
- If the policy cannot be read, nothing is sent.

### 6.4 Database and deleting

- `workspace_policy`: workspace, level, the three switches, who changed it and when. One row, visible to members, changed only by an owner through a function.
- `dataset_column_rules`: dataset, column name, private or not, set by whom. It goes with its dataset.
- A change is an audit entry. It counts from the next AI call. It cannot take back what was already sent, and the page says so.

### 6.5 What it does not promise

Recognising every name or every kind of personal data. It reduces what is sent; only *No AI* sends nothing.

## 7. Threats

| Threat | Protection | What is left |
|---|---|---|
| A member of one team reaches another by changing the id | Membership checked in the database in every transaction; the same answer as for an unknown id | A mistake in one of the owner functions: each has its own A-against-B test |
| A viewer changes something through a direct request | The row rules ask for the role, not only the page | None known |
| Somebody accepts an invitation meant for another | Only an address the provider has verified; 14 days; the owner sees who joined | An address that has changed hands |
| An owner locks out the others, or the last owner disappears | Never without an owner; every change is an audit entry | One owner can remove another. The administrator can only pause accounts |
| A worker does a job for the wrong user | The job row names user and workspace; the worker works under exactly these, and the role is checked again at the start | Whoever controls the worker's computer account controls everything, as today |
| A job runs on after access was withdrawn | Role and policy are read again at every step that calls the AI or saves | A call that has already left |
| One person fills the queue | One running, five waiting, daily limit | Many accounts: anyone can sign in, so the app stays off the internet |
| A finished deletion leaves a file | Exclusive lock, signals, the check at start | Until the file is free or the next start |
| Deleted data stays in another process's memory | Signal to forget; everything is forgotten after a lost connection | If both fail: at most an hour |
| The administrator reads people's data | Functions return totals only; no rule that opens rows | Whoever knows the database password can read everything |
| A new AI feature goes round the policy | A call without a declaration is refused; a test looks for direct calls | A caller that declares the wrong kind: tested with marker texts for each feature |
| Personal data in a form nobody recognises | Private columns by hand, Strict, No AI | Named in 6.5 |
| The load test spends quota | No keys, no `.env`, no connection beyond this computer | None known |

## 8. Build steps

Each step is one commit and leaves the app working. Every step also runs the full suite, the eval gate, the type check and the build, and breaks its own safeguards one at a time in a copy. Sizes are rough changed lines with tests.

| # | Step | Tests | Size |
|---|---|---|---|
| **S1** (built) | Shared counters: AI calls of all users, requests a minute, redone charts | 2 processes, 200 calls against a cap of 50: exactly 50. Midnight. Database down: no uncounted call | M, 500 |
| **S2** (built) | Work locks, stop and forget signals, one finisher | Delete in A while B works, uploads or indexes; B killed; the signal connection cut; nothing of the marker text left | M, 700 |
| **S3** (built) | Document index in files instead of Chroma, existing ones copied over | The same passages as before on the test documents; stop at each point of the copy; delete leaves no text; 2 processes read and write | L, 900 |
| **S4** (built) | Job table and worker, for indexing | Each job once with 3 workers; killed worker; late worker cannot save; fair order; A cannot see B's job; cancel | L, 900 |
| **S5** (built) | Auto-Analyze and the cleaning agent as jobs | Same results as today; closed page; a crash spends no call twice; limits count for the right person | M, 600 |
| **S6** (built) | Several backends: start command, start-up that leaves others' work alone | The restart, isolation and deletion tests again with 2 backends and a worker; clean in A, ask in B: the new version is used | M, 400 |
| **S7** (built) | Locust load test with the fake model | The rules of 3.6; a try to reach a real address fails | M, 500 |
| **A1** (built) | Tables for workspaces, renamed columns, personal workspaces | Migration on a copy of a filled test database: every row, file and hash is the same afterwards | L, 900 |
| **A2** (built) | Person and workspace apart in the code; roles in the row rules | Every route for owner, editor, viewer, former member and stranger; the row rules with the app's checks switched off | L, 1,200 |
| **A3** (built) | Pages: switch, members, invitations | Wrong, unverified and expired invitation; two tabs with two workspaces; last owner | M, 800 |
| **A4** (built) | Deleting with workspaces | Every row of 4.4; stop at each point; the audit chain; other teams unchanged | L, 900 |
| **C1** (built) | The gate, with today's rules as Standard (the typed question is masked already) | Marker texts of each kind through every AI feature; a call without a declaration; the answers of the eval gate unchanged | M, 700 |
| **C2** (built) | Levels, switches, private columns, the line that says what is sent | Every level with every feature; policy changed while a job waits; policy not readable; viewer and editor cannot change it | L, 900 |
| **B1** (built) | Figures and the read-only page | Not an administrator: refused, also in the database; no marker text in any reply; totals right with 2 backends | M, 700 |
| **B2** (built) | Limit and pause | Paused account: requests and jobs stop; entry in My activity; an administrator cannot pause themselves | S, 300 |

Two backends run since S6.

**You then test C by hand** with a made-up file: names, emails, a phone number and a column with an odd name, once at each level. The checklist is written with step C2.

**Migrations** are numbered from 0008, each in one step, and you run them yourself. Before A1, make a copy of the database and of `AST 2.0\data`: it is the only step that changes what every table means.

## 9. Questions

All 12 recommended answers were accepted on 22 December 2026. They are the decisions for the build.

| # | Question | Decision |
|---|---|---|
| 1 | Replace Chroma with one index file for each document? | **Yes.** Chroma does not support several processes on one folder, and deleting becomes simpler. The other way is a separate Chroma server: one more program to run |
| 2 | How many processes? | **2 backends and 1 worker**, about 5 GB. Changed by one setting |
| 3 | Which work goes to the queue? | **Indexing, Auto-Analyze, the cleaning agent.** Questions stay direct, because people wait for them |
| 4 | After a crash, repeat a job that calls the AI by itself? | **No.** Offer a button, so no calls are spent twice |
| 5 | Three roles, or a separate "admin" of a workspace? | **Three**: owner, editor, viewer. A fourth can be added later |
| 6 | Do all members see all saved answers of a team? | **Yes**, with the name of who asked. Private work belongs in the personal workspace |
| 7 | When somebody deletes their account, do their items in a team stay? | **Yes**, without their name. The team relies on them, and the page says so before the deletion |
| 8 | May the administrator act in the web app, or only look? | **Two actions**: daily limit, and pause an account. Today no page can change a limit, so this loosens a rule on purpose |
| 9 | Is the private-data policy what section 6.2 describes: three levels, three switches, private columns? | **Yes.** If you had something else in mind, tell me before C1; S and A do not depend on it |
| 10 | Which level does a new workspace start with? | **Standard, with the backup provider not used for files whose report says high.** Strict would switch off documents for everybody |
| 11 | Should data also be deleted by itself after a number of days? | **Not now.** It deletes without anybody asking; it can follow as its own step |
| 12 | Build in the order S, A, C, B? | **Yes.** If time is short, S1 to S6 and A are the most useful: S1 to S5 alone do not yet allow a second backend |

## Sources

- [Chroma: system constraints](https://cookbook.chromadb.dev/core/system_constraints/), [Chroma: deployment patterns](https://cookbook.chromadb.dev/running/deployment-patterns/)
- [Queue with SKIP LOCKED](https://neon.com/guides/queue-system), [PostgreSQL: SKIP LOCKED](https://www.postgresql.org/about/featurematrix/detail/skip-locked-clause/)
- [Uvicorn: settings](https://raw.githubusercontent.com/encode/uvicorn/master/docs/settings.md)
- [Locust: distributed load generation](https://docs.locust.io/en/stable/running-distributed.html)
- [Gemini API: additional terms, version of 20 November 2025](https://ai.google.dev/gemini-api/terms-archive/terms_11_20_25), [Groq: your data](https://console.groq.com/docs/your-data)
