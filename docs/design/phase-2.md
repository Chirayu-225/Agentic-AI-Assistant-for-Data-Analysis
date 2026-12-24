# Design: Phase 2, autonomous BI

Status: **accepted on 23 December 2026 with all 16 recommended answers of section 14, and being built on branch `phase-3`.** What was built and how it was checked is in [the build report](../build-report-phase-2.md). Written on 23 December 2026 from branch `phase-2` at commit `f0671cc`, when the queue was not finished; section 2.1 says what is different in the code now. This continues `docs/design/scale-enterprise.md`; step names S, A, C and B are from its section 8. Limits: this computer only, no Docker, free tools and free tiers only.

*Measured* means tried on this computer with made-up numbers. *Start value* means a first guess that can change.

## 1. In short

| Part | What a user gets | AI calls |
|---|---|---|
| **Metric catalogue** | "Net revenue" is defined once, in words everyone can read, and is computed the same way everywhere | 0 to compute; 1 or 2 to define by typing |
| **Monitoring and alerts** | When newer data arrives, every watched figure is computed, compared and marked if something is wrong | 0 |
| **Why did it change, forecast** | Where a change comes from, in parts that add up exactly; the next few periods with an honest range | 0; 1 for a written summary |
| **Weekly brief and dashboards** | A draft every Monday. A person approves it before the team sees it. Pinned figures update by themselves | 0 or 1 a week |
| **Memory and specialist agents** | The team's rules and words are remembered after someone confirms them. A question like "why did revenue fall?" runs several checks in one go | 0 for memory; at most 3 for an investigation |

**The main rule: code computes, the model only chooses and phrases.** The model never writes a figure. Everything works with zero AI calls; text is then made from templates.

**Order:** metrics, monitoring, explanation and forecast, brief and dashboards, memory, agents. The pure calculations came first. Everything with a table waited for workspaces (A2), which are built now.

**Three things to know first:**

1. **Groq's published limits are lower than this app assumes.** Its page now lists 10 requests a minute, **100 a day**, 8,000 tokens a minute and 200,000 a day for each of the two models used here. The app's cap is 400 calls a day. See section 8.
2. **Nothing tells the app that newer data exists.** Each new file is a separate dataset, and database passwords are never kept. Monitoring first needs a "regular table" (section 3.1).
3. **The app only works while it runs.** A brief due while the computer is off is made at the next start, once.

## 2. What exists and what is missing

| Already there, reused | Where |
|---|---|
| A closed query language, computed by DuckDB and again by pandas; a difference withholds the answer | `analysis/query_plan.py`, `analysis/plan_verify.py` |
| A check of figures in AI text | `analysis/insight_verifier.py` |
| Saved results with their sources, so deleting a dataset deletes what was made from it | `results`, `result_sources` |
| Versions that never change, row rules, audit chain, shared limits, locks between processes | migrations 0002 to 0009, `storage/work_locks.py` |
| Chart layout and colours made by code | `analysis/chart_layout.py`, `chart_colours.py` |

| Missing | Consequence here |
|---|---|
| Plans have no weeks or months, and no "A divided by B" | Period columns and ratios are added in code (3.2) |
| A saved answer does not keep its plan | A pinned answer cannot update; only metrics can (6.2) |
| The figure check accepts long figures within 1%, and any matching figure in the evidence | Good for one finding, too loose for a brief: there the model writes no figures at all (6.1) |
| Files over 50 MB are not loaded into pandas, so there is no second computation | Not allowed for metrics at first (question 3) |
| The queue draft knows only documents: `kind` allows one value and `document_id` is required | S5 has to widen it (section 11) |

### 2.1 Checked against the code again before building (commit 4295b65)

S5 to S7, A1 to A4, C1 to C3, B1 and B2 are built. This changes the design as follows:

| In this design | In the code now | What the build does |
|---|---|---|
| S5 has to widen the queue | A job can be about a dataset or about nothing, and has a small `settings` field with ids and words | New kinds of work only; no new columns for regular tables or briefs |
| Migrations take the next free numbers | 0011 to 0019 are used, and the work on outside AI programs uses the numbers from 0020 in another branch at the same time | Numbers from 0030. The number check allows this one gap |
| Workspaces, roles and policy are planned | Built: members, roles, row rules, erase functions, the gate with its kinds of content | Every new table has the same rules; the gate gets two more kinds |
| One limit of 400 calls for everybody | The same | 90 a day for each main model on top (P1), until the real limits of the account are known |
| The backup has no known limit | The same | Its calls are counted under its own name, without a limit |

## 3. Metric catalogue

### 3.1 Regular tables

A **regular table** is a named place for data that comes again, such as "Sales". It points at one current dataset. After an upload the page asks: *"Is this newer data for Sales?"*

- **Each file replaces the one before** and holds the whole period. Adding only new rows is not offered at first: overlapping files would count rows twice.
- Before the switch, code checks that every column used by a metric is there with the same type. Otherwise the new file is **held**, the old one stays current, and the page says which column is missing.
- **Cleaning does not carry over.** If the old file was changed by the Data Quality Agent, a fill or "divide by 1000", the new file is held until someone confirms. Without this, a scale fix would look like a 1000-fold jump.
- The user confirms *"Data is complete up to [last date in the file]"*. Only periods that ended by then are compared, so half a week never looks like a fall.
- **Optional (step M4):** a Google Sheet shared by link is fetched once a day. MySQL and PostgreSQL stay by hand, because their passwords are never stored.

### 3.2 What a metric is

| Field | Example |
|---|---|
| Name, description, unit | Net revenue, ₹ |
| Calculation | sum of `amount`; or a ratio of two such calculations |
| Filters | `status` is not "Cancelled" |
| Date column | `order_date` |
| Better when | higher, lower, neither |
| May be split by | region, product (chosen by the user, 2 to 50 values each) |

- Allowed: count, count distinct, sum, average, min, max, median, and ratio. No free formula and no code.
- **Three ways to define one:** a form (0 calls), typing "revenue without cancelled orders" (1 call, 2 if the first reply is refused), or "Suggest metrics" (1 call for up to 8). A suggestion counts only after a person saves it.
- The page shows the definition as a sentence **made by code**, with the value for the last period, before saving.
- A change makes a new version. Old values keep the version they came from, and a chart marks the point.
- When a question names a saved metric, the plan may say `{"metric": "Net revenue"}` and code inserts the definition. The answer says *"Uses your definition of Net revenue, version 2."*
- Columns recognised as personal cannot be used for splitting.

### 3.3 How it is computed

1. Read the exact stored version, checked by its SHA-256.
2. Add a period start (day, week from Monday, month) in code. A table that already has a column with that reserved name is refused.
3. Build a normal plan and run it through `query_plan` and `plan_verify`.
4. Because both engines would share the period column, it gets **its own second check**: pandas and DuckDB's `date_trunc` must agree for every date in the file.
5. For a ratio, both parts are verified first, then divided. A zero below the line gives "not available", never 0.
6. Store the value with its version, number of rows and check status. A value that failed a check is not shown, compared or sent.

Rows without a date are counted and named: *"12 rows have no date and are in no week."*

## 4. Monitoring and alerts

**What a user sees.** A *Monitor* page: each watched figure (KPI) with its value, change, target and a small line. A badge in the header counts open alerts. No email and no message leaves the app.

**When checks run:** when a regular table gets newer data, when its current version changes, and once a day for "data is late".

| Alert | Rule |
|---|---|
| Limit | above or below a number |
| Change | more than x% against the period before, or the same period last year |
| Unusual | outside median ± 4 × 1.4826 × MAD of the last 12 comparable periods. MAD is the median distance from the median |
| Late | no newer data by the expected day |
| Broken | a column is missing or a check failed |

- **"Unusual" and false alarms.** *Measured* on random numbers with no real change: 12 periods and a factor of 4 gave a false alarm in 1.5% of checks. Ten weekly KPIs would give about 8 a year. With 8 periods and a factor of 3 it was 7%. If the spread is 0 or there are fewer than 12 periods, the page says so and there is no such alert.
- One alert for each rule and period, enforced by the database. It is not repeated while the figure stays outside.
- A percentage from 0, or from a negative number, is not shown; the plain difference is.
- If newer data changes an old period, the alert says *"This value was revised from 410 to 432."*
- An editor marks an alert as seen or closed, with an optional note.

## 5. Why it changed, and what comes next

### 5.1 Why did it change

First **"Is it the data?"**, then **"Where is it?"**. Both are code.

**Is it the data:** row count against usual, repeated rows, more blanks, rows without a date, new spellings of a known value, a changed definition or cleaning step.

**Where is it,** for each split the metric allows:

- **Sum and count:** part = value now − value before. The parts must add up to the whole change.
- **Average and ratio,** where `w` is a group's share of the lower number, `r` its rate and `R` the total rate, with 0 = before and 1 = now:
  - rate effect: `w1 × (r1 − r0)`, the group itself changed
  - mix effect: `(w1 − w0) × (r0 − R0)`, the group became larger or smaller
  - a new group: `w1 × (r1 − R0)`; a group that ended: `−w0 × (r0 − R0)`
  - *Measured*: in 20,000 random cases the parts added up to the change, with an error below 10⁻¹⁴. It is refused when a total is 0 or a weight is negative.
- **Count distinct, median, min, max:** groups are shown side by side without "contributed", because such parts do not add up.
- Splits are ranked by how much of the movement their three largest groups hold. A split with very many groups is not offered. Blank values are a group of their own.

**The page always says:** *"This shows where the change is, not what caused it."* Words such as "because" and "caused by" are not used.

### 5.2 Forecast

- **Methods:** last value; same period last year or last week; mean of the last 4; straight drift; simple smoothing. Written with numpy, no new package.
- **Choice:** each method is tried on past periods using only what was known then ([rolling origin](https://otexts.com/fpp3/tscv.html)). A method must beat the simple one by at least 5%, otherwise the simple one is used. The page shows the typical past error.
- **Range:** about 80%, from real past errors. The method is chosen on the earlier half of the tests and the range is taken from the later half, so it is not judged on the data that chose it. *Measured* on made-up series without a yearly pattern: the true value was inside in 78% to 87% of cases, for 26 to 104 periods. The yearly method still has to be measured in P3.
- **How far:** up to 4 periods, and only distances with at least 6 later errors. That needs 23 finished periods for one step and 26 for four. A yearly pattern needs 36 months.
- **Refused** with too few periods, gaps, or a definition change in between. After a sudden change of level the range is wrong, so the page says that it assumes the future behaves like the past.
- Forecast parts of a sum are not added up, and a figure that cannot be negative is cut at 0.

## 6. Weekly brief and dashboards

### 6.1 Brief

**What a user sees.** On Monday at 08:00 a draft with: watched figures against last week and target, open alerts, where the largest changes are, forecast, and remarks about the data. An editor or owner reads it, changes text if needed, and approves or rejects it. Only then do viewers see it.

**If last week's data is not there yet**, no draft is made from half a week. The page says what is missing, and the draft is made as soon as newer data arrives. The next Monday starts a new week.

**How the text is made:**

1. Code computes all facts and gives each a name.
2. Code writes a complete brief from templates. This is always available.
3. If the policy and limits allow, **one** call asks for a summary of up to 5 sentences. The model gets named slots, not figures, and writes `{revenue.name} {revenue.change} compared with the week before`.
4. Code refuses a sentence with a digit, a number word, an unknown slot, slots of two different facts, or words for direction, size or cause ("rose", "doubled", "because"). The slot itself says "fell by 4.2%", so the direction is computed too.
5. A refused sentence is dropped, never repaired by another call. If none is left, the template stays.

**Approval:**

- It counts for exactly the text and facts that were shown (SHA-256). If data changed meanwhile, approval is refused and a new draft is made.
- An approved brief never changes. A correction is a new revision, and the old one says "replaced".
- Figures typed by a person are marked *"typed by Asha, not computed"*.
- No agent, job or administrator can approve. A draft that nobody approves ends after 14 days.
- PDF is made in the browser as today. A viewer may download only if the policy allows it. Nothing is sent anywhere.

### 6.2 Dashboards

- Up to 5 pages for each workspace, with up to 12 tiles each (*start values*).
- **Metric tile:** value, change, line, optional forecast. It updates when newer data arrives, with no AI call. The chart is built by code.
- **Pinned answer or chart:** a picture of that day with its date and version. It does not update, and says so. *"Turn into a metric"* is offered when the answer came from a plan. For this, new answers also save their plan.
- A tile that cannot be computed shows why and never the last good value without its date.

## 7. Memory and specialist agents

### 7.1 Memory

| Kind | Example | Used by |
|---|---|---|
| **Word** | "turnover" means *Net revenue* | code, before any call |
| **Rule** | for Sales, leave out rows where `is_test` is true | code, as a filter, shown with every answer |
| **Note** | "The south office opened in March" | sent as text with a question |

- **Nothing is learned silently.** A person presses *"Remember this"* and sees exactly what is saved. An agent can only suggest.
- At most 50 entries, 300 characters each. At most 1,500 characters go with one question. Code selects them by matching words.
- An entry with recognised personal data is refused.
- Every answer shows *"Used 1 rule and 1 note"* with a link. A rule can be switched off for one question.
- Editors add entries and see who wrote each; viewers only read. Members do not see each other's personal workspace.

### 7.2 Specialist agents

An agent here is **a fixed job description: which functions it may use, how many calls it may spend, and what it returns.** Agents do not chat with each other; they pass checked facts. With 100 calls a day for each model, a free conversation between agents would not work.

| Specialist | May do | AI calls |
|---|---|---|
| Data checker | Compare the new file with the old one | 0 |
| Metric specialist | Turn words into a definition or plan | 1, or 2 for a definition |
| Monitor | Compute values, open alerts | 0 |
| Analyst | Split a change into parts | 0 |
| Forecaster | Test methods, give a range | 0 |
| Writer | Phrase given facts with slots | 1 |

**Investigation.** The user asks *"Why did revenue fall last week?"*

1. Rules look for a known metric, a period and a kind of question. If that is not enough, one call picks from a fixed list (code model).
2. The steps run: data checker, monitor, analyst, forecaster if asked. At most 8 steps, 120 s and 3 calls in total.
3. The writer phrases the result with slots, or the template does.
4. The page shows every step, what it used and what it found. The result is in History.

No agent can approve, delete, invite, save memory, change a metric, policy or limit, or read another workspace. These functions are not in its list, and the database asks for the role of the person as well.

## 8. AI calls and cost

Money: **0**. The limited thing is calls.

**What the provider allows.** Groq's page (read 23 December 2026) lists for `gpt-oss-120b` and for `gpt-oss-20b`: 10 requests a minute, 100 a day, 8,000 tokens a minute, 200,000 a day, for the whole organisation. It calls these the base limits of the *Developer* plan and shows no free-plan row, so **please check your own numbers** on the limits page of your Groq account. For the Gemini backup I found no published free number for the Flash text model; AI Studio shows yours.

**One workspace with 10 KPIs, for a week.** *Typical* is an estimate; *most* follows from the limits in this design.

| Work | Model | Typical | Most |
|---|---|---|---|
| Values, alerts, breakdowns, forecasts, dashboards, memory | none | 0 | 0 |
| Weekly brief | chat | 1 | 1 |
| "Write it again" (at most 3 for each brief) | chat | 0 | 3 |
| Investigations: 5 typical, 10 at most | code | 5 | 20 |
| | chat | 5 | 10 |
| Written summary of one change: 3 typical, 10 at most | chat | 3 | 10 |
| New metrics by typing: 2 typical, 5 at most | code | 2 | 10 |
| **Total** | | **16** | **54** |
| of these, chat / code | | 9 / 7 | 24 / 30 |

- Suggesting metrics for a new table costs 1 more call, once.
- **Without anybody asking, the app makes at most 1 call a week for each workspace.**
- Tokens: a brief is limited to about 2,500 in and 1,000 out (*start value*), to stay under 8,000 a minute. Ten investigations are roughly 60,000 a week.
- Memory adds no calls but up to about 400 tokens to a question.

**Rules for the budget**

- Every call counts for a person. An automatic brief counts for whoever switched it on. If that person leaves or loses the role, the schedule stops and an owner is told.
- An automatic call is made only if at least 20 calls are left today for that model. Otherwise the brief uses templates.
- **New:** calls are also counted for each model, with a start value of 90 a day. Today only one total of 400 is counted, so the provider would refuse long before the app does.
- A crash never repeats an AI call. The brief notes "call made" before it asks, and falls back to templates after a restart.

## 9. Numbers computed and checked in code

| Number | Check | If it fails |
|---|---|---|
| Metric value | DuckDB and pandas agree; sanity rules hold | Not shown, "broken" alert |
| Period of each row | Two date functions agree for every date | The same |
| Ratio | Both parts verified; the lower one is not 0 | "Not available" |
| Change and percentage | Computed again from the two stored values | Not shown |
| Groups of a sum or count | Add up to the total, blanks included | Breakdown withheld |
| Parts of a change | Add up to the change (relative 10⁻⁹) | Breakdown withheld |
| Limits, target, unusual band | From stored values only; the band is stored with the alert | No alert, reason shown |
| Forecast and range | No later value used; the simple method was compared; enough tests | No forecast, reason shown |
| Figures in a brief | Inserted by code from named facts | Sentence dropped |
| Approved brief | SHA-256 equals what the approver saw | Approval refused |

**What this does not prove:** that a definition is what the team means, that the data are right, or that a split is the cause. Two engines agree on a wrong definition too. That is why a person confirms each definition and each brief.

## 10. Database

New migrations are numbered from 0030 (see 2.1). Every table has `workspace_id`, the row rules of A2, and links that include the workspace.

```
feeds              id, name, dataset_id (current), complete_to, expected_every, drive_link, created_by
feed_files         feed_id, dataset_id, added_by, added_at, complete_to, state (held, current, replaced), held_reason
metrics            id, feed_id, name, current_version_id, archived_at, created_by
metric_versions    id, metric_id, version_no, definition (json), created_by, created_at             never changed
metric_values      metric_version_id, dataset_version_id, period, period_start, value, rows_used, status, computed_at
kpis               id, metric_id, period, target
alert_rules        id, kpi_id, kind, settings (json), enabled
alerts             id, rule_id, period_start, facts (json), state (open, seen, closed), note, handled_by, handled_at
schedules          id, kind, weekday, at_time, time_zone, next_due, run_as, enabled
briefs             id, week_start, revision, state (draft, approved, rejected, expired, replaced),
                   facts, text, sha256, ai_call (none, made), decided_by, decided_at
brief_sources      brief_id, dataset_id, version_id
dashboards         id, name, position
dashboard_tiles    id, dashboard_id, metric_id or answer_id or result_id, settings (json), position
memory_entries     id, kind (word, rule, note), feed_id (or none), content (json), enabled, created_by
usage_models       day, model, calls                                                               no person, no workspace
```

**Changes to existing tables**

- `jobs`: kinds `check_feed`, `make_brief`, `investigate`, `fetch_feed`; `document_id` may be empty; ids for a regular table or brief; a unique key such as "brief, workspace, week", so two workers cannot make it twice.
- `results.kind`: also `explanation` and `investigation`. They then get History, sources and deletion as they are today.
- Audit: metric changed, rule changed, alert handled, brief approved, memory changed, investigation run. Ids and counts in the body; names only in the part that can be erased.

**Rules**

- `metric_values` is unique for metric version, dataset version and period. Repeating a check changes nothing.
- `alerts` is unique for rule and period; `briefs` for week and revision, with only one approved for each week.
- An approved brief refuses every change except "replaced" and the removed name of a deleted account.
- Approving is a database function that checks the role, the state and the hash in one transaction.

**Deleting**

| Deleted | What goes with it |
|---|---|
| A dataset | Its values, alerts, explanations and investigations, **and every brief that used it**, as with reports today. The confirmation counts them. The regular table stays, without a current file if this was it |
| A regular table | Its metrics, KPIs, alerts, tiles, rules and notes. The datasets stay |
| A metric | Its versions, values, KPIs, alerts and tiles. Approved briefs stay, with the name as it was |
| A saved answer | Its tile |
| A workspace | Everything |
| An account | As in 4.4 of the scale design. Its schedules stop |

Each has an erase function that checks the role. The app still has no direct DELETE right.

**In the code.** New packages: `metrics` (definitions, periods, values, breakdown, forecast), `monitoring` (regular tables, rules, schedules), `briefs`, `agents`. Each may use only the ones named before it, plus the existing lower packages. `jobs` and the API call them. Routes go in a file of their own, because `api.py` has over 1,800 lines. The package test and the route test get the new entries.

## 11. What it needs from the queue, workspaces and policy

**Queue**

- S5 must allow jobs that are not about a document. It is best agreed with whoever builds S5 before migration 0011 is written.
- The worker looks once a minute for schedules that are due, adds the job and moves `next_due` in one transaction. After a long pause only the latest one is made, not every missed week.
- Automatic jobs wait behind jobs that people started, but never for more than 15 minutes (*start value*). Checks for one regular table are one job, however many metrics it has.
- Checks and calculations may be repeated after a crash. An investigation is marked interrupted, with a button.
- Finished jobs are removed after a day in the current draft, so results never live in `jobs`.

**Workspaces**

| | Viewer | Editor | Owner |
|---|---|---|---|
| See metrics, monitor, dashboards, approved briefs | yes | yes | yes |
| See drafts and memory | memory only | yes | yes |
| Define metrics, KPIs, alerts, tiles, memory; handle alerts | no | yes | yes |
| Ask for an investigation | no | yes | yes |
| Approve a brief | no | yes | yes |
| Switch on a schedule or a daily Drive link | no | no | yes |

**Policy**

| Level | What works |
|---|---|
| **Standard** | Everything. Group names go masked where they look personal; slots go instead of figures |
| **Strict** | Metrics by typing or suggestion, from column names only. Brief, explanations and investigations use templates. Notes are not sent |
| **No AI** | All calculations, alerts, forecasts, dashboards and template briefs. Metrics by form |

- New kinds of content for the gate of C1: *workspace note* and *metric definition*. A definition can hold a value from a cell in its filter, so under Strict the filter values are left out.
- Level, role and limit are read when the call is made, not when the job was queued.

## 12. Threats

| Threat | Protection | What is left |
|---|---|---|
| A cell, column name or note tells the model to do something | Text is fenced as data; the model can only return a plan, a choice from a list or a sentence with slots; each is checked | A poorly chosen but valid plan. The definition is always shown |
| One member's note misleads everybody's answers | Author shown, use shown with each answer, can be switched off; rules are filters, not text | A believable false note |
| A wrong figure in a brief | Slots, two computations, approval | A wrong definition or wrong data |
| Someone approves something other than what they read | Hash of the exact text and facts | Approving without reading |
| An agent does more than it should | Fixed list of functions, role checked in the database, limits on steps, time and calls | Mistakes in one of those functions: each is tested |
| A scheduled job uses rights that were taken away | Role read again at every step; schedule stops | A call that has already left |
| Two workers make two briefs or alerts | Unique keys in the database | None known |
| A loop uses up all AI calls | 0 calls for checks, 1 automatic call a week, calls counted for each model | A person using up their own limit |
| A small group shows one person's data | Personal columns cannot split; groups under 5 rows are joined as "small groups" before anything goes to the AI | Members see small groups in the app, as they can open the data |
| A shared Drive link is copied or changed | Owner only; shown shortened; never logged; only Google addresses, as today; a file with other columns is held | Anyone with the link can read the sheet anyway, and its owner can change values |
| A bad file makes false alerts | Held on missing columns or changed cleaning; "is it the data?" comes first | Plausible wrong values |
| Too many alerts, so nobody looks | One for each period, strict start values, false alarms measured | Badly chosen limits |
| A deleted file lives on in a brief or tile | Sources recorded; deletion follows them | PDFs that were already downloaded |
| A very large table or many metrics block the computer | 50 MB and 50 metrics for each table (*start values*), one job at a time, time limit | A slow check |

## 13. Build steps

Each step is one commit and leaves the app working. Each runs the full suite, the eval gate, the type check and the build, and breaks its own safeguards one at a time in a copy. All tests use a fake model. Sizes are rough changed lines with tests.

| # | Step | Tests | Needs first | Size |
|---|---|---|---|---|
| **P1** | Calls counted for each model | 2 processes at the limit: exactly 90; a reply from the backup counts for the backup; midnight | **S1** (built) | S, 250 |
| **P2** | Pure calculations: periods, metric values, ratio, breakdown. No table, no page | Year change, week 53, leap day, times, blanks, negative and zero totals, new and ended groups; parts add up in 10,000 random cases; a wrong period function is noticed | nothing | L, 900 |
| **P3** | Pure calculations: unusual band and forecast | No later value is ever read (change the future, the forecast stays the same); range holds 75% to 90% on made-up series; every reason to refuse | nothing | M, 600 |
| **M1** | Regular tables: tables, "newer data" on upload, held files | Missing column, other type, cleaned before, same file twice, two uploads at once, delete the current file | **A2**, A4 | L, 900 |
| **M2** | Metric catalogue with the form, versions, values | Every role and a stranger; two versions; a damaged file; value equals P2; erase leaves nothing | M1, P2 | L, 1,000 |
| **M3** | Metrics by typing, suggestions, metric names in questions | Refused replies, unknown columns, marker texts of personal data; eval gate unchanged | M2, **C1** | M, 600 |
| **K1** | Checks as jobs, KPIs, alerts, Monitor page | Two workers, one alert; crash in between; revised value; no AI call is made | M2, P3, **S5**, **A3** | L, 1,000 |
| **K2** | Schedules, and the "late" alert, which needs a daily check | Clock moved, late data, computer off for 3 weeks, two workers, person removed | K1, **S6** | M, 400 |
| **M4** | Daily Drive link (optional) | Login page, other host, too large, other columns, link never in a log | K2 | M, 400 |
| **W1** | "Why did it change" and forecast on the page, templates only | Page figures equal P2 and P3; words of cause do not appear; refused cases give a reason | K1 | M, 700 |
| **D1** | Dashboards, pinned answers, plan saved with an answer | Tile after newer data, broken metric, deleted answer, viewer cannot change | M2, A3 | M, 700 |
| **W2** | Brief from templates, approval, history | Changed after viewing; two approvals at once; viewer direct request; nobody approves; delete a source | K2, W1 | L, 900 |
| **W3** | The one AI call in brief and explanations | Digits, number words, false direction, unknown slot, mixed facts, crash after the call, no calls left, Strict and No AI | W2, P1, **C2** | M, 600 |
| **R1** | Memory | Personal data refused; a planted instruction; rule on and off; order of rules; deletion | M3, C2 | M, 700 |
| **R2** | Investigations with specialists | Fixed list of functions; limits on steps, time and calls; role removed halfway; answers without AI | W3, R1 | L, 900 |

**Can start now, beside the other session:** P2 and P3. They add new files and touch only the package test. P1 changes `llm_provider.py` and `usage.py`, so it is better after S4 is committed.

**Why wait for A2.** A1 renames `user_id` to `workspace_id` in every table. Tables built before that would have to be changed and tested twice.

**Smallest useful result:** P2, P3, M1, M2, K1, W1. It gives metrics, alerts (except "late"), explanations and forecasts, with no AI call at all. It still needs S5 and A1 to A4 first.

**Earliest order:** S5, S6, A1 to A4, C1, C2, then M1 onwards. P1 to P3 fit in between. The dashboard for administrators (B1, B2) is not needed for Phase 2.

**A test set for the calculations** is kept in the project: three made-up tables with changes planted on purpose (a region that falls, a mix effect, repeated rows). The expected figures are written down before the code.

**You then test by hand:** two made-up weekly files, one KPI of each alert kind, one brief from draft to approval with a second account as viewer, and once with *No AI*.

## 14. Questions

**Decided on 23 December 2026: all 16 recommended answers are accepted.** For question 1: 90 calls a day for each model until the real limits are given (setting `LLM_MODEL_DAILY_LIMIT`).

| # | Question | Recommended answer |
|---|---|---|
| 1 | What are the real Groq limits of your account? | **Look them up before P1.** Use 90 a day for each model until then |
| 2 | Does newer data replace the old file, or add to it? | **Replace.** Adding can follow, with a rule for overlapping rows |
| 3 | Metrics on files over 50 MB? | **Not at first.** They would have no second computation |
| 4 | Wait for workspaces, or build for single users first? | **Wait for A2**, and build P2 and P3 now |
| 5 | Fetch a shared Google Sheet every day? | **Yes, as the optional step M4.** Without it, someone has to upload for monitoring to work |
| 6 | Keep database passwords for automatic refresh? | **No.** It would break the present promise |
| 7 | Where do alerts appear? | **In the app only.** No free mail service is part of this app |
| 8 | Day, time and time zone of the brief? | **Monday 08:00, Asia/Kolkata**, for the week from Monday to Sunday. Can be changed |
| 9 | Who may approve a brief? | **Any editor or owner**, also of their own draft. A rule for a second person can be a switch later |
| 10 | Does deleting a dataset delete the briefs that used it? | **Yes**, as with reports today. The confirmation says how many. The other way keeps deleted data alive in briefs |
| 11 | May the app make AI calls without being asked? | **One a week for each workspace**, and only after an owner switches it on |
| 12 | May the app save memory by itself? | **No.** It suggests; a person saves |
| 13 | Real conversations between agents? | **No.** Fixed steps with at most 3 calls. Free chats would use up 100 calls quickly and are hard to check |
| 14 | A forecasting package such as statsmodels or Prophet? | **No.** Five simple methods in numpy, compared honestly. A package can be added if it wins the same comparison |
| 15 | Different financial years or weeks from Sunday? | **Not at first.** Calendar months and weeks from Monday |
| 16 | If time is short, what goes first? | **M4, then R2, then R1.** The smallest useful result is in section 13 |

## Sources

- [Groq: rate limits](https://console.groq.com/docs/rate-limits), read 23 December 2026
- [Gemini API: rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) and [additional terms, version of 20 November 2025](https://ai.google.dev/gemini-api/terms-archive/terms_11_20_25) (the terms as cited in the scale design)
- [DuckDB: date functions](https://duckdb.org/docs/stable/sql/functions/date.html): `date_trunc('week', …)` starts on Monday
- [Forecasting: Principles and Practice, 3rd edition: rolling origin](https://otexts.com/fpp3/tscv.html)
- In the repository: `docs/design/scale-enterprise.md`, `docs/design/login-persistence.md`, migrations 0002 to 0009, and the unfinished S4 files
