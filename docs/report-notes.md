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

## Clean-up of old data

**What it does.** A command lists data left from before accounts and removes it only when asked.
**How it works.** It looks in a fixed set of old places. Without `--delete` and the typed word `DELETE` it changes nothing. Old audit files stay unless asked for.
**How it was tested.** `test_clean_old_data.py`, on temporary folders and a temporary database. It has not been run on real old data. Nine safeguards were broken one at a time, and each break was caught.

## Framework update

**What it does.** Next.js, the web framework, was updated to 15.5.31.
**How it was tested.** The type check, the build and the test suite.
