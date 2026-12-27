# Report notes: what this branch added

Short sections for the project report, one for each feature. "Tested" means an automated test in `AST 2.0/tests`. Those tests use stand-ins for Google, GitHub and the AI models and a temporary database, so none of them shows how the real providers behave. [manual-checklist.md](manual-checklist.md) covers that by hand.

## Safe testing

**What it does.** Running the tests cannot change the real logs, files or saved data.
**How it works.** Loading the test package points every folder at a temporary one and makes a test fail if it opens a real file. Database tests start their own temporary PostgreSQL server.
**How it was tested.** `test_real_data_guard.py` starts small programs that try forbidden things and expects each to fail.

## The accounts database

**What it does.** Keeps users, their data records and the audit log in PostgreSQL, and keeps users apart even if the app's code has a mistake.
**How it works.** Numbered migration files create the tables. The app signs in with a role that is not a superuser and cannot delete user data directly. Row rules make the database show only the current user's rows.
**How it was tested.** `test_database_setup.py` and `test_database_rules.py` check the migrations, the refused roles, and that no user or the wrong user sees no rows.

## Sign-in with Google and GitHub

**What it does.** A user signs in with Google or GitHub. The same verified email on both is one account.
**How it works.** The web app uses Auth.js. The cookie is encrypted and holds two random ids. For each call to the backend the web app signs a short token naming the user. A session ends after 7 idle days, after 30 days in any case, or at sign-out.
**How it was tested.** `test_accounts.py` (linking rules), `test_sessions.py` (refused and expired tokens), and `test_sign_in.py`, which runs the built web app against stand-in providers. Real Google and GitHub sign-in is in the manual checklist.

## Signed-out landing page

**What it does.** Shows what the product does and the two sign-in buttons.
**How it works.** A normal page of the web app, with light and dark themes.
**How it was tested.** `test_sign_in_page.py` renders it and checks the buttons, the messages and that it makes only claims the product supports.

## Each user's data is private

**What it does.** One user cannot reach another user's files, answers or document indexes.
**How it works.** Every backend route needs a signed-in user. Files and indexes are in a folder per user. Another user's id gets the same answer as an id that does not exist.
**How it was tested.** `test_route_coverage.py` fails if a route does not ask who is calling. `test_user_isolation.py` sends one user's ids as another user.

## Charts that fit their card

**What it does.** Months are in calendar order, long titles wrap, legends sit below, and bar labels are short.
**How it works.** A fixed step in code adjusts each chart after it is drawn.
**How it was tested.** `test_chart_layout.py` checks the chart data that comes out. It does not look at pixels.

## Reading dates

**What it does.** Dates such as "May-25" or "07/2025" no longer stop the cleaning step.
**How it works.** Each value is read on its own. A value that could mean two things is reported and left blank, not guessed.
**How it was tested.** `test_date_text.py`.

## My datasets

**What it does.** Files and every cleaned version stay after a restart and open again without an upload. Tables taken from a document are grouped under it.
**How it works.** Records are in the database and contents on disk. A change makes a new version. A file changed on disk is noticed by its fingerprint (SHA-256).
**How it was tested.** `test_datasets.py` compares the pages before and after a restart; `test_document_tables.py` and `test_dataset_views.py` check the grouping.

## History

**What it does.** Answers, Auto-Analyze reports and join results can be opened again as they were shown, without a new AI call.
**How it works.** What was shown is saved with the dataset version it came from. A reopened answer never gets a stronger label. Known kinds of keys and passwords are removed before saving.
**How it was tested.** `test_history.py`, with a model that fails the test if it is asked on reopening.

## Documents are kept

**What it does.** An indexed document can be used again without indexing. An indexing job stopped by a restart says it was interrupted.
**How it works.** Each user has an index folder, with two files for each document, and a database record per document. The same file from the same user reuses its index.
**How it was tested.** `test_documents.py` stops a backend while it indexes and starts a new one. The embedding and chat models are stand-ins.

## Audit log and My activity

**What it does.** Records what was done, shows each user their own entries, and notices if an old entry was changed.
**How it works.** Each entry carries a fingerprint of the one before it, forming a chain. File names are kept apart so they can be erased without breaking the chain. The chain cannot show on its own that the newest entries were cut off.
**How it was tested.** `test_audit_store.py` (chain, rights, failed writes) and `test_my_activity.py` (only your own entries).

## Daily limit of AI calls

**What it does.** Each user has a number of AI calls a day (100 unless set otherwise) and sees a counter.
**How it works.** A counter in the database, reset at 00:00 UTC. A separate cap covers all users together.
**How it was tested.** `test_daily_limits.py`: counting, both messages, midnight and the owner command.

## Deleting

**What it does.** A user can delete one item or the whole account, after seeing what goes with it.
**How it works.** Records and files are removed. A document's text leaves the index because the files of its index are removed. A deletion stopped halfway is finished at the next start. It cannot reach text already sent to the AI provider, backups, downloads or freed disk space.
**How it was tested.** `test_deleting.py` and `test_delete_everything.py` plant marker text and search every file and table afterwards. `test_delete_resume.py` stops the backend at 11 points. 20 safeguards were also broken one at a time in copies, and each break was caught.

## Personal data in a typed question

**What it does.** An email address, phone number, card or identity number, or a name from the data that a person types in a question is not sent to the AI. The answer is still about the right person.
**How it works.** Before the question leaves this computer, each such value is replaced by a name such as `MASKED_EMAIL_1`. The rules are the ones already used for the data. The AI writes its plan or code with that name, and the app puts the real value back just before the calculation runs here. The same is done for earlier questions and answers in a follow-up, for error messages in a second attempt, and for document questions. A question that names a person no longer uses the rule-based shortcuts, because they answer for the whole table.
**How it was tested.** `test_question_mask.py` checks the rules and that the value comes back correctly in code and SQL. `test_typed_question_privacy.py` puts marker values in questions and data, uses every AI feature with a stand-in for each of the two providers, and checks that no text for the AI, kept reply or audit entry holds a marker and that the answers are right. No real model was used, so how well a real model handles the names is not shown. 14 safeguards were broken one at a time in copies, and each break was caught.
**Limits.** A name that is not in the table, or one typed in small letters without a word such as "for" before it, can stay in the question. In a question about a document only values with a known shape are masked, not names.

## Counters shared by several processes

**What it does.** The daily limit of AI calls for all users, the limit on requests a minute and the two redos of a chart hold for all backend processes together. This is the first step towards running more than one.
**How it works.** The counts are in the database instead of in one process or a file. Checking a limit and adding one happen in one step with the row locked, so two processes cannot both take the last place. An AI call is counted for the user and for everybody in one transaction, before the model is asked. If the database is down, no AI call is made.
**How it was tested.** `test_shared_counters.py` starts two real processes at the same moment: of 200 calls against a cap of 50, exactly 50 were made. It also checks midnight, the end of a minute, a deleted account and a database that is down. No real model was used.

## Deleting while another process works

**What it does.** When something is deleted in one backend process while another one is still working on it, the other one stops, forgets what it had in memory, and leaves nothing behind. This is the second step towards running more than one.
**How it works.** Each process has one extra database connection. While it works for a user or on a document it holds a shared lock there, and a deletion needs the lock for itself, so it waits up to 20 seconds. A process that is killed loses its locks at once, so nobody waits for it. A deletion also sends the other processes a signal with the id: end this work and forget it. If a process loses the connection, it starts nothing new until it is connected again, checks whether its running work may go on, and empties its memory, because it may have missed a signal. A half-finished deletion is finished by one process, and the others skip it.
**How it was tested.** `test_two_processes.py` runs two real processes on one throwaway database. One deletes while the other answers a question, indexes a document, analyses a dataset or uploads the same file. It also kills a process, cuts the connection of each, and lets two processes finish the same deletion. A marker text is searched for in every file and table afterwards. No real model was used.

## Document index in files

**What it does.** The search index of each document is in two files of its own instead of in a Chroma database. Several processes can read it, and deleting a document only removes its files. Old indexes are brought over at the first start.
**How it works.** One file has the vectors (numbers that stand for the meaning of a passage), the other has the passages. A question is compared with every passage of the one document. A new index gets new files, and the database record is switched to them last, so a stop in between leaves the old index working. An old index is copied without computing it again, read a second time and compared, and only then is the old folder removed. The old folder is read in a separate process, because a damaged one can end the process that reads it.
**How it was tested.** `test_index_files.py` asks 384 questions on 5 texts of this project with stand-in vectors: Chroma and the files gave the same passages, except that they sometimes chose differently between passages that are exactly as close. `test_old_index.py` makes old folders, and damages some of them; `test_old_index_stopped.py` stops the copy at seven points and starts again. Deleting during the change is tested too. The real embedding model and real old folders were not used.

## A queue and a worker for indexing

**What it does.** Documents are indexed by a second program, the worker. The page shows how many documents come first, then the stage and the time, and has a Cancel button. It can be closed meanwhile. If no worker runs, the page says so and stops asking after 30 seconds; the document stays in the queue.
**How it works.** A table in the database holds one row for each job, with ids and its state only. The worker takes the next job of a user who has none running, and users take turns, so one person with many documents does not hold up the others. Each user can have five waiting. The worker says every 10 seconds that it is still at it. If it says nothing for 45 seconds, the job is started again, once; the second time it is marked as interrupted. Each attempt has a number, and a result counts only with the current number, so a worker that comes back late cannot save anything. Deleting a document or an account removes its waiting jobs and stops a running one. Indexing uses no AI calls; an AI call made by a job would count for the job's user.
**How it was tested.** `test_job_queue.py` checks the order, the limits, late attempts and the update of an existing database. `test_worker.py` runs up to three real workers: each of 12 documents is indexed once, workers are killed, told to end or too late, and jobs are cancelled or deleted while they run. `test_start.py` starts both programs with the one command and ends or kills them. The embedding model is a stand-in in these tests. While the memory was measured with the real model, a mistake was found that the stand-in had hidden: on Windows the worker froze when it loaded the model. It was corrected, and `test_start.py` now loads the real library.

## Auto-Analyze and the Data Quality Agent in the worker

**What it does.** These two take up to five minutes. They now run in the worker instead of in the page's request. The page shows how many jobs come first, then how many AI calls were made, and has a Cancel button. The page can be closed: when the file is opened again, the report is there. If the worker crashes, the page says that the work was interrupted and offers to run it again.
**How it works.** The queue takes any kind of job now. A new kind needs one line in a list and one function, but no change to the database. A job is about a document, a dataset or nothing in particular. Its settings can hold ids, numbers and single key words only; the database refuses any other text. Jobs are in two lanes that do not wait for each other: the worker does one document and up to two long jobs at a time. Before each AI call the worker asks the database whether the job is still wanted, so a job that was cancelled or deleted makes no further call. The agent's changes are saved together at the end, so a cancelled job leaves the data as it was. A job that has asked the AI is never started again by itself.
**How it was tested.** `test_dataset_jobs.py` compares both with the same work in a request: same findings, charts, numbers and cleaned table, and as many AI calls, counted for the right user. `test_long_jobs.py` uses real workers: one is killed, one is told to end, jobs are cancelled, and a dataset and an account are deleted while a job runs and another waits. A marker text is searched for afterwards. A document was indexed while a long job was running. Names, addresses and numbers in the data did not reach the AI. The AI is a stand-in in all of these, so a run with a real model still has to be done by hand. 26 safeguards were broken one at a time in copies of the project, and each break was caught.
**Limits.** An AI call that is already on its way is not cut off.

## Two backends

**What it does.** The app answers with two backend processes at the same time. If one stops, the other goes on answering and a new one takes its place.
**How it works.** One start command opens the port and starts two backends and the worker. All backends take their requests from the same port. What must be the same for all of them is in the database or in files: accounts, counters, jobs, versions, saved answers. Tables that a process keeps in memory are used only while they are the current version. Each process has a pipe to the start command and ends when the pipe closes, so none is left behind, also when the start command is killed. When the app starts, one process at a time looks for files that were never recorded.
**How it was tested.** `test_several_backends.py` starts the app with its real start command and asks each backend in turn. A dataset was cleaned through one, and the other used the new version. A join, a document and a report made through one were used through the other. 42 routes gave the same answer for another user's id and for one that never existed. An account was deleted with a marker text, and nothing was left. One backend was killed while a job ran: the job went on. Then everything was started again. The sign-in tests also run with two backends now. The AI and the embedding model are stand-ins.
**Mistakes found on the way.** The web server's own way to end its processes sent a signal to every program in the same terminal. It is not used. Also, when both processes waited for a connection, the one that came too late could stand still until the next one arrived. A test with 300 connections checks this now.

## Load test

**What it does.** It plays up to 40 people who use the app at the same time, and checks afterwards that nothing went wrong.
**How it works.** Locust, a free program, plays the people: most ask questions, some open saved answers, upload small files, or start long work. The app runs with two backends and the worker on a throwaway database. The AI is a stand-in that answers after 0.5 to 3 seconds, so no calls are used up. Every connection that would leave the computer is refused and makes the run fail. Afterwards the database is compared with what the people saw: the counters, the jobs, and whether anybody received a word that belongs to somebody else.
**How it was tested.** `test_load_rules.py` runs the site for a short time with six people, one of whom sends far too much. Then it plants one mistake at a time, and the checks must find each. The results of the long runs are in `load-test-results.md`.
**Mistakes found on the way.** There were two in the app. On the first calls of a new day, a person could be told that the AI calls of all users were used up, although they were not. It happened when two processes made the first call at the same moment. No limit was ever passed. And the backends closed a connection after five quiet seconds. With 40 people, two requests were sent at the very moment their connection was closed, and got no answer. It now stays open for 75 seconds. Both are corrected and have a test of their own.
**Limits.** The numbers are for one computer that also plays the people. The AI and the embedding model are stand-ins, so real answers take as long as the provider needs.

## Workspaces in the database

**What it does.** Nothing a user can see yet. It prepares the database so that several people can share data later.
**How it works.** Every dataset, document, answer and result used to belong to a user. Now it belongs to a workspace, and a second column says who added it. Everybody gets a personal workspace with the same id as their account. So no row and no file has to move.
**How it was tested.** `test_workspaces_migration.py` fills a throwaway database and folder with the older version, notes every row, file and hash, runs the migration and compares: all are the same. The audit chain still verifies.
**Limits.** The migration cannot be undone. A copy of the database and the data folder is the only way back.

## Roles: owner, editor, viewer

**What it does.** It decides what a person may do in a workspace. A viewer looks, an editor adds and changes, an owner may do everything.
**How it works.** The browser says which workspace is open. That is only a wish. In every single transaction the database looks up the role of this person in this workspace. Without a role it shows no rows. In the code, a person and a workspace are two different types, so they cannot be mixed up by mistake.
**How it was tested.** `test_roles.py` calls every route as owner, editor, viewer, former member and stranger. Then it asks the database the same with the app's own checks left out. After that, a second reviewer who had not written the code tried to reach the data of another workspace through all 50 routes that touch data and through the functions of the database. No data could be read or changed. Four smaller mistakes were found and corrected; `test_role_changes.py` keeps them from coming back.
**Limits.** Whoever knows the database password can read everything.

## Teams and invitations

**What it does.** A person can create a team, invite others and switch between workspaces in the header.
**How it works.** The app sends no emails. An invitation is kept with the email address and is shown when somebody signs in with that address, if Google or GitHub has verified it. It ends after 14 days, or when the person who sent it is no longer an owner of the team. The address of each page contains the workspace, so two tabs can show two different ones. A team always has at least one owner.
**How it was tested.** `test_teams.py` tries a wrong, an unverified and an expired invitation, and the last owner who wants to leave. `test_two_workspaces.py` uses the real pages with a stand-in for the sign-in, with two workspaces open at the same time.
**Limits.** An owner can remove another owner. Somebody who takes over an old email address could see an invitation meant for the person before.

## Deleting with teams

**What it does.** It makes deleting correct when several people share data.
**How it works.** An editor deletes what they added, but not if colleagues have saved answers, results or cleaned versions of it, because those would go too. An owner deletes everything. A team is deleted by typing its name. When a person deletes their account, their personal workspace goes. A team where nobody else is goes too. For a team that would have no owner, the page asks: give it to another member, or delete it. In other teams the items stay, shown as added by a former member.
**How it was tested.** `test_deleting_teams.py` goes through every case with marker texts and looks for them afterwards in every table and file. `test_delete_resume.py` stops the app at 16 points and starts it again: each time the deletion was finished. Other teams were unchanged and the audit chain verified. A second reviewer tried again to reach the data of others. Nobody from outside could. One real mistake was found: an owner who had been removed could come back with an invitation sent earlier to a second address of their own. Such invitations now end with the rights of the person who made them. Two smaller mistakes about deleting were corrected as well, and each has a test.
**Limits.** What was already sent to the AI, backups and downloaded files cannot be deleted by the app.

## One gate to the AI

**What it does.** Every text for the AI passes one check before it leaves the computer.
**How it works.** The part of the app that asks the AI must say what its text contains: the question, column names, values, results or document text. If it does not say so, the text is refused. The gate masks personal data once more and notes in the audit log which kinds were sent, but never the text. If the settings cannot be read, nothing is sent. Error messages that quoted a value from the data are cleaned first.
**How it was tested.** `test_ai_gate.py` (with `test_ai_gate_retries.py`) sends marker texts of each kind through every AI feature and looks at what arrives at the stand-in for the AI. A call that says nothing is refused. The 56 questions of the eval gate gave the same answers as before.
**Limits.** The gate believes what the caller says. That each caller says the right thing is checked with the marker texts. A real AI model was not used.

## Privacy settings of a workspace

**What it does.** The owner decides what may go to the AI. *Standard* is as before. *Strict* sends no values and no document text. *No AI* sends nothing.
**How it works.** The settings are read again at every AI call, so a change counts at once, also for a job that is waiting. There are three switches: the backup provider, files with a lot of personal data, and downloads by viewers. An editor can mark a column as private. A line before the first AI step says what will be sent. It is made by the same code that makes the real text.
**How it was tested.** `test_privacy_levels.py` tries every level with every feature and looks for planted values in every text. It also changes the level while a job waits, makes the settings unreadable, and checks that viewers and editors cannot change them.
**Limits.** Not every name or kind of personal data is recognised. Only *No AI* sends nothing. How well answers are at *Strict* was not measured, because no real model was used.

## Service page for the administrator

**What it does.** The administrator sees whether the service is healthy: running processes, AI providers, space, the audit chain, totals of the last 30 days, people with counts, and jobs.
**How it works.** Each process counts in memory and adds its numbers to the totals in the database every ten seconds. The figures come from functions in the database that first check whether the person is an administrator. There is no rule that lets an administrator see rows of other people.
**How it was tested.** `test_service_page.py` plants a marker in file names, questions, contents and a team name, and looks for it in every reply. Somebody who is no administrator is refused by the app and by the database. Two processes that count at the same time lose nothing.
**Limits.** A process that is killed loses the numbers of its last seconds. The audit chain and the size of the files are looked at every ten minutes at most.

## Limit and pause

**What it does.** The administrator can change how many AI calls a person has a day, and pause or resume an account.
**How it works.** While an account is paused, its requests and sign-ins are refused with the reason. Its waiting and running jobs are cancelled, and the database shows it no rows. Nothing is deleted. The person finds each change in *My activity*. Nobody can pause themselves.
**How it was tested.** `test_limit_and_pause.py` pauses an account while a job of it runs: the job makes no more AI call and saves nothing. Others in the same team go on working. After resuming, the same session works again. Two administrators who pause each other at the same moment: one always stays.
**Limits.** An AI call that is already on its way is not cut off. Cancelled jobs must be started again by hand.

## What an outside AI program may get

**What it does.** An AI program outside of this app can later ask it for figures. This part decides what may leave. It starts switched off for every workspace.
**How it works.** An owner chooses between nothing, figures, and figures with text of documents. The privacy level still counts above that. Every result must say what it contains, otherwise it is refused. Personal data, secrets, web addresses and invisible letters are taken out of names and texts. Only summaries can be calculated. In a file with private columns, a figure must stand for at least 5 rows, and small groups are shown together.
**How it was tested.** `test_leaving.py` tries a marker of each kind at each level and switch position. `test_summaries.py` tries groups of 4 and of 5, filters that leave few rows or leave few out, and private columns in every place of a calculation.
**Limits.** Somebody who compares many large groups with each other could still work something out. Names of people inside ordinary text cells are not recognised.

## Access tokens for outside AI programs

**What it does.** On the Account page a person can give an AI program outside of this app access to one workspace, and end it again. An owner decides on the Privacy page whether that is possible at all.
**How it works.** The app makes a random token and shows it once. Only its SHA-256 is stored, as with sign-ins. The token belongs to one person and one workspace and never gives more than that person may do. It ends after 7, 30 or 90 days, when the person ends it or signs out everywhere, when they leave the workspace, when the account is deleted, and when the owner switches outside programs off.
**How it was tested.** `test_outside_tokens.py` looks for the token in every table and in the log. It tries wrong, ended, expired and paused tokens and one of a removed member: all get the same answer. Eight tokens asked for at the same moment give five. An account is deleted while its token is in use.
**Limits.** The outside program keeps the token as readable text in its own settings. Whoever can read those can use it until it ends.

## Reading for outside AI programs

**What it does.** With an access token, an outside AI program can ask for four things: the list of files, the columns of one dataset, the list of saved answers, and one saved answer. It gets names, types, counts and summaries. It never gets a file, a row or a cell of a private column.
**How it works.** These routes accept only an access token, and all other routes refuse it. The workspace comes from the token, never from the request. Each result says what it contains, and one function compares that with the owner's settings before it leaves. Then the app writes an audit entry. If the entry cannot be written, the result is not sent. A token has 20 calls a minute, 200 an hour, 500 a day, and 5,000 lines a day.
**How it was tested.** `test_outside_reading.py` tries every route with the wrong kind of sign-in, and as owner, editor, viewer, former member and stranger. It plants marker names in files, titles and answers and looks for them in every result. A separate reviewer then found six ways to get more than allowed; each is closed and has its own check. Two real processes ask 40 times at once: exactly 20 calls go through.
**Limits.** An instruction hidden in a file name still reaches the outside program, as marked data. What that program then does is outside of this app.

## The bridge to an outside AI program

**What it does.** Claude Desktop, Claude Code and similar programs can use the app's tools through the Model Context Protocol (MCP).
**How it works.** The AI program starts a small Python program and talks to it over standard input and output. The small program turns each tool call into one request to the app on 127.0.0.1. It has its own environment, imports nothing from the app and holds only the access token and the fixed descriptions of the tools. All checks are in the app, so changing the small program gains nothing.
**How it was tested.** `test_bridge.py` uses the test client of the official package, with the newest protocol and an older one, and an old client written by hand. It tries 14 kinds of failure, a proxy, a redirect, and a print in the wrong place. It checks that only 127.0.0.1 is contacted.
**Limits.** It was tested with the package's client, not with Claude Desktop or Claude Code themselves. That is in the manual checklist.

## Calculations for an outside AI program

**What it does.** The outside program can ask for a count, a sum, an average and similar figures, also for each group. Each calculation is saved in History under *AI programs*, so a person can compare what the AI says with what was computed.
**How it works.** The program sends a plan in the same closed language that the app's own answers use, never SQL or code. The app checks the plan, computes it twice in two independent ways, saves the result and only then gives it. If the two disagree, nothing is given. Rows are never listed. In a file about people, the app first works out from the file alone which columns may be used: every combination of their values must cover at least five rows. So neither one figure nor the difference between several is about fewer than five rows. One calculation runs at a time for each person, for at most 30 seconds.
**How it was tested.** `test_outside_calculate.py` runs the plans of the evaluation questions and compares the figures with the page. It tries lists of rows, private columns, nonsense, huge plans, a disagreement, a slow calculation, a full disk, a role and a switch changed in the middle, and a file deleted just before saving.
A test makes every allowed calculation on twelve made-up tables and shows that no sum or difference of the results is about one person.
**Limits.** Five rows can belong to one person who appears five times. In a file without private columns, the numbers of a single row can still be calculated by asking for exactly that row. A calculation that is too slow gives no answer but runs on until it ends.

## Searching documents for an outside AI program

**What it does.** The outside program can search one document and gets up to five passages with their place. It writes its own answer from them.
**How it works.** The search is the one that the Documents page uses, with the model on this computer, so no AI is asked. An owner must have chosen *Figures and text* on the Privacy page. Personal data with a known form is masked. Each passage stands between two marks with a random number, so a text in the document cannot pretend that it has ended.
**How it was tested.** `test_outside_passages.py` compares the passages with those of the page. It plants a forged end, an instruction and a web address in a document. It tries every position of the switch, both strict privacy levels, a document with much personal data, and a document that is deleted during the search.
**Limits.** Names of people in a text are not masked. An instruction in a document still reaches the outside program, as marked data.

## Regular tables and metrics

**What it does.** A person says which file is the regular data of something, such as orders, and until which day it is complete. On it they define metrics: named calculations that everybody in the workspace uses in the same way.
**How it works.** A newer file takes the place of the old one only after code has compared the two. With a missing column, another type or lost weeks it is held. A definition is a closed form: one calculation or a ratio, filters, a unit, columns to split by. Each value is computed with DuckDB and with pandas and is kept only when both agree. A change makes a new version. The AI may write a definition from words, but it is checked like something that a person sent.
**How it was tested.** `test_calculations.py` has three made-up tables with changes planted on purpose; the expected figures were written down before the code. In 10,000 random cases the parts add up to the whole. Two uploads at once, a damaged file and every role were tried.
**Limits.** Files up to 50 MB with a date column. Weeks from Monday and calendar months only. A wrong definition gives a wrong figure that both computations agree on.

## Monitoring, alerts and schedules

**What it does.** The app checks watched figures after each newer file and raises an alert when a rule is broken. An owner can have a shared sheet read once a day.
**How it works.** A check is a job in the queue and asks no AI. The database allows one alert for a rule and a period, so two workers cannot make two. A schedule works with the rights of the owner who switched it on, and stops by itself when that person is no owner any more.
**How it was tested.** `test_monitoring.py`, `test_clock.py` and `test_daily_sheet.py`: a crash in the middle, two workers, a computer that was off for three weeks, a person who was removed, a sign-in page in place of the sheet. No real Google address was used.
**Limits.** Alerts appear only in the app. Nothing happens while the worker is off. Limits that are chosen badly give too many or too few alerts.

## Why did it change, and what comes next

**What it does.** Shows in which groups a change is, whether the data itself looks odd, and a forecast with a range.
**How it works.** The parts are computed by code and must add up to the change, or they are not shown. Five simple forecast methods are tried on the past of the metric, and the best one is used if it is good enough.
**How it was tested.** `test_outlook.py` changes the future and checks that the forecast stays the same, so no later value is ever read. On made-up series the range holds the real value as often as it says.
**Limits.** It shows where, never the cause. Many real series are too short or too uneven for a forecast, and the app then gives none.

## Dashboards and the weekly brief

**What it does.** Dashboards show pinned metrics and saved answers. Every week the app makes a draft brief about the watched figures, and a person approves it.
**How it works.** All facts are computed before a word is written. Approving names a check sum of the exact text and figures that the person saw; if anything changed since, the database refuses. An approved brief cannot be changed, not even by the app.
**How it was tested.** `test_briefs.py` and `test_dashboards.py`: two approvals at once, data that changed after the page was opened, a viewer who sends the request directly, a deleted source file.
**Limits.** A person can approve without reading. A PDF that was downloaded cannot be taken back. Whole Auto-Analyze reports cannot be pinned.

## Sentences by the AI, without figures

**What it does.** The AI can add a few sentences to a brief, an explanation or an investigation.
**How it works.** It never sees a figure. It writes named slots, and code puts the figures in. Beside slots it may use only words from a short fixed list, without directions, sizes, causes or "not". A sentence that breaks a rule is dropped. Without a usable sentence the text made by code stays.
**How it was tested.** `test_writer.py`: figures in digits and in words, a false direction, two facts mixed, a metric whose name is an instruction, a crash after the call, no calls left, *Strict* and *No AI*.
**Limits.** The sentences are simple. How often a real model writes usable ones was not measured.

## Memory and investigations

**What it does.** A workspace can remember words, rules and notes. *Investigate* answers why a metric changed with specialists that each do one fixed step.
**How it works.** People write the memory, never the AI, and entries with personal data are refused. Rules are filters that code applies. An investigation runs as a job with at most 8 steps, 120 seconds and 3 AI calls. The specialists can only read; the list of functions they can reach is checked by a test.
**How it was tested.** `test_memory.py` and `test_investigation.py`: a planted instruction in a note, a role that is taken away in the middle, each limit, newer data in the middle, and the whole answer without AI.
**Limits.** Rules count for questions only, not for metric pages. An investigation is about one saved metric. If a colleague saves a false note, answers can be misled by it, but each answer shows what was used.

## Attack on the finished work

**What was done.** A separate agent that had not written the code attacked the separation of workspaces, the roles, the jobs, deletion and the privacy rules, on a copy with throwaway databases.
**What it found.** No way through the app to read, change, count or notice another workspace's items. It did find weaknesses inside one workspace: the private mark of a column was lost with newer data, a column that was marked later was still shown in explanations, a person's name in the name of a metric could reach the AI, a waiting check was lost when its person left, and an editor's deletion could take a colleague's note with it. All were corrected, together with three gaps that only somebody with direct access to the database could have used.
**How it was tested.** `test_after_attack.py` repeats each case. `test_bi_isolation.py` finds every address of these pages by itself and tries another person's id in each place.
**Limits.** A first name in small letters is not recognised as a name. If an owner says that a column is not private, that counts for one file only and must be said again for newer data.

## Outside AI programs and regular tables together

**What it does.** The access for outside AI programs and the metrics pages were built at the same time in two branches. This part makes sure that one does not open a way around the rules of the other.
**How it works.** Only named kinds of saved answers are given to an outside program, so explanations and investigations are not. In a workspace that has metrics, regular tables, dashboards or remembered words, no typed question and no answer to one is given, because each can hold such a name. If one file of a regular table is about people, that counts for all files of the table, also after the first one is deleted, and for datasets that were made from them with a join. Of such files only one gives figures: the first one that was asked. The app remembers this, because two files could be compared, and the difference can be one person.
**How it was tested.** `test_outside_and_metrics.py` plants marker names in metrics, briefs, dashboards and the memory and looks for them in every result. `test_outside_together.py` and `test_outside_joined.py` repeat the ways in which a separate agent had worked out one person's amount. `test_merge_migrations.py` updates a filled database and compares it with a new one.
**What the attack found.** The first version compared the files with each other and refused small differences. In the first round the agent found many ways around it, for example with three files, or with a column that had another name. Remembering what was asked is simpler. Two more rounds found gaps in the new rule, mostly files that the state "about people" did not reach, and these are fixed too. The last fixes were tested, but not attacked again.
**Limits.** Newer data about people cannot be calculated by an outside program once an earlier file was. Two files that were uploaded separately, or two versions of a file outside of a regular table, are not recognised as belonging together, unless they have the same content. When a regular table and all its files are deleted, nothing about them is remembered.

## Cleaning that does not change a meaning in silence

**What it does.** Reading and cleaning a file no longer turn a value into another one without saying so. Codes keep their zeros, a comma is not dropped from a number, and dates with two readings are not guessed.
**How it works.** Numbers are read by a small strict reader that knows every reading of a text. If there are two, the column stays text and the log says why. Every rule gives one of four results: found, found nothing, did not apply, or failed.
**How it was tested.** `test_silent_changes.py` holds the 30 proven cases of the design. On the cleaning benchmark, the correct cells that cleaning made wrong went from 8,722 to 0, and the precision of all changes from 33% to 100%.
**Limits.** More columns stay text. A row called *Total* that is not a sum stays in the data and has to be looked at.

## Clean-up of old data

**What it does.** A command lists data left from before accounts and removes it only when asked.
**How it works.** It looks in a fixed set of old places. Without `--delete` and the typed word `DELETE` it changes nothing. Old audit files stay unless asked for.
**How it was tested.** `test_clean_old_data.py`, on temporary folders and a temporary database. It has not been run on real old data. Nine safeguards were broken one at a time, and each break was caught.

## Framework update

**What it does.** Next.js, the web framework, was updated to 15.5.31.
**How it was tested.** The type check, the build and the test suite.

## Open points beside every figure

**What it does.** When cleaning found something that a person has to decide, every figure made from that data says so. The line is amber when the point is on a column that was used.
**How it works.** The rules leave names of columns and counts, no values, for each version of a file. The line is looked up when the figure is shown, so it is never older than the page. A saved answer keeps what was said then and adds what became of it.
**How it was tested.** One file goes through every page that shows a figure. A second test reads the source code and fails when a new page opens a table without asking.
**Limits.** For an answer that ran code, the columns are found by their names in the code. If none is found, every point counts.

## Cleaning, step 3: measuring what cleaning does to answers

- **What it does:** says for every way of cleaning how many defects are solved, asked about, missed or made worse, how often correct data is questioned, and how many of 40 questions get a wrong answer without a notice.
- **How it works:** each defect has a twin that looks alike and is right. A tool that "solves" everything also spoils the twin. The answers come from closed plans, so no AI takes part.
- **How it was tested:** with hand-made results whose scores are known: the truth, the file as it is, every value spoiled, a question about everything, a crash.
- **Limits:** made-up files, 11 of each kind. Zero false questions among 198 means at most 1.9%, not zero.

## Cleaning, step 4: two computations and a list

**What it does.** A cleaning is a list of small operations on the uploaded file, such as "read `amount` as numbers". The file itself is never changed. The same file and the same list always give the same table.

**How it works.** The file is read as text, so nothing is lost before anybody looked. Fixed rules sort what they find: one reading, nothing lost and undoable is done, everything else is a question. The list is then carried out twice, by two parts of the code that share nothing but the list. When one cell differs, nothing is saved. To undo a step, it is taken off the list, and the rest is done again from the uploaded file.

**How it was tested.** Each operation has examples worked out by hand. The two computations were compared on more than 1.8 million made-up texts. Each safeguard was broken on purpose to see that a test notices.

**Limits.** The check shows that a step was done exactly. It cannot show that the step was a good idea.

## Cleaning, step 5: a person decides

**What it does.** Whatever has two readings, or could lose something, waits as a question. The person who added the file sees what each choice does to the figures before choosing.

**How it works.** A card carries a digest of exactly what it would do, down to every cell. A decision names that digest. When the card is another one by now, nothing is applied and the new card is shown. All choices of one press make one version. Every earlier version can be used again.

**How it was tested.** With an owner, an editor, a viewer and a stranger, through the pages and directly against the database. Two approvals at the same moment give one version and one message.

**Limits.** The check proves that the choice was carried out exactly. Whether it was the right choice is up to the person.

## Cleaning, step 6: recipes for regular tables

**What it does.** The answers given for one file hold for the next files of the same regular table. A file that is not what was decided about is held, and the file before stays in use.

**How it works.** The recipe keeps rules and what the columns usually look like, never numbers of rows. A saved answer is used only for the same question. For words it has to be about words that the answer was given for.

**How it was tested.** One pair of files for each kind of change: order and names of columns, new columns, new and similar categories, dates, decimal signs, currencies, sizes, texts and copies. Also the shared sheet that is read while nobody is there.

**Limits.** The recipe knows only what the file before showed. A change that looks normal in every column is not noticed.

## Cleaning, step 7: values that look wrong

**What it does.** Values that can be read and still look wrong become questions: 100 times too large, below zero, in the future, in another unit, in the wrong column, an end before its start, or nearly the same row twice.

**How it works.** Every check looks at values and at rules between columns that hold for nearly all rows. Quantity times price is the amount in 98% of the rows, so the other 2% are worth a question. An order that is 100 times larger and keeps the rule is real, and nobody is asked.

**How it was tested.** Each kind of mistake is planted next to a correct case that looks the same. All columns are also renamed to `c1`, `c2`, `c3`, and the same questions have to come out.

**Limits.** Wrong values inside the usual range are not found. All limits are start values from the development split.

## Cleaning, step 8: large files

**What it does.** A file over 5 MB is cleaned in the background. The page says how far it is. Files over 50 MB used to be left as they came. Now they are cleaned with the same rules.

**How it works.** A worker starts a separate process with a memory limit. It does exactly what happens with a small file and writes one new table. Only when everything is checked does the new version replace the old one, in one step.

**How it was tested.** Files of 1 and 5 MB were cleaned both ways, and the results are equal. Files of 49 and 195 MB were cleaned by the job, and both computations agreed. The job was also stopped in every way we could think of: cancelled, killed, out of memory, out of time, dataset deleted. Nothing was left behind.

**Limits.** 200 MB is the largest upload. A file that needs more than 4.5 GB of memory is refused with a sentence.

## Cleaning, step 9: what the AI may do

**What it does.** When a file with new columns has open questions, a person can ask the AI once. It marks the answers it thinks are likely. The older agent, which wrote its own code to change data, was removed.

**How it works.** The AI gets a description of the columns and a list of numbered questions with their choices. Its reply may only name those numbers. Anything else in the reply is thrown away, so it cannot add a step or write a sentence on the page. The result is kept for this layout, so the next file with the same columns needs no call.

**How it was tested.** A stand-in model counts the calls and tries to misbehave: it invents steps, columns and values, and sends broken text. A column name and a cell that contain an instruction change nothing. Planted emails, phone numbers and names of people are looked for in the text that is sent.

**Limits.** No real model was used in the tests. The mark says "not checked" because nobody checked it.

## Cleaning: what an attack found

**What was done.** After step 5, a separate agent tried to make the cleaning lie, lose data or cross a border between workspaces. It found no way between workspaces. It found over twenty faults elsewhere, although all tests and the benchmark were green.

**What they had in common.** Most were a rule that was right for the usual case and silent for the rare one. A time lost its offset, a customs code became a number, a row above the names was left out. The second computation agreed, because it trusted the same text table. It now reads the file again and tests the table itself.

**How it was tested.** Each finding is a test, and each fix was broken on purpose to see that the test notices. A program also made 7,000 random files, answered questions at random and compared each card with what then happened.

**Limits.** An attack finds what its author thinks of. The benchmark did not show any of these faults, so its perfect precision holds for the defects that it contains, and not for every file.

## Cleaning, step 10: AI programs outside of the app

**What it does.** An AI program that reads a dataset over MCP is told how many questions about its cleaning are open, and whether they touch the columns of a figure.

**How it works.** The app sends numbers, names of columns and fixed sentences. For files about people that could be compared with each other, it always sends the same sentence, whatever is open.

**How it was tested.** Planted values and names are looked for in everything that is sent, at each privacy level. A token was tried on every page of the cleaning, and none opened.

**Limits.** The app cannot make the other program repeat the note.

## Cleaning: what the second attack found

**What was done.** After step 10, a separate agent attacked the parts around the cleaning: recipes, large files, the AI help and the programs outside of the app. Again it found no way between workspaces, and 16 faults elsewhere.

**What they had in common.** Most of them were about a second moment. An answer was right for one file and wrong for the next. A figure was harmless alone, and told a person's pay beside the figure from the day before. A column was private, and its copy was not.

**How it was tested.** Each finding that was fixed has a test, and each fix was broken on purpose to see that the test notices.

**Limits.** An AI program outside of the app now gets no new figures from a file about people after a cleaning decision. That is safe, and it means that the person has to look in the app.

## Cleaning: the test on files that nobody had seen

**What was done.** One part of the benchmark was locked away while the cleaning was built, and used once at the end. It has 19 files with 1.5 million cells.

**What came out.** The cleaning made 333,888 changes there and none of them was wrong. No correct cell was changed. None of 216 questions got a wrong answer without a warning; with the uncleaned files, 45 of the 85 answers were wrong like that.

**What was weaker.** On these files it found fewer of the mistakes. The clearest case: a word written in two ways was found every time in the files used for building, and never in the locked files. Such a cell stays as it is, and nobody is asked.

**Limits.** This shows that the cleaning is careful, not that it finds everything. The files are made by a program, so real files can be different again.

## Cleaning: the result, and three weak spots

**The result.** The old cleaning changed 8,722 of 701,475 correct cells into wrong ones, and one of three changes was right. The new cleaning changes no correct cell in the same files, nor in the locked ones. What it cannot be sure of is a question to the person who added the file, and every figure says so until it is answered.

**The three weak spots.** The locked files showed that some mistakes were neither fixed nor asked about: words written in two ways, yes and no in several ways, and stand-ins for "missing". The causes were found with new files made for this, and not with the locked ones.

- **Words:** only capital letters, spaces and a full stop were compared. A hyphen, an "&" or a slip of the hand made another word.
- **Yes and no:** few words were known, and one other word cancelled the question.
- **Missing:** "Unknown", "-999.00" and 1900-01-01 passed as values.

**What changed.** All of these are questions now, and nothing is joined or made blank without an answer. In 225 new files, 156 mistakes were passed over in silence before and none is now. In 99 files with correct data that only looks wrong, nobody is asked.

**What was hard.** A rule that finds slips of the hand also finds two people with nearly the same name. So it leaves columns with people alone, and a slip in a name is not found there.

**Limits.** The locked files were used before these fixes, so their scores say nothing about them. They can no longer test the fixes for yes and no and for "missing" fairly either: nine everyday words that these rules now know, such as "unknown" and "enabled", are also in the locked files. The new files were made together with the fixes, so real files will hold forms that nobody thought of.

**The test with files of somebody else.** After the fixes, a separate agent that did not see the cleaning code made 270 tables. They were run once and nothing was changed afterwards.

| Mistake | Cells found | Tables found whole | Correct tables asked about |
|---|---|---|---|
| Words written in two ways | 33.6% of 1,125 | 17 of 60 | 2 of 30 |
| Yes and no | 38.0% of 6,453 | 16 of 60 | 0 of 30 |
| Stand-ins for "missing" | 84.1% of 931 | 47 of 60 | 9 of 30 |

No cell was made wrong without an answer. But the full scores on our own files were too good: whoever writes the rules and the test files together tests what they already thought of. A careless yes can also do harm, for example when `NA` is the code of Namibia. The set is not perfectly blind, because the agent could see the titles of the last commits.

## Right calculation, wrong answer: what a review found

**What was done.** A review of the whole project looked for wrong answers that carry the label *cross-checked*. It found that the double calculation holds: no sum was computed wrongly. But a sum can be right and still answer another question, or count a row that is no record. The faults were first made into 20 questions for the evaluation gate. On the old code 12 of them gave a wrong answer that was called cross-checked. The next sections say what was changed.

**How it works.** The replies of the AI for these questions are written by hand, and many are wrong on purpose. So they test what the app does with a bad plan, not how good a model is. `eval_data/gate/hard/build_hard.py` makes the files and the expected answers.

**How it was tested.** The gate failed before the fixes. Now all 76 questions are right, and none is wrong and called cross-checked.

**Limits.** The questions were written from faults that were known. They do not show how often a real model makes such a plan.

## Subtotals with a name

**What it does.** Rows such as *East Total*, *Total for East* or *Net Total* are not counted as data. Before, they were added to the sum a second time.

**How it works.** The name in the label is looked for in the rows above. The row is set aside only when its numbers are the sums of that group. A row that looks like a total and does not add up stays, and the user is asked. A product called *Total Care* stays without a question.

**How it was tested.** `test_named_totals.py`, with the forms that Excel's command Subtotal writes, groups inside groups, and products and companies with *Total* in their name. The check of the cleaning has its own rule for labels.

**Limits.** *East Average* and *East Count* are not recognised.

## 1.200 with two readings

**What it does.** In a file with semicolons, `1.200` can be 1,200 or 1.2. The app no longer takes 1.2 in silence: the column stays text and the user is asked.

**How it works.** The file can hold the answer itself. A value such as `12.5` or `0.250` shows that the point is a decimal point, and a column with `12,50` shows the opposite. Only without such evidence is there a question.

**How it was tested.** `test_delimiter.py`, and two questions of the gate, one for each case.

**Limits.** Files with tabs or bars are read as before, unless a column shows a decimal comma.

## A date means the whole day

**What it does.** "Up to 5 March" includes all orders of 5 March, also when the column holds times. Before, everything after midnight was left out.

**How it works.** A date without a time gets its own type in the plan. SQL compares with the start of the next day; pandas compares the day of each value. The two computations share only the type, so they still check each other. A month in place of a day is refused where it could mean two things. Metrics, memory rules and outside AI programs use the same plan, so it holds for them too.

**How it was tested.** `test_whole_days.py` compares every kind of comparison with a count made by hand, and five questions of the gate.

**Limits.** Files over 50 MB and code written by the AI do not go through the plan. Values of metrics that were kept before are deleted by migration `0050` and computed again.

## What stands beside an answer

**What it does.** A table with more than 1,000 rows says *Showing the first 1,000 of 1,200 rows*. An answer also says when more rows have the same value as the last one shown, when "is not" left out blanks, and what a group without a name is. It is not called cross-checked when the plan looks for a text that no row has, or when the question names a value that the plan does not use.

**How it works.** `analysis/plan_fit.py` compares the question, the plan and the data without a model. The number of rows comes from both computations and is given only when they agree. An outside AI program gets the same facts in sentences without values from the file.

**How it was tested.** `test_plan_fit.py`, `test_summaries.py` and `test_computed_headings.py`. The comparison of the page with the answer to outside programs now includes the number of rows. An older test had fixed the wrong number, 1,000 in place of 3,000; it was corrected.

**Limits.** Only texts are compared, and only in columns with up to 50 different values. A plan with the wrong kind of calculation is not noticed. For a metric, a value that is not there is named before saving only.

## Shortcuts match whole words

**What it does.** "What is the total revenue?" adds up `revenue`. Before, it could take `other_costs`, because "the" is a part of that name.

**How it works.** A shortcut needs exactly one column that the question names in full. In every other case the question goes to the plan. Words such as "head" count only when they stand alone.

**How it was tested.** `test_shortcut_guard.py` and five questions of the gate.

**Limits.** More questions than before need a call of the AI. A shortcut is still not cross-checked.

## Who can open the app

**What it does.** The web app answers on this computer only. A list of email addresses says who may sign in; without it nobody can. An import from PostgreSQL needs a password.

**How it works.** The `npm` commands start the web app with `-H localhost`. `ALLOWED_EMAILS` is compared with the verified addresses of the Google or GitHub account, also for people who already have an account. Without the list nobody can sign in, and a single `*` lets everybody in. The backend warns about both at the start. Without a password, the PostgreSQL library would have used one that the owner of the computer has saved.

**How it was tested.** `test_accounts.py`, `test_start.py`, `test_sign_in_rules.py` and `test_postgres_connector.py`. With `-H localhost`, the built web app was tried by hand: signing in through both stand-in providers worked, and the address of the computer in the network was refused.

**Limits.** `http://127.0.0.1:3000` does not answer any more. Taking an address off the list does not end a session that is open; pausing the account does.
