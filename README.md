# AI Assistant for Data Analysis

Ask plain-English questions about a spreadsheet and get numbers you can check. The assistant is built around one rule: **a wrong number must never be shown as verified.** In spreadsheet analysis a language model decides *what* to compute and the computation runs on your data; most answers go through a typed query plan that a second independent computation checks, and each answer says how it was produced. Documents and Join Datasets are beta: their answers are not cross-checked.

<p>
  <img alt="Next.js" src="https://img.shields.io/badge/Next.js-15-black">
  <img alt="React" src="https://img.shields.io/badge/React-19-61DAFB">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Python-009688">
  <img alt="DuckDB" src="https://img.shields.io/badge/DuckDB-SQL-FFF000">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-accounts%20and%20saved%20data-336791">
  <img alt="Document search" src="https://img.shields.io/badge/document_search-RAG-purple">
</p>

| | |
|---|---|
| Automated test modules | **221**, all offline (no network, no API key) |
| Eval gate | **76** hand-checked questions over 8 datasets, 56 with recorded replies of the model and 20 with replies written by hand to set traps: 76 correct, **0 wrong answers shown as verified** |
| Adversarial suite | **92** attack checks: query-plan, sandbox, prompt injection, hijacked model, cross-session, resource |
| Double computation | **10 of 10** injected engine faults caught; no false alarms over **2,500** random plans |

---

## Screenshots

All screenshots use the sample file `AST 2.0/eval_data/sample_sales.csv`.

<img src="docs/screenshots/01-home.png" width="900" alt="Home page with upload sidebar and tabs">

*The home page: load a spreadsheet from the sidebar, then ask about it.*

<img src="docs/screenshots/02-upload-profile.png" width="900" alt="Dataset profile after upload">

*After upload you see row and column counts, a preview and each column's type.*

<img src="docs/screenshots/03-answer.png" width="900" alt="Answer to a revenue by region question with its verification label">

*A plain-English question, answered with a note saying how the numbers were checked.*

<img src="docs/screenshots/04-how-computed.png" width="900" alt="How this was computed panel for a query plan, showing its DuckDB SQL">

*Open "How this was computed" to see the SQL or code behind the answer, and how it was run.*

<img src="docs/screenshots/05-auto-analyze.png" width="900" alt="Auto-Analyze verified findings and charts">

*Auto-Analyze lists findings whose numbers were checked, with supporting charts.*

<img src="docs/screenshots/06-cleaning-audit.png" width="900" alt="Cleaning report and audit trail">

*The cleaning report and audit trail account for every change made to your data.*

<img src="docs/screenshots/07-light-mode.png" width="900" alt="Answer view in light mode">

*The same answer in light mode.*

---

## Contents
1. [Screenshots](#screenshots)
2. [Design: five hazards and their controls](#design-five-hazards-and-their-controls)
3. [Features](#features)
4. [Architecture](#architecture)
5. [Getting started (Windows)](#getting-started-windows)
6. [Outside AI programs](#outside-ai-programs)
7. [Configuration](#configuration)
8. [Testing and evaluation](#testing-and-evaluation)
9. [API](#api)
10. [Known limitations](#known-limitations)

---

## Design: five hazards and their controls

The system was designed hazard-first: name what must never happen, state the rule that prevents it, enforce the rule at one place in the code, and keep a test that proves it.

| # | Hazard | Control | Proof |
|---|---|---|---|
| H1 | A wrong number is shown as verified | Typed query plans, double computation, the eval gate, a dropped-condition guard | `tests/analysis/test_plan_verify.py`, `python -m evaluation.eval_gate` |
| H2 | One user's data reaches another | Every route needs a signed-in user; files, document indexes, caches, jobs and results are looked up in the open workspace only, and the database looks up the person's role there in every transaction, so an id from somewhere else gets the same answer as one that never existed | `tests/api/test_user_isolation.py`, `tests/api/test_roles.py`, `tests/api/test_route_coverage.py`, Part 4 of the adversarial suite, `tests/storage/test_versions.py` |
| H3 | Generated code reaches secrets or the host | Hardened sandbox: AST checks, allowlist proxies, no file writes while generated code runs, reduced environment, OS memory cap, pickle-free result channel | `tests/execution/`, sandbox cases S01–S18 |
| H4 | Data is changed without a record | Every cleaning step writes a new version; a version is never changed, only deleted by its owner, and a file that was altered on disk is noticed by its SHA-256 and not used | `tests/storage/test_versions.py`, `tests/api/test_datasets.py`, `tests/api/test_deleting.py` |
| H5 | A user or a failing provider exhausts the service | Upload and rate limits, a circuit breaker per model provider, Groq-to-Gemini failover, one deadline per request | Part 5 of the adversarial suite, `tests/llm/test_resilience.py` |

### How an answer is produced

1. **Shortcut** — whole-column questions ("total revenue") are answered by fixed code, no model. The question has to name exactly one column by its whole name; otherwise it goes to the plan.
2. **Typed query plan** — for most questions the model writes a small JSON plan (`select`, `filters`, `group_by`, `order_by`, `limit`), not code. Our validator checks every column and operator, then compiles it to **parameterised DuckDB SQL** with identifiers quoted by us and external file access off. The model's text never becomes SQL.
3. **Double computation** — the same plan is recomputed with pandas by a module that shares no code with the SQL compiler, and checked against invariants (group counts add up to the row count, min ≤ average ≤ max). Only if both agree is the answer labelled **cross-checked**. If they disagree, the answer is withheld.
4. **Guards on the plan** — group columns are always included in grouped results, and a question that says "excluding" / "except" / "without" is never called cross-checked if the plan has no filter. The same holds for a plan that filters by a text no row has, and for a question that names a value of the data which the plan does not use. A date without a time means the whole day. When only the first rows are shown, the answer says so with the true number: *"Showing the first 1,000 of 1,200 rows."*
5. **Python fallback** — questions the plan language cannot express go to model-written pandas code run in the sandbox. Those answers are labelled *"Computed by AI-written pandas code, run in the sandbox"* and are never called cross-checked.

Every calculated spreadsheet answer has a **"How this was computed"** panel with the SQL or code that ran, headed by how it was produced: a validated query plan (DuckDB SQL), AI-written code run in the sandbox, or fixed built-in code with no model. Documents and Join Datasets answers are beta and are not cross-checked; only the row count of a pure join is recounted independently.

### When there is nothing to calculate

- **Describe-the-data questions** ("What is the dataset about?", "describe the data", "what columns are there") show a **dataset profile**: row count and each column's name, type, missing count and sample values, read from the table with no model call. It is not a cross-checked computation. Only a fixed set of English phrasings is recognised.
- **Row counts in query-plan answers** are named `row_count` unless the question names what is being counted. Names chosen by model-written code or SQL are not rewritten.
- **A question that can't be turned into a calculation** gets a short message with two or three suggested questions built from your column names. This covers a bare row count or table dump that wasn't asked for, and a code fallback that fails after the plan language could not express the question. Other wrong substitutes can still get through.

### Which results say "cross-checked"

| Result | Cross-checked label |
|---|---|
| Typed query plan where both computations agree | **Yes** |
| Typed query plan the second computation could not confirm | No: shown as *"NOT cross-checked"* with the reason |
| Shortcut, Python fallback, large-file SQL | No |
| Dataset profile, "couldn't turn that into a calculation" | No |
| Auto-analyze and follow-ups, cleaning, Documents, Join Datasets | No (Auto-analyze marks a finding *verified* when its numbers match a computation, which is a different check) |

---

## Features

### Spreadsheet analysis
- **Upload** CSV, TXT, XLSX and XLS. Multi-sheet workbooks: the real data sheet is picked over dashboard or summary tabs. Files over 50 MB are queried through DuckDB's own CSV engine instead of being loaded into pandas.
- **Import from a source**: a public Google Drive file or folder, or a MySQL or PostgreSQL table (private hosts are refused when the service is hosted).
- **Dataset profile**: rows, columns, numeric columns, blank cells, and a PII report shown before any AI step.
- **Ask a question**: plain English in; a table, number or chart out (see *How an answer is produced*).
- **Auto-analyze**: up to five ranked findings built in four steps — the model plans computations (no numbers), the sandbox computes them, the model writes findings from those results only, and a verifier checks that every number in a finding matches a computed result. Failing findings are dropped and the count is shown. Up to three charts follow, in one neutral colour unless a highlight is explained in the title or a legend; code checks this after the chart is drawn.
- **Grounded follow-up questions**: the model first decides whether a real number is needed, and computes it before answering.
- **PDF report** of findings, charts and follow-ups, generated in the browser.

### Cleaning, with a record of every change
- **Rule-based cleaning**, for every question on a file of up to 50 MB, without asking first (the uploaded file itself stays as it is, and the answer names what is still open): currency symbols, percentages, thousands and lakh separators, dates, upper and lower case variants of one category. Codes such as `00123`, `1E5` and numbers of 16 digits or more stay text. Blank cells are **reported, never invented**.
- **Two readings are not guessed.** A column stays text, and the log says why, when `12,50` or `1,2` could be another number, when `1.200` in a file with semicolons could be 1,200 or 1.2, when it holds several currencies, or when `03/04/2026` can be two days. Single cells that cannot be read are blank with their text in a column beside it.
- **Nothing is removed alone**: exact copies, rows with the same ID and similar rows are reported. A row called *Total* is set aside when its numbers are the sums of the rows above it, or when it is the last row and holds nothing but the label and numbers. A row such as *East Total* or *Total for East* is set aside only when its numbers are the sums of that group. The report counts these rows, and one that looks like a total but does not add up stays and is asked about.
- **Data checks**: impossible negatives, future dates, end-before-start, a percent scale, decimal shifts, swapped values. They report and change nothing. A check that crashes is named.
- **What is still open is said beside every figure**: answers, reports, joins, metrics, dashboards, alerts, explanations and briefs name the open points of the data, in amber when they touch a column that was used. A date that nobody has decided stops every value over time. A saved answer says what was settled since. An outside AI program gets the number of open points and a fixed sentence, and cannot decide any of them.
- **Help of the AI with cleaning** (optional): one press asks once for a layout that is new. It can only mark a choice that is offered anyway, name the role of a column, and point at two values that may mean the same. It cannot write a step, and nothing is ticked. No row is sent; values only from columns with few of them, and never with *Strict*.
- **Fill missing values from evidence in the table only**: a value another column proves (every row of one customer has the same postal code), or an exact formula that holds on every other row (`amount = quantity × unit_price`). Dates and IDs are never filled; text with no evidence stays blank; a median fill happens only on request. Every fill is reported.
- **Scale review**: a few values exactly 1000× the rest of a whole-number column (5000 among 1–20) are flagged, and divided by 1000 only when the user clicks.
- **Audit trail**: every change the cleaners made, filterable in a dashboard and downloadable as CSV.

### Documents (beta)
- Index PDF, DOCX, TXT and Markdown for question answering. Answers cite `(Passage N)` and list the passages, and say so when the document doesn't contain the answer.
- **Indexing runs in the background**: the page shows the stage (reading, splitting, embedding with a count of passages, saving, checking for tables and personal data) and the time so far, and no request stays open. It still ends at 170 s with a plain message. A job that was running when the server stopped is marked *interrupted* at the next start, and the page offers to index the document again.
- **Documents are kept**: each indexed document is recorded for its user with its personal-data report and the tables found in it, and listed under *My datasets*. Opening it later uses its index as it is: nothing is indexed, scanned or asked again. The same file uploaded again by the same user reuses its index (matched by content and file type, not by name), also after a restart; a changed file is a document of its own; another user never reaches either. *Index again* builds a new index and a new report.
- **Figure check**: the model is told to copy figures with their units ("61,300 (USD thousands)", not "$61.3 M"), and code then looks every number in the answer up in the passages it cites. The page says *"Figures found in the cited passages"*, or names the ones that were not. That is all it says: a number can stand in the passage and still belong to something else.
- Ranked key insights from a document, and **tables inside PDFs** are extracted and sent through the same spreadsheet pipeline.

### Join datasets (beta)
- Upload two or more files, give each an alias, and ask one question across them. Answered with real SQL joins in DuckDB inside the sandbox.
- **Join check** under every result, worked out by code: rows in each table and in the result, keys that repeat and multiply rows, rows with no match, empty keys, a total that counts a repeated value more than once, and empty and distinct values per column. When the query has a `LIMIT`, the page says so and gives the real total if it can be counted without reading a very large file again.
- **Chart, takeaway and summary by fixed rules, with no model.** One category and one number gives a bar chart; one date and one number gives a line chart; anything else gives none. The one-line takeaway is computed from the result, and a share of the total is stated only for a sum or a count with every group present. The plain-English summary is read from the SQL by DuckDB's own parser; if any part is not recognised, there is no summary.
- **Use the result**: download all of it as CSV or Excel, or use it as a new dataset, which goes through the same steps as an upload, the personal-data scan included. The whole result is saved with the answer, so it can be downloaded again from the history.
- **Independent recount, for one kind of query only.** A *pure join* (whole tables joined on equal columns; nothing grouped, totalled, filtered, limited, de-duplicated or calculated; no nested query; no file over 50 MB) is joined a second time in pandas, and the row count and one key total are compared: *"Row count matched an independent recount"*, or a mismatch warning. Every other query keeps the BETA label and says why it was not cross-checked.

### Metrics, monitoring and briefs
Code computes every figure here, twice (DuckDB and pandas), and shows none that the two do not agree on. The AI may pick from a list, fill in a form that is checked, or put words around figures it never sees. All of it works without the AI.
- **Regular tables**: say once that a file is the regular data of, for example, your orders, and until which day it is complete. A newer file takes its place. When a column is missing, a type is different or earlier weeks are gone, the new file is *held*, and the old one stays in use until somebody decides.
- **Metrics**: a named calculation such as *Net revenue*: one aggregate, or one divided by another, with filters, a unit and columns to split by. It is written with a form, in your own words, or taken from an answer. Each change makes a new version. When a question names a metric, its saved definition is used, and the answer says which version.
- **Monitor**: watch a metric by day, week or month, with a target and up to three rules: a limit, a change against the period before, or outside of the usual range. A check runs after newer data arrives. Each alert has a sentence made by code, and can be marked as seen or closed with a note. Alerts appear in the app only.
- **Daily sheet** (off until an owner switches it on): reads one shared Google Sheet or Drive file once a day.
- **Why did it change**: shows in which groups the change is, and first whether the data itself looks odd (few rows, repeated rows, blanks). It says where a change is, never what caused it.
- **Forecast**: the best of five simple methods, tried on the past of the metric, with a range. When there is too little data or no method is good enough, it says so and gives none.
- **Dashboards**: up to 5 pages with up to 12 tiles: metrics, saved answers and joins.
- **Weekly brief**: a draft every Monday, or when you ask. A person reads it, may change the text, and approves it. An approved brief never changes. If the data, a definition or the text changed after you opened it, it is not approved. PDF download.
- **Memory**: words that mean a metric, rules that leave rows out of questions, and notes. People write it, never the AI. Each answer says what was used, and the rules can be switched off for one question.
- **Investigate**: ask why a metric changed. Specialists with a fixed job each (data checker, monitor, analyst, forecaster, writer) do at most 8 steps in 120 seconds with at most 3 AI calls. They can only read. The answer is saved in the History.

### Security and operations
- **Sandbox** for model-written code: an AST check refuses `import`, dunder access and dangerous attributes (including names built at runtime); pandas, NumPy, Plotly and DuckDB objects are reached only through attribute-allowlist proxies; the worker runs with a reduced environment (no API keys), an OS-enforced memory cap (Windows Job Object, Unix `RLIMIT_AS`) and a timeout; results come back over a strict JSON/Parquet/NumPy codec, never pickle.
- **Prompt-injection fence**: uploaded text sits between randomly tagged markers, and marker look-alikes in the data are removed, including Unicode disguises (zero-width spaces, full-width letters, soft hyphens).
- **One gate to the AI**: every text for the AI passes one place in the code. The caller must say what the text contains; one that does not say it is refused. The gate masks once more and writes an audit entry with the kinds that were sent, never the text. If the settings of the workspace cannot be read, nothing is sent. Error messages from a calculation no longer quote values from the data.
- **Privacy level**: the owner of a workspace chooses on the page *Privacy*. *Standard* sends what a step needs, masked. *Strict* sends no values from cells and no text of documents, only the masked question, column names, types and counts. *No AI* sends nothing; profiles, rule-based cleaning, checks and saved answers go on working. Three switches: whether the backup provider may be used (at the start not for files with a lot of personal data, never at *Strict*), whether such a file is refused, asked about first (at the start) or allowed, and whether viewers may download. An editor can mark a column as private. Before the first AI step a line says what will be sent, made from the text that is really sent.
- **PII protection**: checksum-validated detection (cards, Aadhaar, PAN, UPI, SSN, email, phone); columns named like personal data are withheld from every prompt by default. Personal values typed in a question are masked by the same rules, and put back only on this computer, in the query that runs.
- **Tamper-evident audit log** in Postgres: entries chained with SHA-256 under one database lock, so several processes can write. It stores no request bodies, prompts or data values, and names a user only by a random id. File names and error texts are kept apart from the chain and can be erased without breaking it. `python -m audit.verify` checks the chain. Each user sees their own entries in plain words under *My activity*.
- **Service page** for administrators (`python -m auth.make_admin`): processes, AI providers, space, the audit chain, totals of 30 days, people with counts, and jobs without file names. It never shows file names, questions, answers, contents or the names of teams. The database itself refuses everybody else. Two things can be changed there: the daily limit of a person, and pausing an account. While it is paused, its requests are refused and its jobs are cancelled; nothing is deleted. The person finds both in *My activity*.
- **Rate limits** per user (and per address for requests without one), upload size caps, and a daily model-call budget.
- **Sign-in with Google or GitHub** (required). The same verified email on both is one account; an unverified one is refused. The cookie is encrypted and holds two random ids. A session ends after 7 days without use, after 30 days in any case, or at sign-out, in the database and not only in the browser. Every request that can change something must come from the app's own pages. The web app signs a token that names the user for every single backend call; the backend checks it on every route.
- **Workspaces**: everybody has a personal workspace that nobody else sees. Anyone can create a team and invite people by email address as viewer (looks), editor (adds and changes) or owner (also members, settings and deleting). Nothing is mailed: the invitation is shown when that person signs in with that verified address, and ends after 14 days. The address of the page names the open workspace, so two tabs can show two. AI calls count for the person who asks.
- **Each user's data apart**: uploads, imports and join results go to `AST 2.0/data/users/<user id>/uploads/` and document indexes to `.../index/`, two files for each document. Nothing expires; it stays until its owner deletes it. Two people with the same file have two copies.
- **My datasets**: every uploaded or imported table is listed with its source, rows, versions and date, and opens again without an upload. Each change that cleaning makes (your decisions on the cleaning page, a fill, a divide by 1000) is saved as a new version, never changed, and deleted only by its owner. Questions, Auto-Analyze, joins, the profile and the audit trail all use the current version, also after a restart. Every spreadsheet answer names the version it was computed from.
- **History**: answers, follow-ups, answers about documents, Auto-Analyze reports and join results are saved as they were shown, with the dataset version or the document's index they were computed from, and open again without a model call. A saved answer keeps its status: cross-checked only if it was, BETA for joins and documents. When the data has changed or the document was indexed again since, the page says so and offers to ask again. Keys, tokens and passwords are taken out before saving. If saving fails, the answer is still shown, with a note.
- **Deleting**: every dataset, document, saved answer, report and join result has a Delete button. The confirmation first lists what goes with it and what stays. Files go too: an upload once nothing else uses it, and a document's text, by building the user's index folder again from the documents that are left. An editor deletes what they added, as long as no colleague has saved an answer, a result or a cleaned version of it. An owner deletes everything. An owner can delete a whole team by typing its name. *Delete my data* on the Account page removes the account with the personal workspace and the teams where nobody else is. For a team with others and no second owner, the page asks who shall take it over, or whether it goes too. What the person added to other teams stays, shown as added by a former member. If the app is stopped halfway, the next start finishes the deletion. What was done stays in the audit log without names, file names or contents, and its chain still verifies.
- **What deleting cannot reach**: text that was already sent to the AI provider, your own backups of the computer or the database, files you downloaded, and places on the disk that were freed but not yet written over. While other files of a regular table are there, the SHA-256 of a deleted one is kept, so that it is recognised if it comes back.
- **Resilience**: a circuit breaker per provider (opens after 3 failures in a row, 60 s cooldown, one trial call), automatic failover from Groq to Gemini, and one time budget per request that caps every model call (120 s, and 300 s for Auto-Analyze). The Groq client's own retries are off; at most two retries on a short outage are ours, and none starts that could not finish inside the request's time. The backup call gets one short retry on a 502/503/504 or a 429 that asks for a brief wait, never more. When both fail, every feature shows one plain sentence that names the real cause for each provider (a used-up daily quota, a per-minute limit, a busy model) and never raw HTTP text. Every model-backed endpoint marks an answer from the second provider with `llmFallbackUsed`, and the web app shows "Answered by the backup model, so this may be slower or less detailed". Backup calls count against the daily cap like any other.

---

## Architecture

```mermaid
flowchart LR
    UI[Next.js app<br/>sign-in, tabs, ShowWork] -->|X-Service-Secret| API[FastAPI api.py]
    API --> ING[ingestion<br/>readers, connectors, PDF tables]
    API --> CLN[data_cleaning<br/>rules, questions, checks, audit trail]
    API --> ANA[analysis<br/>shortcuts, query plan, verify, auto-analyze, joins]
    API --> RAG[rag<br/>passage search in files, cited answers]
    PG -->|waiting jobs| WRK[jobs.worker<br/>indexing, Auto-Analyze,<br/>cleaning of large files]
    WRK --> RAG
    ANA --> EXE[execution<br/>sandbox, limits, codec]
    CLN --> EXE
    ANA --> LLM[llm<br/>Groq, Gemini fallback, breaker, deadline]
    CLN --> LLM
    RAG --> LLM
    ANA --> STO[storage<br/>caches, each user's files, dataset versions, saved answers]
    STO --> PG[(PostgreSQL)]
```

### Backend packages (`AST 2.0/`)

| Package | Job |
|---|---|
| `api.py` | HTTP routes, shared-secret check, error scrubbing |
| `ingestion/` | File readers, encoding detection, Google Drive and MySQL connectors, PDF table extraction |
| `data_cleaning/` | Rule-based cleaning, its questions and the one AI call about them, data checks, fill and scale services, audit trail |
| `analysis/` | Question answering: shortcuts, typed query plan, independent verifier, auto-analyze, multi-table joins, profiler |
| `metrics/` | Periods, metric definitions, values computed twice, parts of a change, the usual range, forecasts, the catalogue, memory in questions |
| `monitoring/` | Newer files of a regular table, rules and alerts, the daily sheet, "why did it change", and the sentences for figures |
| `briefs/` | The facts and the text of a weekly brief |
| `agents/` | Specialists with a fixed job: a metric from words, sentences without figures, an investigation |
| `execution/` | Sandbox: AST guard, proxies, subprocess limits, result codec |
| `llm/` | Model calls, caching, daily budget, fallback provider, circuit breaker, request deadline |
| `rag/` | Document indexing and cited answers |
| `security/` | Rate limiter, PII redaction, prompt-injection fence |
| `storage/` | Each user's files, datasets and their versions, caches per user, accounts database |
| `audit/` | Hash-chained audit log and the change ledger |
| `auth/` | Accounts, linked sign-ins, sessions and the signed user token |
| `jobs/` | The worker, a second program that takes long work from the queue: indexing, Auto-Analyze, the cleaning of large files, checks of regular tables, the daily sheet, briefs and investigations. It also holds the clock for work that comes back by itself |
| `start.py` | Starts the backend and one worker together |
| `outside/` | What an AI program outside of the app may ask for, and the one place that decides what may leave |
| `erasure/` | Deleting one item or a whole account, what goes with it in words, and finishing after a stop |
| `evaluation/` | Eval harness, eval gate, cleaning benchmark — measures the rest, imported by nothing |
| `loadtest/` | The load test: many people at once, with a stand-in for the AI. Not part of the app |
| `tests/` | One folder per package, plus `tests/architecture/` |

**Dependency rules are tested.** `tests/architecture/test_package_boundaries.py` reads every import (including ones inside functions) and fails on any package dependency not in its map, on any stale map entry, and on any new cycle. Leaf packages (`llm`, `storage`) import nothing else; `audit` uses only `storage`; `security` and `execution` use only `audit`. One cycle is accepted and documented: `ingestion` ↔ `data_cleaning` (the file reader applies the cleaning package's missing-value rules).

### Frontend (`AST NextJS/`)
- `components/Workspace.tsx` — three tabs: Spreadsheet Analysis, Documents, Join Datasets. `app/(app)/` — the pages for a signed-in user. `app/signin/` — the signed-out landing page with the sign-in card (`components/landing/`, `components/SignInPanel.tsx`).
- `app/api/*` — one route per backend endpoint; each asks who is signed in (`requireUser()`) and calls the Python service for that user. Uploads are streamed, never buffered.
- `components/` — query panel, result display, `ShowWork` ("How this was computed"), auto-analyze report, cleaning and audit dashboards, document Q&A.
- `lib/` — Python client, PDF report. `lib/auth/` — sign-in: settings, Auth.js options, cookie, Origin and redirect rules, calls made for a user.

---

## Getting started (Windows)

The steps below set up a new machine, in order. All commands are PowerShell.

You need Python 3.11 or newer, Node.js 18.18 or newer, PostgreSQL (tested with version 18) and a free [Groq API key](https://console.groq.com). A Gemini API key (a second provider) is optional.

### 1. Install the two apps

Backend, from the project folder:

```powershell
cd "AST 2.0"
```

```powershell
python -m venv astfs
```

```powershell
.\astfs\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
Copy-Item .env.example .env
```

Web app, from the project folder:

```powershell
cd "AST NextJS"
```

```powershell
npm.cmd install
```

```powershell
Copy-Item .env.example .env.local
```

(`npm.cmd` rather than `npm`: PowerShell may refuse to run the `npm` script.) Copy the two env files only on a new machine; copying again overwrites your values.

### 2. Create the database and its two roles

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -h localhost
```

It asks for your `postgres` password. Then, one line at a time (`\password` asks without showing or saving the password):

```sql
CREATE ROLE ast_owner LOGIN;
\password ast_owner
CREATE ROLE ast_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
\password ast_app
CREATE DATABASE analyst_assistant OWNER ast_owner ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE analyst_assistant FROM PUBLIC;
GRANT CONNECT ON DATABASE analyst_assistant TO ast_app;
\q
```

Use letters and digits in the `ast_app` password, or percent-encode other characters where it goes into a URL.

### 3. Run the migrations

*When you update an app that is in use:* stop it first. After migration `0010`, documents that were being indexed or were interrupted are put into the queue, and are indexed when the worker first runs. Migration `0011` changes how the worker takes its jobs, so the app and a worker that you started by itself must both be stopped before it. The numbers go from `0023` to `0030`: nothing is missing. After migration `0041`, datasets that were made from a join before it give no figures to AI programs outside of the app, because it is not known any more whether they are about people.

*If you used the app when it still kept document indexes in Chroma:* stop the app and make a copy of `AST 2.0\data` first. After migration `0009`, the next start copies each index into files of its own, without computing it again. It compares passages and vectors, and only then removes the old `chroma` folder of that user. Documents can be used meanwhile. If one cannot be copied, the folder stays, the backend log says `[index] document <id>: ...`, and the page offers to index that document again. When the log says *Chroma is not needed any more* (or no `chroma` folder is left under `data\users`), `chromadb` can be taken out of `requirements.txt` and uninstalled. An earlier version of the app cannot read the new files.


From the `AST 2.0` folder. It asks for the `ast_owner` password, which is not stored. Run it again after every update of the app.

```powershell
.\astfs\Scripts\python.exe -m storage.migrate
```

### 4. Register the two sign-in apps

Both are free.

**Google**
1. At `console.cloud.google.com`, create a project, open **Google Auth Platform** and *Get started*. Audience **External**.
2. Leave the publishing status on **Testing** and add your Google address under *Audience, Test users*.
3. *Clients, Create client, Web application*. Add this **Authorized redirect URI** exactly: `http://localhost:3000/api/auth/callback/google`
4. Copy the client id and secret at once.

**GitHub**
1. *Settings, Developer settings, OAuth Apps, New OAuth app* (not "GitHub Apps").
2. Homepage URL `http://localhost:3000`. Authorization callback URL, exactly: `http://localhost:3000/api/auth/callback/github`
3. Register, then *Generate a new client secret* and copy it.

### 5. Fill in the two env files

Make each secret with this command, run once per secret:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

`AST 2.0\.env`:

```ini
GROQ_API_KEY=<your Groq key>
PYTHON_SERVICE_SECRET=<secret 1>
AUTH_ASSERTION_SECRET=<secret 2>
ALLOWED_EMAILS=<your email address at Google or GitHub>
AST_DATABASE_URL=postgresql://ast_app:<password of ast_app>@localhost:5432/analyst_assistant
```

`AST NextJS\.env.local`:

```ini
PYTHON_SERVICE_URL=http://127.0.0.1:8000
PYTHON_SERVICE_SECRET=<secret 1>
AUTH_ASSERTION_SECRET=<secret 2>
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=<secret 3>
GOOGLE_CLIENT_ID=<from Google>
GOOGLE_CLIENT_SECRET=<from Google>
GITHUB_CLIENT_ID=<from GitHub>
GITHUB_CLIENT_SECRET=<from GitHub>
```

### 6. Start both

Backend and worker together, in a PowerShell window in `AST 2.0`:

```powershell
.\astfs\Scripts\python.exe -m start
```

This starts three processes: two backends, which share port 8000, and the **worker**, which indexes documents and runs Auto-Analyze and the cleaning of large files. Ctrl+C ends all of them. If one stops by itself, the others go on and it is started again. With less than 8 GB of memory free, start one backend instead of two:

```powershell
.\astfs\Scripts\python.exe -m start --backends 1
```

While you change the backend's code, add `--reload`. It starts one backend. The worker does not reload, so restart after a change to that work:

```powershell
.\astfs\Scripts\python.exe -m start --reload
```

To run them apart, use one window for each (this way there is one backend). Without a worker, indexing, Auto-Analyze and the cleaning of large files wait in the queue, and the page says that the program is not running. Everything else works.

A worker does one document and up to two long jobs at the same time, so a long analysis does not hold up anybody's documents. After a crash, indexing starts again by itself. Auto-Analyze does not, because it calls the AI: it is marked as interrupted, and the page has a **Run again** button.

```powershell
.\astfs\Scripts\python.exe -m uvicorn api:app --port 8000
```
```powershell
.\astfs\Scripts\python.exe -m jobs.worker
```

**Memory.** The worker takes about 0.6 GB at first, 1.6 GB once the model for document search is loaded, and up to 1.9 GB while it indexes (measured with 500 passages; a large PDF may need more). With two analyses of a table with 150,000 rows at the same time it took up to 2.2 GB, and their calculations, which run in processes of their own, 0.6 GB each: 3.2 GB in all. Each backend takes about 0.6 GB at first and 1.6 GB with the same model, which it needs for questions about documents. Two backends and a worker together need about 5 GB.

Web app, in a second window in `AST NextJS`:

```powershell
npm.cmd run dev
```

Open `http://localhost:3000`. The web app listens on this name only: other computers and phones in the same network cannot open it, and `http://127.0.0.1:3000` does not answer either. [docs/manual-checklist.md](docs/manual-checklist.md) is a short session that checks a new set-up.

> **Warning:** this app is meant to run on your own machine. Only the addresses in `ALLOWED_EMAILS` in `AST 2.0\.env` can sign in; while it is empty, nobody can. With `*`, anyone with a Google or GitHub account who can open the app can sign in. Do not put it on the internet as it is.

**What is stored.** The files and every version of your datasets are in `AST 2.0\data`, their records in the accounts database. A backup needs both.

## Outside AI programs

An AI program on this computer, such as Claude Desktop or Claude Code, can ask this app for file names, columns, saved answers, calculated summaries and passages of documents. It is off until an owner of the workspace turns it on. What it gets goes on to that program's provider.

The connection is a small program of its own in `AST outside`. It holds no rules: every check is in the backend. It has its own Python environment, so nothing of it gets into the app's. Install it once, in PowerShell from the project folder:

```powershell
cd "AST outside"
```
```powershell
python -m venv venv
```
```powershell
.\venv\Scripts\python.exe -m pip install --require-hashes --only-binary :all: -r requirements.txt
```

`python` must be 3.11 or newer, 64 bit. Each package has a fixed version and the hash of its file; pip refuses anything else.

Then:

1. **Privacy**, *AI programs outside of this app*: choose *Figures*, or *Figures and text* to allow passages of documents too.
2. **Account**, *AI programs with access*: make an access token. The page then shows the finished settings for Claude Desktop and the finished command for Claude Code. They are shown only this once.
3. Claude Desktop: Settings, Developer, Edit Config. Paste, save, quit Claude Desktop completely and start it again. Claude Code: run the command in PowerShell. `claude mcp list` shows whether it is connected.

To end it, press **End access** on the Account page. To take it out of the programs, delete the entry `ai-data-assistant` in the settings of Claude Desktop, or run:

```powershell
claude mcp remove --scope user ai-data-assistant
```

It gets nothing of metrics, alerts, briefs, dashboards, investigations or the memory. Once a workspace has one of them, saved answers are listed without their titles and figures, because these can hold such names.

Of the files about people in one regular table, only the first one that was asked for figures gives any, also after it was deleted. Two of them could be compared, and the difference can be a single person. The same counts for a dataset made from a join with a file about people: it gives no figures.

If it does not work: the app must be running. Claude Desktop writes what went wrong to `%APPDATA%\Claude\logs`.

> **Be careful with files from others.** A file can hold text that gives the AI orders. This app marks such text and lets no program change anything, but it does not control what the AI program does with its other tools. Do not connect one that can send messages or change files without asking you.

## Owner commands

Run from the `AST 2.0` folder. Those that use a database ask for the password on the screen; it is not stored or logged, and `.env` is not read.

Let one account see the service's totals (never anyone's data); `--remove` takes it back:

```powershell
.\astfs\Scripts\python.exe -m auth.make_admin you@example.com
```

Set how many AI calls one account may make a day, here or on the page *Service* (`0` for none, the word `default` for the usual limit):

```powershell
.\astfs\Scripts\python.exe -m auth.set_limit you@example.com 20
```

Check that no audit entry was changed or removed:

```powershell
.\astfs\Scripts\python.exe -m audit.verify
```

It prints the last hash. Give that hash to the next check with `--expect` to notice entries cut off the end.

### Clean up data from before accounts

Older versions of the app kept uploads in the system temp folder, a document index in `chroma_data`, and datasets in the database that `DATABASE_URL` named. Nothing reads them now, nor `logs\chart_redos.json`. This lists what is left, with counts and sizes, and changes nothing:

```powershell
.\astfs\Scripts\python.exe -m storage.clean_old_data
```

To include the old database tables, give the name of that database (the last part of your old `DATABASE_URL`) and, if it is not `postgres`, the role that owns the tables with `--old-user`:

```powershell
.\astfs\Scripts\python.exe -m storage.clean_old_data --old-database <old database name>
```

To remove what is listed, add `--delete` and type `DELETE` when asked. It cannot be undone:

```powershell
.\astfs\Scripts\python.exe -m storage.clean_old_data --old-database <old database name> --delete
```

It never touches `AST 2.0\data` or the accounts database, and no option can point it at another folder. It only counts the document indexes in there: the files in use, and old Chroma folders the app has not copied yet. If you had set `LOCAL_UPLOAD_DIR` to a folder of your own, remove that folder yourself.

The old audit files in `logs\` are **kept**: the first entry of the new audit chain records their SHA-256. `--include-audit-logs` lists them and, with `--delete`, removes them. `audit.verify` then still passes and says of each file that it is *not there any more*; the recorded hash stays, but there is nothing left to compare it with.

---

## Configuration

All settings are environment variables in `AST 2.0\.env` (see `.env.example`).

| Variable | Default | Effect |
|---|---|---|
| `GROQ_API_KEY` | — | Primary model provider (required) |
| `GROQ_CODE_MODEL` / `GROQ_CHAT_MODEL` | `openai/gpt-oss-20b` / `openai/gpt-oss-120b` | Models for code/plans and for prose |
| `PYTHON_SERVICE_SECRET` | — | Shared secret with the web app (required) |
| `AUTH_ASSERTION_SECRET` | — | Signs the token that says which user a request is for; the same value in the web app (required) |
| `GEMINI_API_KEY` | unset | Turns on Gemini as the second provider |
| `GEMINI_MODEL`, `GEMINI_CODE_MODEL`, `GEMINI_CHAT_MODEL` | `gemini-3.8-flash` | Gemini model overrides |
| `GEMINI_REASONING_EFFORT` | `low` | Keeps hidden thinking from crowding out the answer |
| `FALLBACK_LLM_BASE_URL`, `FALLBACK_LLM_API_KEY`, `FALLBACK_CODE_MODEL`, `FALLBACK_CHAT_MODEL` | unset | Any OpenAI-compatible second provider; wins over the Gemini preset |
| `LLM_BREAKER_FAILURES` / `LLM_BREAKER_COOLDOWN_S` | 3 / 60 | Circuit breaker |
| `REQUEST_DEADLINE_S` | 120 | Time budget per request across all model calls |
| `AUTO_ANALYZE_DEADLINE_S` | 300 | Time budget for the request that makes several model calls in a row |
| `FALLBACK_TIMEOUT_S` | 60 | Longest one backup-provider call may take (always cut down to what the request has left) |
| `LLM_DAILY_CALL_LIMIT` | 400 | Model calls per day of all users (both providers together) before refusing |
| `LLM_MODEL_DAILY_LIMIT` | 90 | Calls per day to each of the two main models, counted by itself because the provider limits each one by itself; 0 = no limit. Set it to a little under the number on the limits page of your Groq account |
| `LLM_USER_DAILY_LIMIT` | 100 | Model calls per day of each user; 0 = no limit. For one account: `python -m auth.set_limit <email> <number>` |
| `AST_QUERY_PLAN` | 1 | `0` turns off the typed-plan route |
| `ALLOWED_EMAILS` | unset | The email addresses that may sign in, separated by commas. Unset or empty: nobody can sign in. `*`: everybody with a Google or GitHub account who can open the web app. The backend warns about both at the start |
| `AST_DATABASE_URL` | — | The accounts database, with the role `ast_app` (required) |
| `MAX_UPLOAD_MB` | 200 | Upload size cap |
| `AST_DATA_DIR` | `AST 2.0/data` | Every user's files and document indexes. A backup needs this folder and the accounts database |
| `RATE_LIMIT_ENABLED` / `RATE_LIMIT_MULTIPLIER` | 1 / 1 | Rate limiting on/off; scale all limits |
| `TRUSTED_PROXY_HOPS` | 0 locally, 1 hosted | Proxies to trust for `X-Forwarded-For` |
| `CACHE_ENABLED` / `CACHE_TTL_SECONDS` | 1 / 1800 | Caches on/off; entry lifetime |
| `CACHE_FRAME_MB` / `CACHE_RESULT_MB` | 96 / 16 | Cache memory budgets |
| `PII_WITHHOLD_PERSONAL_COLUMNS` | 1 | `0` sends personal-named columns to the model (not recommended) |
| `PII_USE_NER` | off | `1` enables the optional spaCy name detector |
| `AUDIT_LOG_PATH` | not set | A file for audit entries when there is no accounts database (tests). The old `logs/audit.jsonl` is kept as it was |
| `AUDIT_LOG_CODE` / `AUDIT_LOG_STDOUT` / `AUDIT_LOG_DISABLED` | off | Also log executed code / echo to stdout / turn off |
| `GOOGLE_API_KEY` | unset | Lists Drive folders through the official API |
| `DRIVE_FOLDER_MAX_FILES` / `DRIVE_IMPORT_BUDGET_S` | 12 / 90 | Drive folder import limits |
| `MYSQL_IMPORT_MAX_ROWS` / `CONNECTOR_TIMEOUT_S` | 200000 / 30 | MySQL import limits |
| `ALLOW_PRIVATE_DB_HOSTS` | auto | Allow private/loopback database hosts (off when hosted) |
| `APP_ENV` | — | `production` applies hosted-mode rules |
| `SANDBOX_LOCAL_FAST_MODE` | off | Skips the sandbox subprocess. **Local debugging only**; prints a warning |

Web app (`AST NextJS\.env.local`): `PYTHON_SERVICE_URL`, `PYTHON_SERVICE_SECRET`, `NEXTAUTH_URL`, `NEXTAUTH_SECRET`, `AUTH_ASSERTION_SECRET` (the same value as in the backend), `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`. Without them the app stays closed and says that sign-in is not set up.

---

## Testing and evaluation

From the `AST 2.0` folder, in PowerShell (the whole suite takes several minutes):

```powershell
.\astfs\Scripts\python.exe run_tests.py
```

That runs all 221 test modules, offline. Words after it run only the modules whose name contains them:

```powershell
.\astfs\Scripts\python.exe run_tests.py storage llm
```

```powershell
.\astfs\Scripts\python.exe -m tests.security.test_adversarial_suite
```

The release gate replays recorded model answers:

```powershell
.\astfs\Scripts\python.exe -m evaluation.eval_gate
```

The web app is type-checked and built from `AST NextJS` (stop `npm.cmd run dev` before building):

```powershell
npx.cmd tsc --noEmit
```

```powershell
npm.cmd run build
```

- **Offline by design.** `run_tests.py` removes fallback-provider keys from every test's environment, and `tests/llm/test_offline_suite.py` fails if a test could reach a real provider.
- **Never on real data.** Importing the `tests` package points the audit log, counters and the folder with every user's files and indexes into a temporary folder, ignores `.env`, and fails any test that opens a real file. `run_tests.py` also compares the real folders before and after. Everything a test puts in the temporary folder is removed when it has ended, also after a failure or a kill, and the run fails if something is left.
- **One user, another user.** `tests/api/test_route_coverage.py` fails when a route does not ask who is calling. `tests/api/test_user_isolation.py` sends one user's ids as another user to every route that takes one. `tests/api/test_roles.py` calls every route as owner, editor, viewer, former member and stranger, and asks the database the same with the app's own checks left out.
- **The signed-out page.** `tests/web/test_sign_in_page.py` renders it from the real TypeScript (no server): both buttons, the toggle, every notice, and the claims it may make.
- **Sign-in, end to end.** `tests/web/test_sign_in.py` builds the web app in a temporary folder and runs it on port 3100 with the backend on 8100, against a local stand-in for Google and GitHub. Both ports must be free.
- **Throwaway PostgreSQL.** The database tests start their own server from `C:\Program Files\PostgreSQL\18\bin` (or the folder in `AST_PG_BIN`) in a temporary folder, on 127.0.0.1 and a free port, with no password, and delete it afterwards. Your own server is not involved. Without those programs the tests are reported as SKIPPED, never as passed.
- **Golden test.** `tests/data_cleaning/test_na_policy_golden.py` freezes the cleaned output of every eval file; its hashes are for pandas 3.0.5 (it skips on other versions).
- **Old data.** `tests/storage/test_clean_old_data.py` runs the clean-up command on a pretend computer and a throwaway database.
- **Saved answers.** `tests/api/test_history.py` saves every kind of answer, reopens them in a second process whose model must not be asked, makes saving fail, and looks for planted secrets in everything that was stored.
- **Documents after a restart.** `tests/api/test_documents.py` kills a process while it indexes, starts a new one, and checks that the job waits for a worker and says *interrupted* after the second time, that every document is listed and answers from its kept index, and that saved document answers reopen without a model call.
- **Outside AI programs.** `tests/api/test_outside_reading.py` looks for planted names in everything an outside program can get. `tests/outside/test_bridge.py` plays such a program with the package's own client. It uses port 8100 and needs the environment in `AST outside/venv`; without it the test is reported as SKIPPED.
- **Long jobs.** `tests/jobs/test_dataset_jobs.py` compares Auto-Analyze in a real worker with the same work in a request. `tests/jobs/test_long_jobs.py` kills the worker, cancels and deletes in the middle, and counts every AI call of a stand-in model.
- **Datasets after a restart.** `tests/api/test_datasets.py` cleans a dataset, starts a second process with nothing in memory, and compares everything the pages show.

### Eval gate (release check)

`python -m evaluation.eval_gate` replays recorded model responses (`eval_data/gate/cassettes/`) for 56 questions with hand-computed answers, so it runs offline and gives the same result every time. Each answer is scored as verified-correct, verified-wrong, unverified-correct, unverified-wrong, abstained or failed. The gate **fails on any verified-wrong answer**, on fewer correct answers than `baseline.json`, on a prompt change that misses the recordings, or on a changed question set.

Four more suites in `eval_data/gate/hard/` hold 20 questions with traps: more than 1,000 groups, times of day, a value that is not in the data, subtotals, `1.200`, column names that are nearly equal. Their replies are written by hand and often wrong on purpose, because they test what the app does with a bad plan and not how good the model is. `--record` leaves them alone; `build_hard.py` in that folder makes them again.

| Exit code | Meaning |
|---|---|
| 0 | Pass |
| 1 | Gate failed |
| 2 | Not recorded yet / bad config |
| 3 | Recording incomplete |
| 4 | Recorded run contains a verified-wrong answer |

Re-record (needs `GROQ_API_KEY`): `.\astfs\Scripts\python.exe -m evaluation.eval_gate --record`.

Its first run found **8 of 56 answers wrong but labelled cross-checked** — both engines had correctly computed a plan for the wrong question. Root-cause fixes (group labels always included, a rule that routes wide tables to the Python path, the dropped-condition guard) brought it to **56 of 56 correct, 0 verified-wrong** (36 cross-checked, 20 correct but unverified).

### Other evaluations

These call the real model, except the cleaning benchmark's `stage0` adapter. Run them from `AST 2.0`.

```powershell
.\astfs\Scripts\python.exe -m evaluation.eval_harness --init-template mydata.csv
```

```powershell
.\astfs\Scripts\python.exe -m evaluation.eval_harness --dataset mydata.csv --questions questions.csv --repeat 3
```

| Command (after `.\astfs\Scripts\python.exe -m`) | Measures |
|---|---|
| `evaluation.eval_heldout` | held-out accuracy on three messy files (47 questions) |
| `evaluation.eval_insights` | Auto-Analyze: findings dropped by the verifier, independent re-check |
| `evaluation.eval_rag` | documents: cites a passage, grounded, refuses unanswerables |
| `evaluation.eval_joins` | join accuracy, with fan-out and orphan traps |
| `evaluation.clean_score --adapter stage0` | cleaning benchmark |

`eval_data/sample_*.csv` is the dev set (tuned against; catches regressions only). `eval_data/heldout/` is the held-out set; its answers are computed from the clean data before it is corrupted (`.\astfs\Scripts\python.exe -m eval_data.heldout.build_heldout`).

### Load test

It shows how the app behaves when up to 40 people use it at once. It starts its own copy of the app on port 8100 with a throwaway database, a temporary folder and a stand-in for the AI, so it uses none of your AI calls and none of your data. A connection that would leave this computer is refused and makes the run fail. The results are in [docs/load-test-results.md](docs/load-test-results.md).

Locust, the program that plays the people, gets an environment of its own. Once, from `AST 2.0`:

```powershell
python -m venv loadenv
```

```powershell
python -m pip --python loadenv install -r requirements-load.txt
```

Then all runs, about 45 minutes, or a short one:

```powershell
.\astfs\Scripts\python.exe -m loadtest.run --locust .\loadenv\Scripts\locust.exe
```

```powershell
.\astfs\Scripts\python.exe -m loadtest.run --locust .\loadenv\Scripts\locust.exe --only people-10 --minutes 1
```

---

## API

All routes are `POST` unless noted, take JSON, and require the `X-Service-Secret` header and, except `/health` and `/auth/sign-in`, an `X-User-Assertion`: a signed token that names the user and the session, for one path and 60 seconds. Another header, `X-Workspace`, says which workspace is open (none: the personal one); it is only a wish, and the database looks up the role. Files are referenced by the `local://…` id returned from `/upload`, which means something only to the user who uploaded them. `/admin/stats` also needs an administrator, named on the machine with `python -m auth.make_admin <email>`. There is no `/docs` or `/openapi.json`.

| Route | Purpose |
|---|---|
| `/upload` | Stream a file in; returns its id |
| `/connect/google-drive`, `/connect/mysql`, `/connect/postgres` | Import from Google Drive, MySQL or PostgreSQL |
| `/profile`, `/pii/scan` | Dataset profile and PII report |
| `GET /datasets`, `GET` and `PATCH /datasets/{id}`, `/datasets/{id}/open` | My datasets: list and search, one with its versions, rename, open without an upload |
| `GET /history`, `GET /history/{id}`, `GET /results`, `GET /results/{id}` | Saved answers: list with filter, search and pages, and one as it was shown |
| `GET /documents`, `GET /documents/{id}`, `POST /documents/{id}/open` | The user's documents: list with search, one with its kept report and tables, and opening its index without indexing again |
| `DELETE /datasets/{id}`, `/documents/{id}`, `/history/{id}`, `/results/{id}` | Delete one item for good; `GET .../deletion` says first what goes with it and what stays |
| `GET /me/deletion`, `POST /me/delete` | What the account holds, counted; delete the account with everything in it |
| `GET` and `POST /workspaces`, `/invitations/answer` | The person's workspaces and invitations, a new team, accept or decline |
| `GET /workspace`, `/workspace/rename`, `/workspace/invite`, `/workspace/withdraw`, `/workspace/role`, `/workspace/remove` | The open team: members and invitations, and changing them. Leaving is removing oneself |
| `GET /workspace/deletion`, `POST /workspace/delete` | What goes with a team; delete it, for an owner who types its name |
| `GET` and `POST /privacy`, `/privacy/preview`, `/privacy/column`, `/privacy/allow` | The privacy settings of the workspace; what a step would send; mark a column as private; allow the AI for one file with a lot of personal data |
| `POST /privacy/outside`, `GET` and `POST /outside-tokens`, `POST /outside-tokens/end` | The owner's switch for AI programs outside of the app; list, make and end the access tokens for them |
| `POST /outside/list-data`, `/outside/describe-dataset`, `/outside/calculate`, `/outside/search-document`, `/outside/list-answers`, `/outside/get-answer` | For AI programs outside of the app, with an access token only: files, columns, a calculated summary, passages of one document and saved answers |
| `/analyze` | Answer a question (shortcut → plan → Python fallback) |
| `/auto-analyze/start` | Puts Auto-Analyze into the queue; the answer is an id |
| `/jobs/status`, `/jobs/cancel`, `/jobs/latest` | How such a job is going and what it answered; cancel it; what runs or was finished for one dataset |
| `GET` and `POST /feeds`, `/feeds/offer`, `/feeds/{id}/files`, `/feeds/{id}/leave-out`, `/feeds/{id}/daily`, `GET /feeds/{id}/columns` | Regular tables: list and make, offer a new file to them, take or leave out a file, the daily sheet, columns for the form |
| `GET` and `POST /metrics`, `/metrics/preview`, `/metrics/from-words`, `/metrics/suggestions`, `/metrics/from-answer` | Metrics: list and define, try one, write one from words, suggestions, from a saved answer |
| `GET /metrics/{id}/why`, `GET /metrics/{id}/forecast`, `/metrics/{id}/explain`, `/metrics/investigate` | Where a change is, a forecast, save the explanation, queue an investigation |
| `GET` and `POST /kpis`, `GET /alerts`, `PATCH /alerts/{id}`, `GET /schedules` | Watched figures, alerts and what was done about them, what runs by itself |
| `GET` and `POST /dashboards`, `/dashboards/{id}/pin`, `/dashboards/{id}/unpin` | Dashboards and their tiles |
| `GET` and `POST /briefs`, `/briefs/schedule`, `/briefs/{id}/write`, `/briefs/{id}/decide`, `/briefs/{id}/again` | Weekly briefs: list and make, the schedule, a short text by the AI, approve or reject, a new draft |
| `GET` and `POST /memory`, `/memory/preview` | What the workspace remembers, and how many rows a rule would leave out |
| `GET`, `PATCH` and `DELETE` of `/feeds/{id}`, `/metrics/{id}`, `/kpis/{id}`, `/dashboards/{id}`, `/briefs/{id}`, `/memory/{id}`, and `GET .../deletion` | One item: read, change, delete, and what goes with it |
| `/auto-analyze`, `/auto-analyze/chart`, `/auto-analyze/follow-up` | Verified findings and charts; grounded follow-ups |
| `/clean`, `/clean/fill`, `/clean/scale` | Rule cleaning, exact fills, scale review |
| `/datasets/{id}/cleaning/help` | The one AI call about the open questions of a new layout |
| `/data-checks` | Value checks (negatives, dates, encoding) |
| `/clean/audit`, `/clean/audit/csv`, `/clean/duplicates` | Audit trail, its CSV, remove-duplicates choice |
| `/multi-table/query` | Question across several aliased datasets |
| `/multi-table/result` | A join result as CSV, Excel or a new dataset |
| `/rag/index/start`, `/rag/index/status` | Start indexing a document in the background; its stage, time and result |
| `/rag/index`, `/rag/query`, `/rag/insights` | Document indexing in one request, cited Q&A, key insights |
| `/auth/sign-in`, `/auth/sign-out`, `GET /me` | Accounts: sign-in report, sign-out, who is signed in. They also need a signed `X-User-Assertion` |
| `GET /health` | Liveness |
| `GET /my-activity` | The signed-in user's own audit entries in plain words, with search and pages |
| `GET /admin/service`, `/admin/people`, `/admin/jobs` | The Service page: totals, people with counts, jobs. Administrators only |
| `/admin/limit`, `/admin/pause` | Change a person's daily limit; pause or resume an account. Administrators only |
| `GET /admin/stats` | Cache hit rates, limiter counters, audit-chain status, circuit breakers, model calls today and how many the backup answered or failed |

---

## Known limitations

- **"Cross-checked" proves the arithmetic, not the understanding.** If the model writes a plan for a different question, both engines agree on the wrong question. The eval gate measures how often; the guards cover known patterns only. A sum in place of an average, or the wrong one of two columns, is not noticed.
- **The Python fallback can answer a question the data can't support.** Asked for a "profit margin" on data with no cost column, it may invent a definition. Such answers are never labelled cross-checked, but they are not refused either.
- **Fewer checks on two ways.** Files over 50 MB and answers by AI-written code have no check for values that are not in the data, and a date there may mean its first moment only.
- **Subtotals are found by the word *total***. Rows such as *East Average* or *East Count* are counted as data.
- **`1.200` in a file with tabs or bars between the columns is read as 1.2**, unless another column shows a decimal comma.
- **A filter of a metric on a value that no row has is named only before saving**, not when the value disappears from newer data.
- **The test set is the tuning set.** 76 of 76 shows the fixes hold on those questions; it is not an accuracy estimate for new questions.
- **36% of the recorded gate answers are unverified** (Python route or shortcut): correct on this set, but without a second computation.
- **A private column stays private in newer data of the same regular table.** That a column is *not* private counts for one file only.
- **Not every name or kind of personal data is recognised.** *Strict*, private columns and *No AI* send less, but only *No AI* sends nothing. What was already sent cannot be taken back.
- **Deleting has limits**: see "What deleting cannot reach" above. A file that another program holds open is removed as soon as it is closed.
- **Taking secrets out of saved answers goes by shape** (known key formats, `password=...`, addresses with a login). A secret that looks like an ordinary word is saved as typed. The whole table of a join is your own data and is not searched.
- **A metric is as good as its definition and its data.** Both computations can agree on a wrong definition, or on a file that is wrong but looks normal.
- **"Why did it change" shows where, not why.** A cause outside of the table is not in it.
- **Metrics need a file of up to 50 MB** with a date column. There are calendar months and weeks from Monday only.
- **Memory rules count for questions about one table only**, not for metric pages, alerts, briefs, joins, Auto-Analyze, documents or very large files. The answer says so where a metric or a large file is concerned.
- **Alerts and briefs are made only while the worker runs.** After a pause only the latest brief is made. Nothing is mailed.
- **The daily sheet must be shared with "anyone with the link"**, so anybody with the link can read it. Every changed file is kept as a dataset until you delete it.
- **The sandbox is a hardened process, not a container or VM.**
- **`SANDBOX_LOCAL_FAST_MODE` is a developer setting that turns off sandbox isolation**; the headings still say "sandbox" when it is on.
- **Prompt injection is reduced, not solved**; a model that obeys injected text still cannot get past the validator or the sandbox.
- **Several backends run on one computer only.** They share the files in `AST 2.0/data` and the port. The caches and the state of the breaker are kept by each process for itself, and `/admin/stats` shows those of the process that answers.
- **A backend that hangs is not replaced**, only one that stops. The other one goes on answering.
- **Cancelling does not cut off an AI call that is already on its way.** The job stops before the next one, and the call that was made stays counted.
- **A database administrator can still change history**: versions are fixed for the app and for the owner of the tables, but whoever administers PostgreSQL can drop the triggers.
- **The second provider is a different model**; the eval gate measured the primary model only.
- **Scanned PDFs** need OCR, which isn't implemented.

## License

Available for portfolio and educational reference.
