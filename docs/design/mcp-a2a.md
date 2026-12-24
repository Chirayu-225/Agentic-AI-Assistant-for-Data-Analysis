# Design: offering this app to outside AI programs, with MCP and A2A

Status: **accepted on 23 December 2026: all 16 recommended answers of section 11. Steps X1 to X6 are to be built; X7, X8 and A2A are not.** Results are in `docs/build-report-mcp.md`. Written from branch `phase-3` at commit `2f4f948`; section 12 says what is different in the code of `phase-2`. This continues `docs/design/scale-enterprise.md` (steps S, A, B, C) and `docs/design/phase-2.md` (steps P, M, K, W, D, R; that document is on branch `phase-3` only). New steps here are X (MCP) and Y (A2A). Limits: this computer only, no Docker, free tools and free tiers only.

The specifications and packages were read on the web on that day; see Sources. Nothing was installed or run. *Start value* means a first guess that can change.

## 1. In short

| | MCP | A2A |
|---|---|---|
| What it is | An AI program (Claude Desktop, Claude Code, Cursor, VS Code) gets a list of **tools** and calls them | Another **agent** gives this app a task in words and waits for the result |
| What a user gets | They ask their own AI program about their data here. The figures are computed by this app | The same, but only if they already have a second agent that speaks A2A |
| New calls to Groq or Gemini | None for most tools | Up to 3 for each task |
| Recommendation | **Build it, small and mostly for reading, after workspaces and the policy** | **Do not build it now** |

**A2A adds little value here.** It is made for agents of different teams or companies that find each other over a network. This app runs on one computer, for its own users, and has one task that fits: the planned investigation. MCP can offer that same task as one tool. Section 9 says what would change this answer.

**Five decisions carry the design:**

1. **A small bridge program, started by the AI program itself.** No new port, no public address, no OAuth server. The bridge holds no data, no database password and no AI key.
2. **An access token for each program**, for one person and one workspace, with an end date. It opens only the outside tools, never the rest of the app.
3. **What a tool returns leaves the app's control.** The AI program sends it to its own provider. So the private-data policy must also cover tool results. The planned gate (C1) covers only the app's own AI calls today.
4. **Code computes, as in Phase 2.** The outside AI fills in the closed query plan. This app checks it and computes it twice. That costs no AI call of ours, which matters with about 100 a day for each model.
5. **No tool can delete, share, approve or change anything that exists.**

## 2. What the specifications say today

**MCP, version 2026-07-28** (the current one)

| Rule | What it means here |
|---|---|
| Two ways to connect: **stdio** (the client starts the server as a program) and **Streamable HTTP** (one address that accepts POST) | Stdio first |
| Requests stand alone. The opening handshake and the session id are gone. State is passed as a visible handle, and having a handle proves nothing | Every call checks token, role and policy again. This suits several backends |
| Sign-in is optional in the protocol. HTTP should follow its OAuth 2.1 part. **Stdio should not: it takes its credentials from the environment** | A token in an environment variable follows the specification |
| Over HTTP: check `Origin`, listen on 127.0.0.1 only, and accept only tokens made for this server | Needed only for the optional step X8 |
| Tool results may carry structured data. Servers must check input, control access, limit calls and clean what they return | Sections 5 to 7 |
| There should be a person who can refuse a tool call, but this is up to the client | We cannot rely on it, so nothing dangerous is offered |
| Long tasks are now an extension, not part of the core. Roots, sampling, protocol logging and dynamic client registration are deprecated | None of them is used |

**The official Python package `mcp`** is at 2.4.0 on PyPI (GitHub already lists 2.4.1), licence MIT, Python 3.11 or newer. It also serves clients of older protocol versions without extra work. It says that it does **not** support the tasks extension yet.

**A2A, version 1.0** (1.0.0 of 12 March 2026, corrected in 1.0.1). An agent must publish an **Agent Card** that says who it is, what it can do and how to sign in. Others send it messages; it answers at once or returns a task with a state, which they read again later. Every request must be authenticated, and HTTPS is required in production. The official package `a2a-sdk` is at 1.4.1, licence Apache-2.0.

## 3. What a user can do

**With MCP.** The user opens *Account → Outside AI programs*, makes a token, and copies a ready-made settings text into their AI program. Then, in that program:

- *"Which files do I have in the Sales workspace?"*
- *"What was the average order value for each region in the March file?"* The AI fills in the plan; this app computes it, checks it and returns the table with a link.
- *"Why did net revenue fall last week?"* It gets the parts computed by step W1.
- *"What does the contract say about notice periods?"* It gets the passages with their page or section, if the owner allowed document text.

Each computed answer is also saved in the app, marked "asked from *Claude Desktop*". **So a person can compare what the outside AI wrote with what was computed here.** We cannot check the sentences of an outside AI; the page says so.

**It works only while the app is running on this computer.** The website of an AI service cannot reach it. That would need a public address, which is outside the limits of this project.

**With A2A.** Another agent could send "investigate the fall in revenue" and receive a report. Everything else above would be the same or worse, because free text needs our own AI calls to understand it.

## 4. What is offered and what is never offered

### 4.1 Offered as MCP tools

| Tool | Returns | AI calls | Needs right | Step |
|---|---|---|---|---|
| `list_data` | Datasets and documents: name, id, version, number of rows, state | 0 | read | X3 |
| `describe_dataset` | Columns, types, blanks and counts. Which columns are private. No sample rows | 0 | read | X3 |
| `list_answers`, `get_answer` | Saved answers, with the link to the page | 0 | read | X3 |
| `calculate` | One calculation in the closed query plan, computed by DuckDB and again by pandas | 0 | compute | X5 |
| `search_document` | Up to 5 passages with their place | 0 | documents | X6 |
| `list_metrics`, `get_metric` | Definitions, values, open alerts, forecast with its range | 0 | read | X7 |
| `explain_change` | The parts of a change, which add up exactly | 0 | read | X7 |
| `get_brief` | The latest **approved** brief. A draft is never shown | 0 | read | X7 |
| `start_investigation`, `check_investigation` | A handle, then the report | at most 3 | ask | X7 |

- **12 tools at most.** A long list makes an AI choose badly, and each description costs it text.
- **Reading a question in words (`/analyze`) is not offered.** The outside AI understands the question itself. It would spend our daily calls for work already done.
- `calculate` accepts only plans that **summarise**: a count, sum, average and so on. A plan that lists rows is refused. Joins across files, charts and generated Python are not offered.
- MCP *resources* and *prompts* are not used at first. Tools are enough for every item above.

### 4.2 Never offered, also not to an owner

| Never | Why |
|---|---|
| Delete, or restore an older version | Cannot be taken back, and an instruction hidden in a file could ask for it |
| Approve a brief, confirm a memory note, change a metric | These exist so that a *person* decides |
| Members, invitations, roles, policy, private columns, limits, administrator pages | They decide who sees what |
| Make, list or change tokens | A stolen token could renew itself |
| Whole files, downloads, sample rows, the original of a document | One call would carry everything out |
| Imports from MySQL, PostgreSQL or a web address | Passwords would pass through an AI; and it makes the app call other computers |
| SQL, Python, file paths, any address to open | The closed plan exists to avoid this |
| My activity, the audit log, other people's names and email addresses | Not needed to answer a question |
| Error details, settings, versions of installed software | Help an attacker only |

### 4.3 Perhaps later, not in this design

Uploading, indexing and cleaning. They change data, but always as a new version. They need a confirmation **inside this app**, because a confirmation in the outside program cannot be proved to us.

## 5. How it is built

```
AI program  --stdin/stdout-->  bridge  --http, 127.0.0.1:8000/outside/...-->  backend  -->  PostgreSQL, files
(Claude Desktop, Cursor)       (mcp package, token)                            (all checks)
```

**The bridge** (`AST outside/`, about 200 lines)

- The AI program starts it. It turns each tool call into one request to the backend, and holds only the token and the fixed tool descriptions.
- It has **its own small Python environment**. The `mcp` package brings at least 12 others with it; none of them enters the app's environment.
- It imports nothing from the app and opens no connection except to 127.0.0.1.
- Nothing but protocol messages may go to standard output, or the connection breaks.
- If the app is not running, the tool says so in one sentence.

**The backend** gets a few routes under `/outside/`, in a new package `outside`.

- They accept **only** an outside token. All other routes accept only the web app, as today, and refuse an outside token.
- They do not need the web app's secret. That secret must never be in a program that an outside AI program starts.
- They refuse any request with an `Origin` header, because no web page has a reason to call them.
- They call the same functions as the pages. No rule is written twice.

**Why the backend and not the bridge does the checks:** a user can change the bridge, as it runs under their name. A changed bridge gains nothing.

**Why not HTTP from the start?** An open port must be protected against web pages and other programs, and clients expect OAuth on it. The programs named above can all start a local server. The rules for HTTP are in step X8, if a client ever needs it.

## 6. Sign-in and access tokens

**Making one.** On the Account page, signed in as today. The user chooses a name ("Claude Desktop"), one workspace, the rights and the end date. The token is shown **once**.

| Property | Value |
|---|---|
| Form | `ast_out_` and 32 random bytes. The beginning makes it easy to find in a file by mistake |
| Stored | Only its SHA-256, as sessions are today |
| Belongs to | One person **and one workspace** |
| Rights | `read`, `compute`, `documents`, `ask`. Start: `read` and `compute` |
| Ends | After 30 days, at most 90 (*start values*). It cannot be extended, only replaced |
| Number | At most 5 active for each person (*start value*) |
| Can be ended by | The user, at once; "Sign out on every device"; deleting the account; leaving the workspace; the owner switching outside programs off |

**On every call, in this order.** The first *no* ends it:

1. The token exists, has not ended, and the account is not being deleted, or paused (B2).
2. The person is still a member of the workspace. Their role is read now.
3. The workspace allows outside AI programs (section 7.1).
4. The token has the right that the tool needs.
5. The role allows it: a viewer has `read` and, if allowed, `documents`. `compute` and `ask` save something or spend AI calls, so they need an editor.
6. Limits.

**What is allowed is the smallest of role, token and policy.** A token never gives more than the person has.

- A wrong, ended or removed token gets the same answer. An id from another workspace gets the same answer as one that never existed.
- The token goes in a header, never in an address, and is never logged.
- **The settings file of the AI program holds the token as readable text.** This is the weakest point. The page says it, recommends an environment variable where the program supports it, and the short life limits the damage.

**No OAuth.** For stdio the specification says not to use it. For HTTP it would need an authorization server with metadata pages, PKCE and a consent page. The free sign-in with Google or GitHub cannot replace it: their tokens are not made for this app, and the specification forbids accepting such tokens.

**Database** (one migration, the next free number)

```
outside_tokens     id, user_id, workspace_id, name, token_sha256 (unique), rights[],
                   created_at, expires_at, ended_at, last_used_at
workspace_policy   + outside_ai (off, figures, figures_and_text), start: off
usage_outside      token_id, day, calls, rows
results            + a kind for a calculation asked from outside, and the token's id
```

`outside_tokens` belongs to the `auth` package, like `sessions`: it must be read before the person is known, so it cannot have an ordinary row rule. Only `auth` may name it, which the package test already enforces for account tables. Deleting an account or workspace removes its tokens.

## 7. How the existing rules apply

### 7.1 Private-data policy

The outside AI program is a **new receiver**, and its provider is unknown to us. It may keep the data or learn from it. So the owner decides separately:

| Workspace level | Outside programs *off* (start) | *Figures* | *Figures and text* |
|---|---|---|---|
| **Standard** | Nothing | Names of files and columns, computed figures, group names | Also passages of documents |
| **Strict** | Nothing | Names, types and counts only | The same as *Figures* |
| **No AI** | Nothing | Nothing | Nothing |

- **The gate of C1 gets a second side:** `may_leave(result, kinds)`. Every tool must say which kinds its result contains. **A result that says nothing is refused**, as with AI calls. If the policy cannot be read, nothing leaves.
- **Private columns** (recognised or marked) cannot be shown, grouped, filtered or counted by value. Otherwise "how many rows have the name X" would answer a question about X.
- **Small groups.** (Built more strictly: which columns may be used is worked out from the file, so that every combination of their values has at least 5 rows. See the second review in `docs/build-report-mcp.md`.) If a dataset has a private column, groups with fewer than 5 rows are joined as "small groups", and a filter that leaves fewer than 5 rows is refused. Smallest and largest value are refused there too, as each is one person's value. Other datasets, such as a table with one row for each month, are not limited in this way.
- **Saved answers** were made for the person's own screen. From a dataset with private columns only the masked title and the link are given. From others, the table is given again through the gate.
- All text is masked once more on the way out: names of files, titles, group names, passages.
- **Size:** 200 rows and 40,000 characters for each result, 5,000 rows a day for each token (*start values*). A shortened result says so.
- The page shows, before a token is made: "Results go to the AI program you choose and to its provider. This app cannot call them back."

### 7.2 Daily limits

| Limit (*start values*) | Counts for |
|---|---|
| 20 calls a minute, 200 an hour, 500 a day | Each token. Its own group in `rate_limiter.py`, shared by all processes |
| The existing 300 requests a minute | The person, together with the pages |
| 1 calculation at a time, at most 30 s | The person. A page has priority |
| 100 AI calls a day, and 90 for each model (P1) | The person. Only an investigation uses any |
| 3 investigations a day from outside, so at most 9 AI calls | The person. An outside program cannot use up the day |

When a limit is reached the tool returns a normal error with one sentence and the seconds to wait. **An AI program often tries again at once**, so refused calls count towards the minute limit too.

**AI calls in a week:** 0 for all tools except investigations. With two of those a week, about 6. The absolute most is 3 × 3 × 7 = 63, inside the person's own limits. The outside program's own cost is paid by its user.

### 7.3 Audit log

- New entries: token made, token ended, tool called, tool refused, policy switch changed.
- **The body** (kept for good) holds only codes and numbers: tool, the token's id, workspace, result, rows, how many values were masked, kinds of content that left.
- **The erasable detail** holds the file name. The plan, the search text and the result are **not** recorded, only their size.
- The name and version that a client reports about itself are not proof of anything, so they are not used for a decision.
- *My activity* shows them as sentences: "Claude Desktop asked for a calculation. 12 rows were sent." The account page shows when each token was last used.
- For `/outside/` routes, **a result is sent only after its entry is accepted**. Today, auditing never stops a request; here data leaves the app, so it does.

### 7.4 Row-level security

- The backend opens the same transaction as for a page, with person **and** workspace (A2). PostgreSQL checks membership and role itself.
- The workspace comes from the token's row, **never from the tool's input**. There is no workspace field in any tool.
- An investigation's handle is a random id, looked up under the same row rules. Having it proves nothing.
- The app still has no right to delete, so even a mistake in a tool cannot.

### 7.5 Job queue

- Only investigations use it. They are the `investigate` job of R2, with "from outside" and the token's id. **The worker checks token, role and policy again** before each step.
- Outside jobs wait behind jobs that people started. At most 1 waiting for each person.
- The question is kept with the investigation, never in `jobs`, as already decided.
- The tool returns a handle at once; the AI program asks again after the seconds we name. This works in every client, so the tasks extension is not needed.
- Everything else is short and is answered directly.

## 8. Threats

**The main danger.** An outside AI program often has three things together: private data from here, text written by strangers, and other tools that can send something out, such as email or a browser. **A sentence in a cell or a document can then ask it to send the data away.** We control neither its model nor its other tools. So the design limits *what can come out* and *what can be done here*, and does not trust any warning text.

| Threat | Protection | What is left |
|---|---|---|
| **An instruction in a cell, column name, file name, passage or note** reaches the outside AI through a result | No tool here changes or deletes. Text comes as separate data fields, marked as content from files, with a fence around passages. Invisible characters are removed, long cells cut at 200 characters, web addresses in passages replaced with "[link]" | **The outside AI may still obey it, with its other tools.** This cannot be prevented here. The page says: do not connect a program that can also send messages, for files from strangers |
| The same text makes it call our tools again to collect more | Summaries only, 200 rows, 5,000 rows a day, private columns closed | Many different summaries of open columns |
| The outside AI is misled and sends our app a harmful plan or question | The plan is a closed language and is checked against the columns; values are parameters, never SQL. An investigation can use only its fixed list | A valid but wrong plan. The plan is returned with the result and saved |
| **Tool descriptions that carry instructions** (tool poisoning) | They are fixed text in the code. Nothing from a user or file is ever put in one. A test compares them with the approved text | A changed copy of the bridge on the user's computer |
| A token is stolen from a settings file | One workspace, few rights, short life, limits, last use shown, one click to end it | What can be read until someone notices |
| Another program on this computer calls `/outside/` | It needs a token | A harmful program running as the user can read the token, and also the user's files |
| A web page calls the local address | Stdio opens no port. The backend refuses `Origin`, and a page does not know the token | None known |
| An outside token is used on another route, or a web sign-in here | Two separate checks; a test tries every route with the wrong kind | None known |
| Someone is removed or made a viewer | Role read in every call and every job step | What already left |
| A person makes a token for a team's data against the owner's wish | The workspace switch is off until an owner turns it on | They can still copy by hand what they can see |
| One person's data is worked out from many summaries | Private columns, small groups, limits | Closed for one version of a file by the stricter rule from the second review. Left: comparing two versions of a file, and people with five or more rows |
| A loop uses up computer time or AI calls | Limits for each token, one calculation at a time, 3 investigations a day | The person's own share |
| The outside AI states a wrong figure | The result carries the figure, the plan and the link | We cannot check its sentences |
| A harmful or broken version of the `mcp` package | Exact versions with hashes, own environment, no secrets of the app in it | The token and the results pass through it |
| Copied settings start another program | The page shows the full command, and the program asks before it adds a server | A user who agrees without reading |

**The scan for suspicious phrases stays a signal.** A hit is recorded and the result says "this text contains something that looks like an instruction". It blocks nothing and is not counted as protection.

## 9. A2A: what it would be, and why not now

If it were built, it would be a thin layer over the same routes, never a second set of rules:

| A2A | Here |
|---|---|
| Agent Card at `/.well-known/agent-card.json` | Name, version, one skill: *investigate a metric*. No names of data, workspaces or users |
| Sign-in | The same token as a Bearer header, with a right `task` |
| Send a message | Starts one investigation. Anything else is refused with a sentence |
| Task states: submitted, working, completed, failed, canceled | `waiting`, `running`, `done`, `failed` or `interrupted`, `cancelled` |
| `INPUT_REQUIRED` | "Which metric do you mean?", with the allowed names |
| `AUTH_REQUIRED` | Never used: we never ask another agent for credentials |
| Artifact | The report with its figures, through the same gate |
| Streaming, push messages to an address | Off. A push address would let an outsider make this app call other computers |

**Why it adds little here**

1. **Nobody to talk to.** The user has no second agent. The AI programs people use at a desk connect to tools with MCP. One secondary source from November 2026 says that Claude's programs have no A2A built in; I did not confirm this for every program.
2. **One task fits**, and MCP offers it already.
3. **It costs more.** It works over a network address, so it needs an open port, an Agent Card, and HTTPS once it leaves this computer. Text tasks need our AI calls.
4. **It is more dangerous.** The caller is a program whose own instructions we never see, possibly with nobody watching.
5. **The specialists inside this app do not need it.** They are functions in one program with a fixed list (phase-2, 7.2).

**Build it when all three are true:** a real second agent exists that speaks A2A 1.0; it needs a *task*, not a figure; and MCP has been in use long enough to know which limits are right.

## 10. Build steps

Each step is one commit and leaves the app working. Each runs the full suite, the eval gate, the type check and the build, and breaks its own safeguards one at a time in a copy. Tests use a fake model and make no connection beyond this computer. Sizes are rough changed lines with tests.

| # | Step | Tests | Needs first | Size |
|---|---|---|---|---|
| **X1** | The gate for results that leave: kinds, private columns, small groups, masking, size, clean text. No route yet | Marker text of each kind at each level; a result without kinds; policy not readable; group of 4 and of 5; filter on a private column; invisible characters, a forged fence, web addresses | **C1, C2** | M, 700 |
| **X2** | Tokens: table, Account page, workspace switch, audit entries | Shown once and only its hash stored; ended, wrong and foreign give the same answer; sign out everywhere; account deleted while in use; member removed; sixth token; viewer cannot turn the switch on | **A2, A3, A4, C2** | M, 800 |
| **X3** | `/outside/` routes for reading, with limits | **Every** route with the wrong kind of sign-in, both ways; owner, editor, viewer, former member, stranger; row rules with the app's checks switched off; 2 processes at a limit: exactly the limit; audit not possible: no result; a planted instruction arrives only as data | X1, X2 | L, 900 |
| **X4** | The bridge, and the page that shows how to connect | In memory with the package's own test client; a client of the older protocol; app not running; nothing extra on standard output; no connection except 127.0.0.1; no import from the app; descriptions equal the approved text | X3 | M, 500 |
| **X5** | `calculate` | Same figure as the page for the eval questions; plan that lists rows; unknown column; both calculations disagree: no answer; time limit; saved, and deleted with its dataset | X3 | M, 600 |
| **X6** | `search_document` | Same passages as the page; switch on *Figures*: refused; document being deleted; planted instruction and forged fence | X3 | S, 350 |
| **X7** | Metrics, explanation, approved brief, investigation | A draft never appears; values equal the page; right removed while the job runs; crash: not started again by itself; the fourth investigation of a day is refused | X3; **M2, K1, W1, W2**; for the investigation **P1, S5, R2** | M, 700 |
| **X8** | *Optional:* MCP over HTTP on 127.0.0.1 | Foreign `Origin` and `Host`; another address of this computer; missing, wrong and ended token; two processes | X4, and a client that needs it | M, 400 |
| **Y1** | *Optional:* A2A with one skill | Card holds no data; wrong version; every state; push refused; another person's task id | X7, and the three conditions of section 9 | L, 900 |

**Order:** S5, S6, A1 to A4, C1, C2 as already planned; then X1, X2, X3, X4, X5. X6 can follow at once. X7 can be split, and each part follows its Phase 2 step.

- **Smallest useful result: X1 to X5.** About 3,500 lines. It does not need Phase 2.
- **Everything X1 to X6 need is built** (section 12). When this was written, X1 still had to wait for the policy, and a token must name a workspace. Building tokens for persons first would mean changing and testing all of it twice.
- S6 is not strictly needed, because calls stand alone. But the limits must hold for all processes from the first day.
- `tests/api/test_route_coverage.py` must learn the second kind of sign-in: each route has exactly one of the two. The package test and the plain-wording test get entries for `outside`.
- X4 is the first step that installs something (`mcp`, in its own environment). You run that command yourself, after the versions are written down.

**You then test by hand:** one made-up file with names and an instruction in a cell; a real AI program; every level of the policy once; and ending the token while the program is open.

## 11. Questions

**All recommended answers were accepted on 23 December 2026.** Question 1 was widened: X6 is built too.

| # | Question | Accepted answer |
|---|---|---|
| 1 | Build MCP at all? | **Yes, X1 to X5, after C2.** It brings the checked figures to where people already ask, almost without AI calls |
| 2 | Build A2A? | **No, not now.** Look again when the three conditions of section 9 are true |
| 3 | Stdio or HTTP? | **Stdio only.** No open port and no OAuth. HTTP only if a program you use needs it |
| 4 | Which programs must work first? | **Claude Desktop and Claude Code**, then Cursor and VS Code. Tell me if you use another |
| 5 | Is it on or off for a new workspace? | **Off.** An owner turns it on, also in a personal workspace |
| 6 | May passages of documents leave? | **Only with the separate switch.** Documents hold the most text that nobody can mask completely |
| 7 | What about Strict? | **Names, types and counts, no figures.** This is what Strict already promises for the app's own AI |
| 8 | May the outside AI ask in words and use our AI calls? | **No.** It fills in the plan itself. Only investigations use our calls |
| 9 | May it list single rows? | **No, only summaries.** People open the page for rows |
| 10 | Is the rule for small groups only for datasets with private columns? | **Yes.** For all datasets it would make monthly tables useless |
| 11 | May a viewer use it? | **Yes, to read**, if the owner turned it on. Calculations need an editor, as they are saved |
| 12 | How long does a token live? | **30 days, at most 90.** Longer is easier, but it lies in a readable file |
| 13 | Does "Sign out on every device" end tokens too? | **Yes.** People use it when they are worried. The page says it before |
| 14 | Upload, index or clean from outside? | **Not in this design.** Later only with a confirmation inside this app |
| 15 | Which package? | **The official `mcp`, exact version, in its own environment.** The separate FastMCP is not needed for 12 tools |
| 16 | Should a calculation from outside be saved in the app? | **Yes.** It is the only way to compare the outside AI's words with the computed figure |

## 12. Compared with the code of `phase-2`

Checked on 23 December 2026 at commit `4295b65`. The design was written before steps S4 to B2 were on its branch.

| The design says | The code now | What follows |
|---|---|---|
| X1 waits for C1 and C2, X2 for A2 to A4 | S5, S6, A1 to A4, C1, C2, B1 and B2 are built | X1 to X6 can be built in order |
| The gate of C1 gets a second side | The gate (`llm/gate.py`) knows only the app's own AI calls. Its kinds are question, columns, values, results, document | The second side is in the new package `outside`, with kinds of its own: names, counts, figures, document text. The own AI calls stay as they are |
| `workspace_policy` + `outside_ai` | The table has level, backup, high_risk and viewers_download. A workspace without a row has starting values from the function `ast_policy()` | The new column gets its starting value there too: *off* |
| One migration | The last one is 0019 | Three small ones, one for each step that needs it, from 0020 on |
| Nothing about files with a high personal-data report | With *ask*, such a file waits until a person says yes to it (C2). With *refuse* it is never sent | **The same for outside programs, and never less strict.** Turning the switch on ends every yes given before, because those were for the app's own AI only |
| A paused account ends a call | Pausing exists (B2) and takes away every role | Checked with the token, with the same answer as for a wrong one |
| Private columns: recognised or marked | Recognised by their name; cells with an email or phone number are masked one by one | For outside programs a column whose *content* looks personal is private too. Otherwise it could be counted person by person |
| Smallest and largest value are refused | The plan also has a median, which with an odd number of rows is one person's value | The median is refused there too |
| A group needs 5 rows | A group of 5 rows can have only one filled cell in the column that is averaged | At least 5 filled cells are needed as well. A filter that leaves *out* 1 to 4 rows is refused, because the difference to the total would show them |
| Saved answers: the table is given again through the gate | A saved answer can be a list of rows, and join results are | Only summaries are given (answer 9). For the others: title and link |
| `calculate` accepts plans that summarise | Grouping by many columns lists rows in all but name | At most 3 columns to group by |
| 1 calculation at a time for each person | Work locks count for all processes (S2) | They are used for this |
| The Account page | Privacy is on the Workspace page since C2 | The owner's switch is there, the tokens are on the Account page |

**After the merge with the metrics pages.** X7 is not built, so nothing of metrics, briefs, alerts, dashboards, investigations or the memory leaves, also not through saved answers. The rules for private columns and small groups count for all files of a regular table together (`docs/build-report-mcp.md`, "Merge with the metrics pages").

## Sources

Read on 23 December 2026.

- MCP 2026-07-28: [changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio), [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization), [its security](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/security-considerations), [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools), [security best practices](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices), [tasks extension](https://modelcontextprotocol.io/extensions/tasks/overview). Read as source files in the [official repository](https://github.com/modelcontextprotocol/modelcontextprotocol)
- MCP Python package: [PyPI](https://pypi.org/project/mcp/), [repository and guides](https://github.com/modelcontextprotocol/python-sdk) (connecting programs, authorization, older clients, what is not supported)
- [Claude Code: MCP](https://code.claude.com/docs/en/mcp)
- A2A: [specification 1.0.1](https://github.com/a2aproject/A2A/blob/v1.0.1/docs/specification.md), [A2A and MCP](https://github.com/a2aproject/A2A/blob/main/docs/topics/a2a-and-mcp.md), [use in companies](https://github.com/a2aproject/A2A/blob/main/docs/topics/enterprise-ready.md), [Python package](https://pypi.org/project/a2a-sdk/)
- Which programs speak A2A, secondary and not confirmed: [Upsy guide](https://upsy.ai/guides/a2a-protocol)
- [OWASP: MCP security cheat sheet](https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet), seen as a search summary only
