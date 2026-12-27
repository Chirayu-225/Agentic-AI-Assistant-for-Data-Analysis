# Design notes: login and persistence

Status: approved, with the recommended answer to every question in section 15. Being built step by step (section 14).

**Changed while building**
- The new database has its own setting, `AST_DATABASE_URL`. `DATABASE_URL` stays as it is until step 7: the current dataset store still uses it, and both use the table names `datasets` and `dataset_versions`.
- `identities` also keeps `verified_emails`, every address the provider had verified at the last sign-in. With only one address per sign-in, a GitHub account's second verified address could not link a later Google sign-in.
- `audit_entries` exists but is closed to the app until step 5 adds the functions that write and read it.
- The sign-in cookie holds two random ids, the session's and the account's, because the backend checks that they belong together. It holds no name and no email.
- The cookie itself lasts 30 days. The 7 days without use are counted in the backend, which is the only place that sees every use.
- The analysis stays loaded while the pages behind the account menu are open (`components/Workspace.tsx`), so looking at the account does not lose work.
- Until step 4 the analysis routes ask only for a valid sign-in cookie. The pages, uploads and sign-out already ask the backend whether the session is still open.

## 0. What is there today

Read from the code and the local files (the database was not opened):

- **Identity is a random id the browser makes up** (`lib/sessionId.ts`) and sends in the request body. The backend trusts it.
- **Six routes carry no identity at all**: `/profile`, `/clean`, `/pii/scan`, `/data-checks` need only a file id, `/rag/query` and `/rag/insights` only a document id. Knowing the id is enough to read.
- **Uploads** sit in one shared temp folder, named by content, and are deleted after 24 hours.
- **The versioned dataset store is already on**: `DATABASE_URL` is set and points at Postgres. Its triggers refuse every DELETE, which conflicts with "users delete their own data". Content over 50 MB is not kept. Only `/analyze` records versions. Questions are stored, answers are not.
- **Only in memory, lost on restart**: cleaned working tables (30 min), join results (30 min), Auto-Analyze results, indexing jobs and the record of what was indexed.
- **The audit log rotates** (6 files of 10 MB at most), so old entries disappear. **Its hash chain is already broken** at line 891 of the current file, and two lines are unreadable. The likely cause is several processes writing one file: many tests write to the real log, three at a time.
- **Deleting from Chroma does not erase the text.** In a trial, after `delete_collection` the document's text was still inside `chroma.sqlite3`, and its folder stayed. The real store has 168 index folders for 16 collections. Removing a whole folder after closing its client did erase everything.
- **No `datasets.sqlite` exists** in the project. The only SQLite file is Chroma's own.
- The optional access code is off unless `ACCESS_CODE` is set.

## 1. Where login lives

| | A. Auth.js in Next.js, backend verifies a signed token | B. Backend runs OAuth | C. Our own OAuth code in Next.js |
|---|---|---|---|
| OAuth state, PKCE, cookies | Maintained library | Authlib, also mature | Ours to get right |
| Browser talks to | Next.js only, as now | The backend too, or a proxy for it | Next.js only |
| Account rules and sessions | Backend | Backend | Backend |
| Main drawback | v4 is stable but gets security fixes only; v5 is still a beta | Exposes a service that is private today | Most security-critical code to write |

**Recommendation: A, with `next-auth` 4.24.x (free, ISC licence), used only for the sign-in exchange.** Users, linking, sessions and ownership live in our backend and Postgres. If the library has to be replaced later, only the sign-in route changes. No Auth.js database adapter: a second database client would be a second place to get isolation wrong.

**With the existing shared secret.** Both stay, and answer different questions:
- `X-Service-Secret`: *is this our web app calling?* Unchanged.
- `X-User-Assertion` (new): *for which user?* A token signed by Next.js for each request (HS256, separate key `AUTH_ASSERTION_SECRET`). It holds the user id, session id, backend path, issuer, audience and a 60-second expiry.

The backend accepts a request only if the secret matches, the signature, path and expiry are right, **and** the session row in Postgres is active. A copied token is useless after a minute and on any other path. `sessionId` disappears from every request body.

## 2. Sign-in security

- **OAuth**: authorization-code flow with `state` and PKCE (S256) for both providers, plus `nonce` for Google. All three are requested explicitly, not left to defaults. Redirects after sign-in go only to paths in this app.
- **Provider tokens** are used once to read the profile and email, then dropped. They are never stored or logged.
- **Cookie**: encrypted, `HttpOnly`, `SameSite=Lax`, `Path=/`; `Secure` whenever the address is https. It holds our session id, not the user's data.
- **Localhost limit**: browsers share cookies between ports of the same host, and `SameSite` does not separate ports either. Another program serving pages on localhost could receive the cookie. This is inherent to localhost.
- **CSRF**: every non-GET `/api` request, upload included, must have an `Origin` equal to the app's own address. This is what stops another localhost port. Auth.js adds its own token for sign-in and sign-out.
- **Proof of identity, checked twice**: middleware redirects signed-out visitors, and each route also calls `requireUser()`, because middleware alone has been bypassable in Next.js before. The function that calls the backend takes the user as a required argument, so a route that forgets it does not compile.
- **Session lifetime**: ends after 7 days without use, and after 30 days in any case.
- **Sign-out** marks the session row as ended, so the cookie stops working even if copied. "Sign out everywhere" ends all of the user's sessions.
- `http://127.0.0.1:3000` redirects to `http://localhost:3000`: the callback address and the cookie belong to one host name. Since the `npm` commands start the web app with `-H localhost`, on Windows it does not answer at `127.0.0.1` at all; the redirect counts when it is started without that.
- FastAPI's `/docs` and `/openapi.json` are open today and are switched off.

## 3. Account linking

The provider's permanent id identifies a sign-in (Google `sub`, GitHub numeric `id`), never the email. Email is used **once**, to decide which account a new sign-in belongs to.

1. This provider id is known → that account, even if the email has changed since.
2. Otherwise collect the **verified** emails. Google: `email` when `email_verified` is true. GitHub: always ask `GET /user/emails` and keep entries with `verified: true`, ignoring `@users.noreply.github.com`. The public profile email is never used: it carries no verified flag.
3. None left → refuse, create nothing.
4. Exactly one existing account has one of them → link to it, write an audit entry, and show the new provider in the account menu.
5. They match two different accounts → refuse. Accounts are never merged.
6. No match → new account. For GitHub the **primary** email must be verified; otherwise refuse.

Emails are compared in lower case and nothing else is rewritten (dots and `+tags` count). A unique index and one transaction make two simultaneous first sign-ins end in one account.

Messages: *"Your GitHub account has no verified email address. Verify one in GitHub's email settings, then sign in again."* and *"These email addresses belong to two different accounts here. Sign in the way you did before."*

**Takeover.** An attacker can put a victim's address on a GitHub account but cannot verify it, so steps 2 and 3 stop them. Nobody can claim an address here in advance either, because an account is only created from a verified email.

**Remaining risk, accepted by the "same verified email is one account" rule:** a provider verified the address once, and it may have changed hands since. Google says it is authoritative only for `@gmail.com` and Workspace addresses. The account menu shows linked providers and dates so a surprise link is visible.

## 4. Data

### Postgres

Two database roles. `ast_owner` owns the tables and is used only for migrations. `ast_app` is what the app uses: no DELETE right on user data, not the owner, not a superuser. The app refuses to start as a superuser, owner or `BYPASSRLS` role, because those ignore the rules below.

| Table | Key columns | Indexes |
|---|---|---|
| `users` | `id` uuid, `email`, `display_name`, `audit_actor` (random uuid), `is_admin`, `daily_call_limit`, `erasing`, `created_at` | unique `lower(email)`, unique `audit_actor` |
| `identities` | `provider`, `provider_account_id`, `user_id`, `email`, `verified_emails`, `linked_at` | primary key (`provider`, `provider_account_id`), `user_id`, `verified_emails` |
| `sessions` | `id_hash`, `user_id`, `provider`, `created_at`, `last_seen`, `expires_at`, `ended_at` | primary key, `user_id` |
| `datasets` | `id`, `user_id`, `name`, `file_sha256`, `bytes`, `source` (upload, drive, mysql, postgres, document table, join), `current_version_id`, `origin_result_id`, `created_at` | (`user_id`, `created_at`), unique (`user_id`, `file_sha256`, `name`) |
| `dataset_versions` | as today plus `user_id`; `file_path` replaces the stored bytes | (`dataset_id`, `version_no`) unique, `user_id` |
| `history` | `id`, `user_id`, `kind` (question, follow-up, document question, insights), `dataset_id` or `document_id`, `version_id`, `question`, `response` (compressed JSON: rows shown, code, method, verification), `created_at` | (`user_id`, `created_at`), `dataset_id`, `document_id` |
| `results` | `id`, `user_id`, `kind` (Auto-Analyze, join), `title`, `response`, `file_path` (full join table), `redo_counts`, `created_at` | (`user_id`, `kind`, `created_at`) |
| `result_sources` | `result_id`, `dataset_id`, `version_id`, `user_id` | both directions |
| `documents` | `id`, `user_id`, `name`, `file_sha256`, `status`, `chunk_count`, `pii_report`, `tables`, `created_at` | unique (`user_id`, `file_sha256`, file type) |
| `usage_daily` | `user_id`, `day`, `calls` | primary key (`user_id`, `day`) |
| `audit_entries` | section 6 | `actor`, `dataset_id` |
| `erasures` | folder still to be removed, `started_at` | primary key |

- **Row-level security** on every table with user data: Postgres returns a row only when it belongs to the user set for that transaction. A forgotten `WHERE user_id` returns nothing instead of someone else's data. Proven in a trial: no user set, 0 rows; wrong user, 0 rows; writing a row for another user, refused.
- `users`, `identities` and `sessions` are read before the user is known, so they have no such rule. Only the new `auth` package may touch them, and the package-boundary test enforces that.
- **Versions and history stay unchangeable**: UPDATE is refused as today. Rows leave only through database functions that erase one dataset, one document, or one whole user, and check the owner. The README promise changes from "never deleted" to "never changed; deleted only by their owner".
- Migrations are numbered SQL files with a small runner. New free packages: `psycopg_pool` and `PyJWT`.

### Files

```
AST 2.0/data/users/<user id>/uploads/<content id>.bin
                            /versions/<version id>.parquet
                            /results/<result id>.parquet
                            /chroma/                         (this user's own index)
```

- File ids stay `local://<content id>` but are resolved **inside the signed-in user's folder**, so another user's id finds nothing. Two users with the same file have two copies; deleting one never affects the other.
- The 24-hour expiry is removed. `data/` is added to `.gitignore`.
- **Version 1 of a dataset is the uploaded file itself** (`uploads/<content id>.bin`), recorded when it is first read and its rows are known. Only what cleaning makes is a Parquet file. Two datasets of one user with the same file under two names share that upload, so deleting one of them must leave the file while the other exists (step 10).
- **One Chroma folder per user**, because only removing the folder really erases the text. Deleting a single document rebuilds that user's folder from the remaining collections. A few open clients are kept and the oldest is closed.
- Files are written under a temporary name, renamed, and only then recorded. A start-up sweep removes unrecorded files. The recorded SHA-256 shows if a file was altered.
- A backup needs both the database and `data/`.
- **A document's row is also the record of its indexing job** (step 9, migration 0005): `indexing` with its start time, then `ready`, `failed` or `interrupted`. The next start marks a job a stop left behind as interrupted; until it has, a job this process is not running is shown so anyway. `indexed_at` changes only when the index is built again, and a saved document answer keeps the one it came from. Tables found in a PDF become datasets of their own (`document_table`), and the document keeps their addresses. A changed file is a new document; the index of the older one stays until it is deleted (step 10).
- **What counts as an answer** (step 8): one the app gave, or declined in words of its own. A technical failure is not saved. A follow-up is in the history and in its report; a report takes follow-ups and redrawn charts only while the dataset is on the version it was made from.

## 5. Isolation, route by route

One FastAPI dependency, `current_user`, checks the secret, the assertion and the session, then sets the user for audit, limits and the database. **Not yours and not there give the same "not found".** The services keep their `session_id` parameter and receive the user id in it, so analysis code barely changes.

Backend routes (all 27):

| Route | Change besides `current_user` |
|---|---|
| `/upload` | Save in the user's folder, create the dataset; limit by user, not by address |
| `/connect/google-drive`, `/connect/mysql`, `/connect/postgres` | Imported files go to the user's folder as datasets. Credentials are still used once and never stored |
| `/profile`, `/clean`, `/pii/scan`, `/data-checks` | **Gain an owner check**; limit by user and file, because the page asks for these by itself after every upload: a folder of 12 imported files would use up one user's minute |
| `/analyze` | Owner check; saves version and history |
| `/clean/agent`, `/clean/fill`, `/clean/scale`, `/clean/duplicates` | Owner check; each change becomes a version and the current one |
| `/clean/audit`, `/clean/audit/csv` | Owner check; rebuilt from stored versions after a restart |
| `/auto-analyze`, `/auto-analyze/chart`, `/auto-analyze/follow-up` | Owner check; result, follow-ups and redo counts are saved |
| `/multi-table/query` | Owner check on **every** dataset before any is read; result saved |
| `/multi-table/result` | Reads the stored result; "new dataset" belongs to the same user |
| `/rag/index`, `/rag/index/start`, `/rag/index/status` | Owner check; index in the user's folder |
| `/rag/query`, `/rag/insights` | **Gain an owner check**, since today a document id is enough; history saved |
| `/admin/stats` | Also needs `is_admin`. Totals only, never anyone's data. `is_admin` is set by a command on the machine (`python -m auth.make_admin <email>`), not in the UI |
| `/health` | Stays open; reveals only status and model names |

New backend routes: `/auth/sign-in`, `/auth/sign-out`, `/me`, `/datasets` (list, rename, open, delete), `/documents` (list, open, delete), `/history` (list, open, delete), `/results` (list, open, delete), `/my-activity`, `/me/delete`. `/auth/sign-in` has no user yet, so it needs the secret and an assertion made only for that purpose.

Web routes: all 26 `route.ts` files call `requireUser()`, including `/api/health` and `/api/upload`, which middleware skips. `/api/access` is removed.

A **coverage test** lists every registered route and fails if one neither uses `current_user` nor is on a short list of exceptions, so a new route cannot be forgotten.

**Caches** (parsed files, cleaned tables, profiles, generated code) are keyed partly by content alone today. The user id joins every key, so nothing is shared and one user's entries can be dropped on deletion.

**Limits**
- The global cap stays: 400 model calls a day, all users, both providers.
- New: **100 calls per user per day** (`LLM_USER_DAILY_LIMIT`), counted in Postgres. An Auto-Analyze takes about 8. Message: *"You have used today's 100 AI calls. They reset at 00:00 UTC (05:30 IST)."*
- The existing per-minute limits count per user. The backstop of 300 requests a minute per address currently counts every user as one, since all requests arrive from Next.js; it moves to the user as well.

## 6. Audit log

Entries move from the file to `audit_entries`, because the file drops old entries and several processes break its chain.

- Each entry has a **body** (time, event, request id, path, status, counts, `actor`, `dataset_id`) and a **detail** (file name, error text, code excerpt).
- `actor` is the user's random `audit_actor`, not the user id or email. The link between them exists only in `users`.
- The hash covers the body and a salted SHA-256 **of** the detail, not the detail itself. So detail can be erased later and the chain still verifies. A trigger allows exactly one change: detail and salt becoming empty.
- One database lock orders the writes, so parallel processes cannot break the chain. The app writes entries and reads its own user's entries through functions; it cannot edit any.
- **Old entries** are not rewritten. The old files are kept as they are, and the new chain's first entry records their SHA-256 and that the old chain was already broken at line 891.
- If writing fails, the app says so once in its log and keeps working, as now. Tests keep using a temporary file.
- **As built** (step 5, migration 0006): the database makes the number, the salt and the hash. A background thread writes, so no answer waits for an entry; when writing works again after a failure, an entry says how many are missing. A field goes to the body only when it is on a short list and looks like a code or a number, so anything unexpected can be erased. The hash of the caller's address is in the detail, because an address can be guessed from it. Without a database and without `AUDIT_LOG_PATH` nothing is recorded, so the old file never changes again. `python -m audit.verify` checks the chain and the old files. A chain cannot show that its newest entries were cut off, so the command prints the last hash to compare next time.
- **Daily limits as built** (step 6, no migration): `auth/usage.py` counts and checks in one statement. The user's count is taken first and given back when the cap for everybody refuses. A call keeps its place when the backup takes over, and a call given back after midnight comes off the day it was counted on. A call with no user or no database is refused, not made uncounted. `LLM_USER_DAILY_LIMIT=0` means no limit per user, while 0 for one account (`python -m auth.set_limit`) switches its AI calls off.
- An entry about a document has no `dataset_id`, so step 10 must erase its file name by name.

## 7. Existing local data

| Option | Result |
|---|---|
| **A. Start clean, keep the old data aside (recommended)** | New database and `data/` folder. Old tables, uploads, Chroma and audit files stay untouched until you run a clean-up command |
| B. Give everything to the first person who signs in | Puts test data, and possibly other people's, into a real account |
| C. Delete it now | Cannot be undone |

Old rows belong to random browser ids, so nobody can say whose they are. Uploads have expired, the old indexes have no file names, and old answers were never stored, so little is worth carrying over. Files you still need can be uploaded again.

The clean-up command will list what it would delete, and delete only after you confirm. To see what the old database holds, run in `psql`: `SELECT count(*), min(created_at), max(created_at) FROM datasets;`

## 8. The access code

**Remove it** (page, route, middleware part, `ACCESS_CODE`, its test). Login does its job better, and two gates mean two things to keep correct. This also means anyone with a Google or GitHub account could sign in if the app were ever made public. That is fine for local use and must be revisited before any deployment. It was revisited: only the addresses in `ALLOWED_EMAILS` can sign in now, and without that list nobody can.

## 9. Screens

Same dark and light themes, panels, monospace labels and buttons as now.

```
SIGN IN (/signin)                         HEADER, top right
+--------------------------------------+  [ light mode ]  [ asha@example.com v ]
| // SIGN IN                           |     My datasets
| ANALYST_ASSISTANT                    |     History
| Your files and answers are saved to  |     Account
| your account and only you see them.  |     Sign out
| [ Continue with Google ]             |
| [ Continue with GitHub ]             |
| (plain error message, if any)        |
+--------------------------------------+

MY DATASETS                                        [ search ]
 orders.csv       upload   180 rows   3 versions   20 Dec   [Open] [Delete]
 join_result.csv  join     156 rows   1 version    20 Dec   [Open] [Delete]
 // DOCUMENTS
 report.pdf       249 passages   personal data: high        [Open] [Delete]

HISTORY                           [ All | Questions | Auto-Analyze | Joins | Documents ]
 16:20  total revenue by region       orders.csv   cross-checked   [Open] [Delete]
 16:02  Auto-Analyze, 5 findings      orders.csv                   [Open] [Delete]
 Open shows the saved answer as it was, marked "Saved 20 Dec, version 2". No model call.

ACCOUNT
 Signed in as asha@example.com
 Google  linked 20 Dec     GitHub  linked 21 Dec
 AI calls today: 12 of 100
 [ Sign out everywhere ]   [ My activity ]
 // DELETE MY DATA
 Removes your account, 4 datasets, 1 document, 31 saved answers. This cannot be undone.
 Type DELETE to confirm [______]  [ Delete everything ]
```

- Deleting one dataset opens a confirmation that lists what goes with it: *"Also deletes 3 versions, 12 answers, 1 Auto-Analyze report and 2 join results that used it."*
- Session ended: *"You have been signed out. Sign in to continue."* The typed question stays in the box.
- Database down: *"Saved data cannot be reached right now. Check that PostgreSQL is running, then reload."* The app does not fall back to running without accounts.
- Cancelled sign-in: *"Sign-in was cancelled. Nothing was changed."*

## 10. Delete my data

| Removed | Kept, and why |
|---|---|
| Account, linked sign-ins, all sessions | Audit entry **bodies**, with a random `actor` nobody can link to a person any more, so the chain still proves nothing was tampered with |
| Datasets, versions, history, results, documents, usage counts | The global call count and the totals of each day for the administrator, which name nobody |
| The whole `data/users/<id>/` folder: uploads, versions, join tables, Chroma | |
| Detail of the user's audit entries: file names, errors, code excerpts | |
| The user's entries in the memory caches | |

**Order**: mark the account as being erased (new requests refused, running jobs stopped), close the user's Chroma, delete the rows and note the folder in `erasures`, remove the folder, clear the note. If the app stops halfway, the next start finishes the job.

**Deleting one dataset** removes its versions, history, Auto-Analyze reports, and every join result made from it, since those contain its data. A new dataset made from a join is a dataset of its own and stays, and the confirmation says so.

**What deletion cannot reach**, stated in the UI and README: text already sent to the AI provider, your own database or disk backups, files already downloaded, and disk blocks not yet overwritten.

**As built** (step 10, migration 0007; `erasure/erase.py` deletes, `erasure/goes_with.py` writes the confirmation, `storage/in_use.py` stops running work):

- **One item**: one transaction deletes the rows, erases the audit details and notes the files; then the files are removed and the notes cleared. A file that is still open in another program is tried again until it is gone, at the latest at the next start.
- **An upload** is noted only when no dataset or document of the user has that file, and this is looked up once more right before it is removed.
- **A document's index**: Chroma keeps the text of a deleted document in its files, so the user's folder is built again from the documents that are left. The passages are copied with their vectors, nothing is embedded again. The new folder is complete before it takes the old one's place.
- **A changed file**: deleting a document also deletes older documents with the same name, because they are its earlier contents. The confirmation counts them.
- **Tables**: a document's tables go with it, with everything made from them. A table that another document lists too stays.
- **A follow-up** is also taken out of the report it was added to. Deleting a report leaves the follow-ups in *History*, and the confirmation says so.
- **Audit details** are erased by the dataset's id and, for entries without one, by file name. If two things had the same name, the details of both are erased. An entry written after its dataset, document or account was deleted never gets a detail.
- **Everything**: the account is marked first, so a stop before the rows are gone leaves the mark and a later stop leaves the note. The next start looks for both.

## 11. Setup you do once

Nothing here has been run. Postgres 18 is installed and running.

### Database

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

Use letters and digits in the `ast_app` password, or percent-encode other characters in the URL. Then, in the `AST 2.0` folder, `python -m storage.migrate` creates the tables. It asks for the `ast_owner` password, which is never stored.

### Google (free)

1. `console.cloud.google.com` → create a project → **Google Auth Platform** → *Get started*. App name "Analyst Assistant", your email, audience **External**.
2. Leave the publishing status on **Testing** and add your Google address under *Audience → Test users*. Only `openid`, `email` and `profile` are requested, which need no review.
3. *Clients → Create client → Web application*. Under **Authorized redirect URIs** add exactly:
   `http://localhost:3000/api/auth/callback/google`
4. Copy the client id and the secret **immediately**: Google may not show the secret again.

### GitHub (free)

1. GitHub → *Settings → Developer settings → OAuth Apps → New OAuth app* (not "GitHub Apps").
2. Homepage URL `http://localhost:3000`. Authorization callback URL, exactly:
   `http://localhost:3000/api/auth/callback/github`
3. Leave Device Flow off. Register, then *Generate a new client secret* and copy it.

### Lines for the `.env.example` files

`AST 2.0/.env.example`
```
# The app's own database role (not postgres, not ast_owner)
AST_DATABASE_URL=postgresql://ast_app:your_password@localhost:5432/analyst_assistant
# Proves which signed-in user a request is for. Same value in the web app. At least 32 random characters
AUTH_ASSERTION_SECRET=change-me
# LLM_USER_DAILY_LIMIT=100
# DATA_DIR=                      # default: the data folder next to api.py
```
`AST NextJS/.env.example`
```
NEXTAUTH_URL=http://localhost:3000
# Encrypts the sign-in cookie. Used only here
NEXTAUTH_SECRET=change-me
AUTH_ASSERTION_SECRET=change-me   # same value as in the backend
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=
```

**You fill in yourself**: in `AST 2.0/.env` the new `AST_DATABASE_URL` and `AUTH_ASSERTION_SECRET` (leave `DATABASE_URL` as it is); in `AST NextJS/.env.local` all seven values above. Make each secret with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## 12. Tests

- **Real Postgres without your password.** The runner starts a throwaway server from the installed binaries in a temp folder, on its own port, reachable only from this machine. Tried: ready in 3 seconds. It never touches your server. If the binaries are missing, these tests are reported as **skipped, not passed**.
- **Stub sign-in provider**: a local server that plays Google and GitHub (authorize, token, user, emails) for the full flow with state, PKCE and cookies. Provider addresses can be changed only to this machine, only with an explicit test setting, and never together with real client ids.
- **Linking**: the same verified email on both; unverified; none; noreply only; primary unverified but another verified; changed email with a known id; two matching accounts; different capitals; two first sign-ins at once.
- **Sessions**: expired, idle, signed out, signed out everywhere, wrong key, wrong path, expired assertion, altered cookie, missing or foreign `Origin`.
- **Isolation, A against B**, for **every** route with a resource id: A gets the same answer for B's id as for an id that never existed. Covers read, list, search, export, join, rename and delete for datasets, history, results, indexes, jobs and audit entries. Also the same file uploaded by both, and the database rule tested with the app's own checks switched off.
- **Restart**: create everything, start a new process, and everything is there and only for its owner.
- **Delete**: after deletion, search the whole data folder and every table for a marker text that was in the file. Stop the process halfway and check that the next start finishes. The audit chain still verifies. B's data is unchanged.

**Manual checklist (real Google and GitHub)**: sign in with Google; sign out; sign in with GitHub using the same email and find the same datasets; cancel at the provider; a GitHub account without a verified email is refused; restart both servers and stay signed in; a second browser with another account sees nothing; delete everything and sign in again to an empty account.

## 13. Risks, and keeping the current features working

| Risk | Answer |
|---|---|
| 15 test files call the API with only the service secret | One shared helper signs a test user's assertion. Their checks stay; only the headers change. No "login off" switch exists in the product |
| Eval gate | It calls the services directly and no prompt changes, so its recordings stay valid. Saving history happens in the API layer, outside the gate |
| Postgres becomes required | Clear message when it is down; health shows it |
| A database trip on every request | Pooled connections; measured in step 3 |
| "Kept for 30 minutes" is no longer true | Those messages and their tests change in the same step |
| Chroma on Windows locks open files | Clients are closed before removal, which worked in the trial |
| Disk use grows, as nothing expires | Sizes shown in *My datasets*. No quota proposed for local use |
| `next-auth` v4 is in maintenance | Pinned and isolated to one route, see section 1 |
| Row rules are skipped by a superuser | The app refuses to start with such a role |

Every step ends with the full suite, the eval gate, the type check and the build, as now.

## 14. Plan

Each step is one commit, tested on its own. Sizes are rough changed lines, tests included.

| # | Step | Size |
|---|---|---|
| 1 | Tests stop writing to the real audit log and Chroma; throwaway Postgres for tests; migrations, roles, row rules | M, ~700 |
| 2 | Users, linking rules, sessions, assertion check, `current_user` (backend only) | M, ~700 |
| 3 | Sign-in with Auth.js, sign-in page, account menu, `Origin` check, access code removed | L, ~900 |
| 4 | Identity required on **every** route; per-user folders; connectors; caches; `sessionId` removed; isolation and coverage tests | L, ~1,100 |
| 5 | Audit entries in Postgres, "My activity" | M, ~600 |
| 6 | Per-user daily limit and rate limits | S, ~250 |
| 7 | Datasets and every cleaned version survive a restart; *My datasets* | L, ~900 |
| 8 | Saved answers, Auto-Analyze and joins; *History* | L, ~900 |
| 9 | Document indexes per user, reports kept, documents in *My datasets* | M, ~500 |
| 10 | Delete one item, delete everything, resume after a stop | M, ~700 |
| 11 | Old-data clean-up command, README, manual checklist | S, ~250 |

You need the database for trying step 3 by hand, and the Google and GitHub apps at the same point. Everything before runs on stubs.

## 15. Decisions needed

| # | Question | Recommended answer |
|---|---|---|
| 1 | Auth.js v4 in Next.js, with accounts and sessions in our backend? | Yes |
| 2 | Keep the old local data aside and start clean? | Yes, option A |
| 3 | May owners delete versions, changing today's "never deleted" rule to "never changed, deleted only by the owner"? | Yes. Your delete decision requires it |
| 4 | Does deleting a dataset also delete join results made from it? | Yes. They contain its data |
| 5 | Does "Delete my data" also remove the account? | Yes, one button removes everything |
| 6 | Keep anonymised audit entries after deletion? | Yes, without names, file names or text |
| 7 | Should any verified GitHub email link accounts, or only the primary one? | Any verified one. Otherwise the same person can end up with two accounts |
| 8 | Session length: 7 days without use, 30 days at most? | Yes |
| 9 | 100 AI calls per user per day, inside the global 400? | Yes |
| 10 | Remove the access code? | Yes |

## Sources

- [GitHub: authorizing OAuth apps](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps), [GitHub: PKCE support](https://github.blog/changelog/2025-07-14-pkce-support-for-oauth-and-github-app-authentication/), [GitHub: email addresses API](https://docs.github.com/en/rest/users/emails)
- [Google: OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect), [Google: verifying an ID token and when Google is authoritative](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token), [Google: OAuth for web servers](https://developers.google.com/identity/protocols/oauth2/web-server), [Google: app audience and test users](https://support.google.com/cloud/answer/15549945)
- [NextAuth.js: OAuth providers](https://next-auth.js.org/configuration/providers/oauth), [Auth.js is now part of Better Auth](https://github.com/nextauthjs/next-auth/discussions/13252)
