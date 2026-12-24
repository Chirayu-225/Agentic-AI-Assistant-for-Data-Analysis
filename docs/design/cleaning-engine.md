# Design: one cleaning pipeline that never changes a meaning in silence

Status: **accepted on 24 December 2026: all 16 recommended answers of section 20.** What is built, and where it differs from this text, is in [the build report](../build-report-cleaning.md).

> **Checked against the code before the build** (branch `phase-2`, commit `7f6364f`, both branches merged). The proofs, the line of section 2 and the benchmark score are still right. Three things differ: the fault in `_category_key` was not corrected yet, so it is part of step 1; the MCP code is in this branch now, so step 10 can be built; new migrations start at `0042`.

Written from branch `phase-3` in `AST-phase3`. The MCP code was read on branch `phase-2`, because it is not in `phase-3`. Paths are relative to `AST 2.0/`. *Start value* means a first guess that can change.

Contents: 1 In short · 2 Today · 3 Silent changes, with proofs · 4 The pipeline · 5 Operations · 6 Automatic or approval · 7 Review · 8 Apply, verify, undo · 9 No silent failure · 10 Detection · 11 Numbers, money, dates · 12 Regular tables · 13 Who says that fixes wait · 14 Model help · 15 File size · 16 Quality measures · 17 What is kept · 18 Existing code · 19 Build steps · 20 Questions and accepted answers · 21 Limits

## 1. In short

Today the app has several cleaners that do not share rules: the rule cleaner, the structure repair, the value repairs of the agent, code written by the AI, the fills and the scale review. Some ask, some do not. Answers never say what was cleaned.

The design is one path for all of them:

**detect → propose → review → apply → verify**

Six decisions carry the design:

1. **Read every cell as text first.** Today pandas guesses types before cleaning starts, so some values are lost before any rule can see them (`00123` becomes 123).
2. **A fix is data, not code.** It is one operation from a closed list, with parameters, evidence and an exact predicted effect. The cleaned table is always `raw file + list of operations`.
3. **Two possible readings means a question.** A rule may act alone only if there is one reading, nothing is lost and it can be undone.
4. **A second, separately written computation checks the result.** If it differs from the prediction, or cannot run, nothing is saved.
5. **Approved fixes become a recipe** of a regular table. The next file with the same layout and formats needs no review.
6. **Waiting is visible.** Answers, metrics, alerts and MCP say how many fixes wait and whether they touch the columns used.

Most of the contracts already exist in `data_cleaning/clean_schema.py`, but only tests import that file. No new library is needed.

**Build first:** step 1, which stops the proven silent changes of section 3.

## 2. Today

### How data reaches an answer

| Step | What happens now | Where |
|---|---|---|
| Upload | The file is stored as it came. Limit 200 MB (`MAX_UPLOAD_MB`) | `storage/local_store.py` |
| Read | pandas guesses types. Up to 5 MB, a structure repair may run | `ingestion/file_reader.py`, `data_cleaning/stage0_bridge.py` |
| Rule cleaning | Runs again on each read that is not cached. Its log is thrown away when a question is answered | `data_cleaning/cleaning.py`, `analysis/analysis_service.py` |
| Agent | On request: value repairs without approval, fills, then 2 or more AI calls. The AI writes pandas code | `data_cleaning/cleaning_agent.py`, `value_validators.py` |
| Versions | Version 1 is the raw file. Each later step saves a full Parquet file with a SHA-256. The operations are not saved, and there is no undo | `storage/versions.py` |
| Regular tables | A newer file is held if a used column is missing or has another type, if the old file was cleaned and this one was not, or if its dates are older or start later | `monitoring/arrivals.py` |
| Questions, metrics, alerts | All read the current version, or the rule-cleaned raw file if there is none | `analysis_service.py`, `metrics/source.py`, `monitoring/watch.py` |
| MCP (`phase-2`) | Reads the same table, with the same rules. Refuses files over 50 MB | `outside/files.py`, `outside/calculate.py` |

### Today's benchmark score

Run on 24 December 2026: the present cleaning benchmark, **dev split, full profile, 15 files, 795,906 cells**. No AI model. Output went to a temporary folder. The generated data matched the committed manifest.

| Measure | `legacy` (rule cleaner) | `stage0` (new reader) |
|---|---|---|
| Files that crashed | **5 of 15** | 0 |
| Precision of all changes | **33.4%** (4,370 of 13,092) | 100% (14,476 of 14,476) |
| Correct cells made wrong | **8,722 of 701,475 (1.2%)** | 0 |
| Cells equal to the truth, before → after | 89.9% → **89.2%** | 89.9% → **91.6%** |
| Cells touched in files without defects | 1.1% | 0% |
| Good rows removed | 0 of 68,678 | 0 of 68,678 |
| Date columns with two readings: asked | 0 of 5 | 0 of 5 |

The rule cleaner alone makes this data slightly **worse**. `stage0` is safe, but it handles mostly structure and simple formats.

Share of defects corrected, by type:

| Defect | legacy | stage0 | | Defect | legacy | stage0 |
|---|---|---|---|---|---|---|
| blank row | 94.4% | 100% | | lost leading zero | 0% | 0% |
| byte order mark | 50% | 100% | | outlier | 0% | 0% |
| spelling variant | 86.4% | 100% | | impossible value | 0% | 0% |
| exact copy | 88% | 100% | | future date | 0% | 0% |
| header not on line 1 | 0% | 100% | | end before start | 0% | 0% |
| footer | 0% | 100% | | percent scale | 0% | 0% |
| total row | 50% | 100% | | unit mismatch | 0% | 0% |
| uneven rows | 0% | 100% | | swapped columns | 0% | 0% |
| trailing delimiter | 0% | 100% | | unknown key | 0% | 0% |
| number as text | 97.5% | 100% | | mixed yes/no | 0% | 0% |
| formatted number | 50% | 100% | | mixed dates | 1.1% | 1.1% |
| placeholder | 84.6% | 100% | | date order | 20% | 20% |
| spaces | 80.6% | 100% | | near copy | 29% | 35% |
| several at once | 92.3% | 100% | | | | |

**What this score does not say:**
- **Neither column is exactly the app.** The app joins the rule cleaner with part of `stage0`, for files up to 5 MB. No adapter scores that path.
- The value repairs of the agent are not scored here. Zero in the right half is for the two adapters only.
- For most types in the right half, "corrected" is the wrong goal. Finding them and asking is right. The benchmark cannot credit a question from these adapters.
- The data is synthetic, and there is no measure of wrong answers. The frozen split was not run: it is meant to be scored once.

## 3. Where cleaning can change a meaning in silence today

Each case was run on a few made-up rows, through the app's own reader and rule cleaner. "Known" is the case that another session fixes: `_category_key` removes symbols, so `A+` and `A-` merge.

**No answer passes on what the cleaning log says.** So "said" below means: only on the cleaning page.

### 3a. In normal use, without asking for cleaning

| # | Input | Result | Effect | Said? |
|---|---|---|---|---|
| 1 | `dept_code`: `00123`, `00456` | 123, 456 | Codes no longer match other files. With the name `zip` they become the text `1234`: the zero is lost too | **No.** Says "dataset looks clean" |
| 2 | `payment_ref`: `1234567890123456789` and `…788`, and one blank | Both `…768` | Two payments become one | **No** |
| 3 | `sku`: `1E5`, `2E3` | `100000`, `2000` | Another product code | **No** |
| 4 | `price` with decimal comma: `12,50`, `1.234,56` | 1250 and 1.23456 | 100 times too large, or 1,000 times too small | Only "Parsed numeric values" |
| 5 | `choices`: `"1,2"`, `"2,3"` | 12, 23 | A list becomes a number | Only "Parsed numeric values" |
| 6 | `amount`: 999999, 500000, 250000 | The first is blank | Sum 750,000 in place of 1,749,999 | Yes, as "sentinel" |
| 7 | `amount`: `AUD 100`, `CAD 100`, `$100`, `AED 100` | 100, 100, 100, 100 | Sum 400 of four currencies | Only "Parsed currency values" |
| 8 | `discount`: `5%`, `10%`, `0.15`, `approx 5%`, `tbd`, `8%` | 5, 10, 0.15, blank, blank, 8 | Two texts are lost, with no side column. `0.15` may be 15% | Blank count only |
| 9 | `opened`: `05/03/2026 14:30` | `2026-03-05 00:00` | The time is gone | **No** |
| 10 | `born`: `15/08/47` | 2047-08-15 | A person born in the future | **No** |
| 11 | `sold`: `03/04/2026`, `05/06/2026`, `01/02/2026` | Read as day first | May be a wrong month | Yes, "ASSUMED" |
| 12 | A supplier with the name `Total` (900 and 800 litres) | Both rows removed | Sum 150 in place of 1,850 | Yes, as "total rows" |
| 13 | 30 normal rows, then a `Total` supplier and 3 more normal rows | All 4 last rows removed | Sum 3,000 in place of 4,100 | Yes, as "footer note lines" |
| 14 | `invoice_id` I1 twice: paid on a date, and not paid | One row removed | Sum 1,100 in place of 1,600 | Yes |
| 15 | A line `30,1,200` with the comma not quoted | Amount 1; `200` dropped | 1 in place of 1,200 | Yes, "extra value was dropped" |
| 16 | `amount`: `100`, `-`, `-` | 100, blank, blank | Average 100. It is 33.3 if the dash means zero | Blank count only |
| 17 | 4 numbers and `1.2 lakh` | Blank, text kept beside it | The sum misses 1,20,000 | Yes |
| 18 | `province`: `Nan` (a province of Thailand) | Blank | A real place disappears | Yes, as "sentinel" |
| 19 | An Excel file with sheets `Sales 2026` (2 rows) and `Code list` (50 rows) | `Code list` is used | Every answer is about the wrong sheet | **No.** Printed on the server only |
| 20 | `dept`: `S.` and `Sales` | All `Sales` | `S.` may be Support | Yes |

Same cause as the known one, `_category_key`. **The other session should test these too:**

| Input | Result |
|---|---|
| `C`, `C++`, `C#` | All `C#` |
| `Peña`, `Pea` | All `Pea` |
| `Plan 1.5`, `Plan 15` | All `Plan 15` |

### 3b. When the Data Quality Agent is started

These repairs are saved without approval. The agent's report lists them.

| # | Input | Result | Effect |
|---|---|---|---|
| 21 | `Rohan Mehta, Pune` and `Rohan Mehra, Pune` | One row dropped | One of two people is gone. Also for two rows that differ only in `Male` / `Female` |
| 22 | `stock_change` −4; `unit_price` −50.5 on a refund | Blank | The movement or credit note is lost |
| 23 | `appointment_date` 2027-02-03 | Blank if cleaned on 24 December 2026, kept if cleaned on 4 February 2027 | **The same file gives two results** |
| 24 | `size` of deals: 20 values with `M`, 2 with `MM` | `3 MM` becomes 0.003 | Millions are read as metres and millimetres |
| 25 | `growth_rate` 2.0 among 0.05 to 0.34 | 0.02 | Growth of 200% becomes 2% |
| 26 | `amount` blank, with `qty` 2 and `price` 100. One of 61 rows has a discount | 200 is filled in | A discount that breaks the rule is not considered. The rule held on 98% |

### 3c. When something breaks

| # | Case | Result |
|---|---|---|
| 27 | The unit rule was made to crash on purpose | The report is `entries: [], changed: 0`. **The same as "nothing found"** |
| 28 | A CSV or TXT file over 50 MB | It is queried raw. No cleaning, no second computation, and the answer does not say so (from the code; not run) |
| 29 | Columns `Amount` and `amount` | Cleaning crashes: not silent, but the file cannot be used |
| 30 | A file over 5 MB with a title line or footer | The structure repair does not run, and nobody is told (from the code; not run) |

### 3d. Suspected, but correct

- `$` with `S$` and `A$`, and `¥` with `CNY` and `JPY`, stay text and are not added. But the log says "looks clean".
- ₹ mixed with $ stays text, with a warning.
- `₹1,20,000`, `₹12,34,567.50`, `1,200,000` and `(1,200)` are read correctly.
- The country code `NA` is kept. Hindi names are not merged.
- If one date shows the order (`01/13/2026`), the whole column is read that way.

## 4. The pipeline

| Stage | In | Out | May it change data? |
|---|---|---|---|
| **Read** | Raw file | A table of text with a stable row id (sheet and line in the file), and the layout found | No |
| **Detect** | Text table | Findings with evidence. A result for **every** rule: found, nothing found, did not apply, failed | No |
| **Propose** | Findings | Operations with parameters, tier and exact predicted effect. One proposal at most for each cell | No |
| **Review** | Proposals | Decisions of the uploader | No |
| **Apply** | Raw text + automatic + approved operations | A new table, not yet saved | In memory only |
| **Verify** | Raw text, operations, predictions, new table | `verified`, `differs` or `could not check` | Only `verified` saves a version |

**Example.** A file has `amount` with `₹1,20,000`, `₹95,000` and `-`, and `sold` with `03/04/2026` and `05/06/2026`.

1. Detect finds one currency and one grouping. It finds two readings for `-` and two for the dates.
2. Automatic: `parse_number(amount, currency INR, grouping lakh)`. Predicted: 2 cells read, 1 left waiting, sum 215,000.
3. Questions: "Is `-` zero or missing?" and "Is 03/04 the 3rd of April or March 4th?" Both show what changes.
4. Version 2 is saved with step 2. A question about `amount` gives a figure and the line "1 fix waits and touches amount".
5. The uploader answers both. Version 3 is computed **from the raw file**, checked and saved.

**Order of operations is fixed**, whatever the order of approval: layout → placeholders → types → values → rows → fills. A fill then never uses a value that is changed later. If an approval changes the input of another open proposal, that proposal is computed again and must be looked at again.

**The raw file.** For an upload it is the stored file. For a database import, a sheet or a table from a document it is the first stored copy. Nothing in the pipeline has a way to write to it, and its SHA-256 is checked before each replay.

## 5. The closed list of operations

`clean_schema.py` has ten operations. The list below keeps its form (a name, checked parameters, unknown parameters refused) and changes the content.

| Operation | Parameters | Never |
|---|---|---|
| `use_layout` | Sheet, delimiter, encoding, header line, rule for lines that are not data | Choose between two likely sheets alone |
| `name_columns` | Position → unique name | Join two columns into one |
| `keep_text` | – | |
| `trim` | – | Change inside a value |
| `set_blank` | Exact tokens | Use a number as a token without approval |
| `parse_number` | Decimal sign, grouping, negative form, currency, percent, word scale | Drop a text it cannot read |
| `parse_date` | Order, format, century rule, keep time, offset | Accept "guess" as an order |
| `parse_bool` | Tokens for yes and no | |
| `split_currency` | – (gives an amount and a currency column) | Convert between currencies |
| `convert_unit` | From, to, factor from a fixed table | Convert between families |
| `scale` | Factor (0.001, 0.01, 0.1, 10, 100, 1000) and a row condition | Run without approval |
| `pad_left` | Width, character | Run on a measure |
| `map_values` | Exact old value → new value | Match by a loose key when it runs |
| `set_aside_rows` | A condition and a reason | Delete a row: it stays in the raw file and is listed |
| `drop_copies` | Key columns, which one to keep | Run without approval |
| `swap_columns` | Two columns and a row condition | Run without approval |
| `fill` | Constant, or "from a rule between columns" | Run without approval |
| `flag` | Reason | Change a value |

**Removed from the present list:** `clip`, and `impute` with mean or mode, because they replace real values with invented ones. The median is offered only when the user asks.

**A row condition** is also closed: column, comparison, value, joined by "and". There is no free expression and no code. The user can always see it as a sentence.

**Each proposal carries:**

| Part | Example |
|---|---|
| Operation and parameters | `parse_date(sold, order = day first)` |
| Reason code | `DATE_AMBIGUOUS` |
| Evidence | "412 values. None has a day above 12" |
| Other readings | Month first |
| Predicted effect | Cells changed, blanks added, rows set aside, different values before and after, sum before and after, and a digest of the exact set of cells |
| Rule and its number | `date_order@1` |
| Tier | automatic or approval |

**The predicted effect is exact.** Today `DeclaredEffect` holds only maxima, so an operation that did *too little* would pass. It gets exact counts and the digest.

## 6. What is automatic, and what needs approval

A fix is automatic only if **all three** are true: there is one reading, nothing is lost, and it can be undone. One "no" makes it a question. A high score is never enough.

| Automatic | Needs approval |
|---|---|
| Encoding, byte order mark, blank lines, trailing delimiter | Which sheet, if more than one has a table |
| Header line, if one line fits and the lines above are not data | Header, if two lines fit |
| Spaces at the ends, if only some values have them | Spaces that nearly all values share (codes of fixed width) |
| Two forms of the same Unicode letter | Any other spelling variant, also upper and lower case |
| Numbers with one reading | Decimal comma or grouping not clear; `m`, `cr` |
| Dates with one reading | Both orders possible; two-digit years with two likely centuries |
| `N/A`, `null` and empty text → blank, in a number or date column | The same in a text column; `-`; 999, 9999, 999999 |
| A total row set aside, if its label **and** its sums agree with the rows above | A row that only has the label |
| A note after the last row, if it has one filled cell and no number | Any row with more than that |
| Codes kept as text | Zeros put back in front |
| Unique column names (`amount`, `amount_2`) | – |
| – | Every value change: units, 100×, percent scale, swaps, impossible values, future dates |
| – | Every removal of copies, same key or near |
| – | Every fill |

**A text that cannot be read** is blank in the number column. The original stays in the present side column `<name>_original`, for percentages too. The number of such cells is part of the predicted effect. If it is above 5% of the filled cells (*start value*), the conversion becomes a question.

**While a question waits**, a column with an open question about its format stays text. If only some cells wait, the rest is converted, and those cells are blank with their original beside them. The app does not use a guess in between. This is stricter than today for dates: a column where both orders are possible cannot be used as a date until somebody answers.

## 7. Review

**Who.** The person who uploaded the file approves (`datasets.created_by`).

| Case | Who approves |
|---|---|
| Normal upload or import | The uploader |
| The uploader's account is gone, or they left the workspace or became a viewer | An owner of the workspace |
| The uploader has not reacted for 7 days | An owner can take over, and it is recorded (answer 6) |
| Daily sheet | The person who set it up, else an owner |
| Viewer, other editors | They see what waits, and with whom. They cannot decide |

The database enforces this, like the other rules, not only the page. This is a change: today any editor may clean.

**Equal fixes form one card.** Equal means the same operation, the same parameters and the same reason. Examples:
- "Read as numbers in ₹: 4 columns, 12,300 cells" is one card.
- "Spelling variants in `city`: 6 pairs" is one card, with a tick for each pair.
- Three date columns with two readings are one question, if their values look alike. They can be split.

**A card shows:** a sentence, up to 5 examples as before → after, the effect ("the sum of amount goes from 7,50,000 to 17,49,999"), the evidence, and the choices *Apply*, *Keep as it is*, *Leave blank* or *Set aside*, as far as they fit.

**Rules for the page:**
- Order: cards that change figures most, first. Automatic fixes are in one folded list, and each can be undone.
- No choice is ticked in advance when two readings exist. "Apply all" covers only cards of one kind.
- *Keep as it is* is remembered. The same card does not come back for the same file.
- An approval carries the digest of what was on the screen. If the proposal changed since, nothing is applied and the new card is shown.
- Examples are read from the raw file when the page opens. They are not saved with the proposal, so personal values are not copied.
- *Start value:* 12 cards or fewer for a normal messy file. The benchmark targets already use this figure.

## 8. Apply, verify, undo

### Apply

- Always from the raw file, with the whole list. Never from the last cleaned version.
- Most operations depend only on the cell's text. They run once for each **different** text and are then mapped to the rows. This is fast, and works in parts for large files.
- One press of *Apply* makes one version, not one for each fix.

### Verify

`analysis/plan_verify.py` already does this for answers: a second computation that shares nothing but the plan. Cleaning gets the same, in a file that may import only the operation classes, not the code that applies them. A test checks that import rule.

| Check | Blocks when |
|---|---|
| Second computation of each operation | Any cell differs |
| Predicted effect | Any count, sum or digest differs, **too few as well as too many** |
| Every changed cell belongs to an operation | One does not |
| Cells without an operation | One is not equal to the raw text |
| Row account: raw rows = kept + set aside | It does not add up |
| Unread texts | One is not kept beside the column |
| Currencies and units | A column holds more than one |

`audit/audit_ledger.py` already compares tables cell by cell. Two gaps must be closed for this use. It records a text column that became numbers as **one** entry without checking its cells. It also stops comparing above 600,000 cells.

**The three results:**

| Result | What happens |
|---|---|
| `verified` | The version is saved with its operations and becomes current |
| `differs` | Nothing is saved. The version before stays. The page names the operation. Answers say that cleaning was stopped |
| `could not check` | The same as `differs`. This is stricter than for answers, where a figure may be shown as "not cross-checked" |

The check proves that the approved operation was done exactly. It cannot prove that the approval was right.

### Undo

- Undo takes an operation off the list and replays the rest from the raw file. It does not try to reverse values.
- If other operations depend on it, they are listed first and are undone or asked again.
- The same raw file and the same list must give the same SHA-256. If that version exists, it is used again.
- Each operation has a number for its meaning. If the code of an operation changes, it gets a new number, and old versions stay as they are.
- Versions made before this design have no list. The user can go back to one, or start again from the raw file. They cannot be undone in parts.

## 9. No rule fails silently

Each rule must return one of four results. "Nothing" is not a result.

| Result | Meaning | Shown |
|---|---|---|
| `found` | n findings | Cards |
| `nothing found` | It looked at n cells | In the details |
| `did not apply` | With the reason: "fewer than 100 rows", "file over 50 MB" | In the details, and as a line if it limits what was checked |
| `failed` | It crashed or ran out of time | A line at the top: "2 of 18 checks could not run: units, near copies" |

- One runner calls all rules. A rule has no `try` of its own that hides an error. `value_validators.py` now has three such places, around all its rules.
- If a check fails, the other fixes can go on, but the table is marked *not fully checked* everywhere that section 13 lists.
- If the recipe of a regular table needs the failed rule, the new file is held.
- If reading fails, there is no quiet second way of reading. If the reader falls back, for example from UTF-8 to Latin-1, that is a finding.
- **The rules get no clock.** "Today" is the upload date, stored with the file. The same file then always gives the same findings.

## 10. Detection from values

### Roles of columns

Every column gets a role from its values. A name may support a role and is shown as evidence. It can never decide alone, and a name in any language gives no disadvantage.

| Role | Evidence in the values |
|---|---|
| Identifier | Nearly all different, one shape or length, zeros in front, or whole numbers in sequence without gaps |
| Code | Repeats, fixed shape, often digits, belongs one-to-one with another text column |
| Category | Few different values, many repeats |
| Amount or measure | Many different numbers, decimals, a currency or unit, takes part in a sum or product |
| Count | Small whole numbers, many repeats |
| Percent | `%`, or fractions inside a narrow range |
| Date, time | Shape, and real calendar days |
| Yes/no | Two tokens |
| Free text | Long, many shapes |
| Personal | From the present privacy detection and the workspace's marks |

If two roles are close, the column stays text and the page asks: "Is `ref` a code or a quantity?" This matters only if somebody wants to sum it, so it is a low card.

**The main test:** rename all columns to `c1`, `c2`, `c3`. The findings must be the same, except for wording. Today at least identifiers, percent, negative values, future dates and start/end depend on English names.

### Detectors

All thresholds are *start values*, to be set on the dev split only. Findings about values always need approval.

| Detector | How | Guard against false alarms |
|---|---|---|
| **Outlier** | Distance from the median in units of the usual spread, on a log scale for positive amounts, and inside a category if it explains the size | At least 100 rows. Default choice is *flag*, not change |
| **100×, 1000× or 1/100 error** | Far outside, **and** inside the usual range after dividing or multiplying | Strong only if a rule between columns agrees, such as amount = quantity × price. Else the card says "may be a real large order" |
| **Units** | Number and unit in the cell. Families: weight, length, volume, time, data | `m`, `M`, `MM`, `g` and `t` can mean different things. They need a second unit of the same family, else a question. Never `M` with a currency |
| **Percent scale** | Two groups about 100 times apart, both in one column | Growth over 100% is real. Always a question |
| **Impossible value** | Outside a scale that nearly all values keep (1 to 5), or negative where all others are positive | Refunds and stock changes exist. The card says so |
| **Future date** | After the upload date, where the column has almost no such dates | Many future dates mean plans or bookings: no finding |
| **Exact copies** | All cells equal | Shown and kept, as today |
| **Same key, other content** | The key is unique elsewhere | Never joined alone (proof 14). Shows which cells differ |
| **Near copies** | Compare only rows that share a rare value | Never when names, gender, codes or amounts differ. Never a removal alone |
| **Spelling variants** | A strict key: case, spaces and Unicode form only | Symbols, digits and accents stay in the key. A looser match gives only a proposal |
| **Lost leading zeros** | Most codes have length n, some are shorter, and with zeros they match | The missing zeros must complete the shape. Otherwise only a flag |

### Rules between columns

Found from the data, not from names. For up to 12 number columns and 6 date columns the search tries:

- A × B = C, A + B = C, A − B = C, sum of a group = C
- Date A is never after date B
- A code always has the same name
- A set of columns is unique

Each candidate is found on a sample of 5,000 rows and then checked on all rows. It counts only with at least 100 filled rows, enough different values, and 99% agreement.

A rule is used to **find** rows that break it. It never corrects them alone. To fill a blank from a rule always needs approval, and the card shows the rows that break the rule (proof 26). A rule that is approved goes into the recipe.

## 11. Numbers, money and dates

### Numbers

The reader lists every reading that explains **all** filled cells of a column. One reading: automatic. More than one: a question.

| Text | Readings | Result |
|---|---|---|
| `1,20,000` · `12,34,567.50` | Lakh grouping only | Automatic |
| `1,200,000` · `1,234.50` | Million grouping only | Automatic |
| `1.234,56` · `12,50` | Decimal comma only | Automatic |
| `1 200` · `1'300` | Grouping by space or apostrophe | Automatic |
| Only `1,200` · `3,450` | 1200, or 1.2 | Automatic if nothing in the file speaks for a decimal comma, else a question (answer 4) |
| `€ 1.234` | 1234, or 1.234 | Question |
| `1,2` · `2,3` · `1,3` | A list, or decimals | Question |
| `(1,200)` · `300-` | Negative | Automatic |
| `1.2 lakh` · `3 crore` · `4 mn` · `2 bn` | One factor each | Automatic, exact decimals |
| `500 Cr` | Crore, or credit | Question |
| `5 M` | Million, metre, or thousand | Question |
| `-` | Zero, or missing | Question |
| `00123` · `1E5` · 16 digits or more | A code | Kept as text |

### Currencies

| Text | Currency | Rule |
|---|---|---|
| `₹`, `Rs`, `Rs.`, `INR` | INR | |
| `€`, `EUR` | EUR | Gives no hint about the decimal sign: both forms are common |
| `£`, `GBP` | GBP | |
| `US$`, `USD` | USD | |
| `$` alone | "Dollar" | Not joined with `A$`, `S$`, `C$` or `USD` without an answer |
| Any other code or sign | Kept and named | Never removed to get a number (proof 7) |

- One currency: a number column that knows its currency.
- More than one: the proposal is `split_currency`. Sums then need a filter or a split by currency. **The app does not convert.** It has no rates.
- Some cells without a currency: a question.

### Dates

- **Recognised:** `2026-04-03`, `03/04/2026`, `03-04-2026`, `03.04.2026`, `3 Apr 2026`, `Apr 3, 2026`, `Apr-2026`, two-digit years, a time after each, and date cells of Excel.
- **Order:** one value with a day above 12 decides, if no value says the opposite. If both occur, the column is mixed and is a question by group.
- **Nothing decides:** ask. The card shows both readings of the same three values and what supports each, such as another date column in the file or dates in sequence. It does not choose.
- **Two-digit years:** if only one century gives dates that fit the other dates of the file, use it. Otherwise ask.
- **Time** is always kept. A column with only midnight becomes a date.
- **Time zone:** the value is kept as written, with its offset. The day of the report is the local day in the file. A change to UTC would move sales near midnight to another day.
- **`May-25`:** the 25th of May, or May 2025. Ask, unless other values decide.

## 12. A saved recipe for each regular table

### What it holds

- The expected layout: for each column its name, position, role, type, format, currency and unit, and the usual share of blanks
- The approved operations, as **rules and conditions, never row numbers**
- The answers: "day first", "`-` is zero", "keep `Total`, it is a supplier"
- The rules between columns
- For each category column with an approved mapping: the known values

**It does not hold** corrections of single rows. A card says "for this file only" when its fix cannot be a rule. It also holds no values of columns with personal data. A mapping there stays with the one file.

A recipe has versions. A change makes a new version and does not touch old files. It is deleted with its regular table.

### When a newer file comes

1. Read it as text and compare it with the expected layout.
2. If it fits, run the operations of the recipe. The predictions are computed for **this** file and verified as always.
3. Run all detectors. New findings are new cards.
4. The file becomes current, or is held. No AI call is made here.

An approval in the recipe is valid only under the conditions it was given for. "Divide by 1000 in `amount`" is guarded by the usual size of the values. If the supplier has corrected the file, the guard fails and the file is held.

| What changed | What happens | Held? |
|---|---|---|
| Nothing | Recipe runs, no review | No |
| Column order | Matched by name | No |
| Name differs only in case or spaces | Matched, and said | No |
| **New column** | Normal detection. Shown as "new: `channel`". The recipe gets it after approval | No |
| **Renamed column** | A column is missing and a new one has the same role, format and similar values. Proposal: "Is `Net amt` the old `amount`?" Never matched alone | Yes, if a metric, a rule or the recipe uses it |
| **Missing column** | As today | Yes, if used |
| **New category, not like a known one** | Accepted as real. Said: "2 new cities" | No |
| **New category, like a known one** | A card: "`Bengalooru` → `Bengaluru`?" Kept as it is until then | No, but a waiting fix |
| **Most categories are new** (over 50%, *start value*) | Probably another column or other codes | Yes |
| **Date order changed or not clear any more** | Question | Yes |
| **Date order stays possible, but nothing proves it** | The saved answer is used, and said. Held if the dates fall outside the period given for the file | No |
| **Decimal sign, currency or unit changed** | Question | Yes |
| **Typical size changed by about 100 or 1000 times** | Question | Yes |
| **More texts cannot be read than before** (over 5%, *start value*) | Question | Yes |
| **A check differs or fails** | Section 8 | Yes |

- The version before stays current while a file is held, as today. The page and the metrics say "Newer data from 24 December waits for Asha".
- Today's reason `cleaned` disappears for tables with a recipe. Its advice was to repeat the cleaning by hand.
- `missing` and `type` still cannot be accepted. The new reasons are `renamed`, `format`, `size`, `categories` and `check`. A question that is answered releases the file, except `check`.
- **Who approves:** the uploader decides for their file. The recipe itself is changed only by the person who made the regular table, or an owner (answer 7).

## 13. Who says that fixes wait

One small record is made where the table is opened, and travels with it. No consumer works it out for itself.

| Field | Example |
|---|---|
| Version and recipe version | 3, 2 |
| Fixes that wait | 4 |
| Of these, on the columns used | 1: `amount` |
| Rules that failed | units |
| Not cleaned, and why | "over 50 MB" |
| Who can approve | The uploader |

| Place | What it says |
|---|---|
| **Answer** | Under the figure: "4 fixes wait for approval. 1 touches `amount`, which is used here." If none touches it, the line is grey |
| **Answer, blocked cleaning** | "The last cleaning was stopped by its check. This uses the version before" |
| **Join of tables, Auto-Analyze, dashboards, briefs** | The same line for each table |
| **Metric** | A mark on the value. If the *date* column waits, no value is computed, and it says why |
| **Alert** | It is still raised. First line: "This may be the data: 2 fixes wait on `amount`." When the recipe changed between two periods, it says that too |
| **MCP** (`phase-2`) | `list_data` and `describe_dataset`: the counts. `calculate` and `get_answer`: a fixed note, with column names only where the policy lets names leave. Never the values or examples |
| **History** | The state at the time of the answer, and "since then 2 fixes were applied" |

- **The count is not kept in the answer cache.** It is looked up each time, because a fix may be approved a minute later.
- **No approval by MCP.** This follows its accepted design: no tool changes or approves anything.
- **Later, if useful:** a plan can be computed on both versions, so the answer can say "with the waiting fixes it would be 17,49,999". It costs no AI call.

## 14. Model help

Everything above works with no AI call. The model may help once with a layout that is new **and** has open questions.

| Rule | How |
|---|---|
| At most one call for a new layout | The answer is kept with the layout's signature. No second try, also after an error. Newer files with that layout make none |
| No whole rows | The packet is built by `build_packet`: names, types, shares, shapes such as `99/99/9999`, counts. Nothing in it says which values share a row |
| No personal values | Values are sent only for a category column with few values that the privacy check has cleared. It goes through `llm/gate.py`, like every call |
| Privacy level | *Standard*: as above. *Strict*: names and types only. *No AI*: no call |
| File content is not trusted | Names and values are shortened, cleaned of control characters and marked as data. The answer may only contain ids and choices that the code offered. Anything else is thrown away |
| What it may do | Suggest a role, choose the likely one of the offered readings, propose pairs of category values (`Bombay` → `Mumbai`), and word a card |
| What it may not do | Add an operation, write code, approve, make a fix automatic, hide a card or tick a choice |
| When it fails | The page shows the same cards without its help, and says so |

Its suggestion is marked "suggested by AI, not checked". This replaces the present agent, which makes at least 2 calls, sends category values, and runs code that the model wrote. Daily free calls are scarce, so this is also a saving.

## 15. File size

### Present limits

| Limit | Value |
|---|---|
| Upload | **200 MB** (`MAX_UPLOAD_MB`) |
| CSV and TXT read by pandas and cleaned | **50 MB**. Above that: raw, without cleaning |
| Excel | No other limit than the upload |
| Metrics, regular tables, MCP | 50 MB |
| Structure repair | 5 MB |
| Import from a database | 200,000 rows |
| Near copies / fill from other rows | 200,000 / 300,000 rows |
| One request / the agent | 120 s / 180 s |

### Measured on this computer (16 GB), made-up data

One run each, 7 columns. A first indication, not a benchmark.

| File | Rows | Read | Rule cleaning | Peak memory of the process |
|---|---|---|---|---|
| 5.2 MB | 80,000 | 0.4 s | 6.4 s | 151 MB |
| 47 MB | 715,000 | 2.9 s | **54 s** | 645 MB |

At the present limit, cleaning takes almost half of a request's time before any question is answered. It must become a job, and it must be faster.

### Plan

| Size | Read | Detect | Apply and verify |
|---|---|---|---|
| Up to 5 MB | `clean_read`, all lines | All rules, all rows | In memory |
| 5 to 50 MB | `clean_read` on the first and last part to find the layout, then DuckDB reads all columns as text | All rows for each column. Pairs of columns on a sample, then checked on all | By different texts, in the job queue |
| 50 to 200 MB, CSV | The same, in parts, into a Parquet file of text | As above. Near copies `did not apply` | In parts. Second computation in parts. Questions then use the **cleaned** Parquet |
| Over 200 MB | Refused at upload, as today | – | – |

- **Until the third row is built**, answers on such files say: "This file is over 50 MB. It was not cleaned, and the figure was not computed twice."
- Size in MB says little about Excel, which is compressed. The limit there is cells: over 5 million (*start value*) it goes the way of large files, or is refused with a clear text.
- The number of rows and the time are measured for each job. A job that would exceed its memory stops with a message, not half done.
- Sampling may find a rule. It may never decide that a column has *no* second format: that is always checked on all rows.
- Before step 8, test that DuckDB returns the same text for each cell as `clean_read` on all benchmark files, with quotes and line breaks inside cells.

## 16. Quality measures

| Measure | Today | Goal (*start value*) |
|---|---|---|
| Correct cells made wrong by automatic fixes | 1.2% (`legacy`), 0 (`stage0`) | **0** |
| The same in files without defects | 1.1% / 0% | **0** |
| Precision of automatic fixes | 33.4% / 100% | 100% on the benchmark |
| Recall by defect type: fixed or asked | Section 2 | The bars in `evaluation/validators_targets.py`: 80% to 95% by type |
| False questions on correct look-alikes | Cannot be measured | At most 2% (upper end of the 95% interval) |
| Date columns with two readings: asked | 0 of 5 | All |
| **Answer error** on fixed questions | Not measured | See below |
| **Wrong answers without a notice** | Not measured | **0 on the benchmark** |
| Cards in a messy file | Not measured | Median 12 or fewer, never over 25 |
| Cards for the second file of a regular table | – | 0 if nothing changed |
| Broken rules that are noticed | 0 of 1 (proof 27) | All |
| Time to detect, 100,000 rows | Not measured alone | 10 s or less |

**Answer error.** 40 fixed questions, written as closed query plans, so no model is needed. Sums, averages, counts, groups, months and top 5, on the benchmark tables. The true answer comes from the clean data. Each question is computed on:

1. The file as read, without cleaning
2. Today's app
3. The new pipeline with automatic fixes only
4. The new pipeline with all cards answered correctly
5. The same with 10% of the cards answered wrongly

Report the share of wrong answers, the median error and the share that was wrong **without a notice**. The last figure is the most important one.

**Changes to the benchmark:**
- An adapter for the app's real path, and one for the new pipeline. An adapter must be able to ask.
- New defects: decimal comma, lakh and crore, mixed currencies, two-digit years, time of day, leading zeros on names that say nothing, a supplier with the name `Total`, two sheets, duplicate names.
- Every defect gets a look-alike that is correct: a real order 100 times larger, two people with similar names, a booking in the future.
- The proofs of section 3 become fixed tests.
- Dev split for tuning. Frozen split once, at the end. Each type with its number of cases, never one total.

## 17. What is kept

Everything below belongs to a workspace, follows its row rules and is deleted with its dataset or regular table. The migration number depends on the merge of the branches.

| Record | Content |
|---|---|
| Version (exists) | New: its list of operations, the digest of the list, the result of the check |
| Proposal | Raw SHA-256, operation, parameters, reason, counts, effect, state. No example values |
| Decision | Who, when, which choice, and the digest that was seen |
| Rule results | Rule and number, result, reason, cells looked at |
| Recipe and its versions | Section 12 |

- A mapping contains values from the file, because it must. It is workspace data and is treated as such in deletion and export.
- The key of the cleaning cache is today the file and the policy for missing values. It must get the digest of the list and the number of the engine. Otherwise an old table would be served after a change.
- The audit trail stays and gets its entries from the operations.

### Changing over

Most old datasets have only the raw version and are cleaned on each read. If the rules change, their answers change. So:

1. The new pipeline is off at first and is compared with the old one on the benchmark.
2. When it is switched on, an old dataset keeps its present result until somebody opens it. Then the page says "The cleaning rules are new. 3 figures change", before it is used.
3. Metrics are computed again for the new version. The first comparison across the change raises no alert, but says "cleaning changed".
4. Versions made by the old agent stay as they are.

## 18. Existing code

| Part | Use |
|---|---|
| `clean_schema.py` | **The base.** Proposal, operation, reason, evidence, packet. New operations and exact effects |
| `clean_read.py` | **The reader** for the layout. Its open questions get shown at last |
| `stage0_bridge.py` | Goes when all reading is text first |
| `cleaning.py` | Its parsers move into operations. The function goes at the end |
| `value_validators.py` | The ideas for detectors stay. It stops changing data |
| `missing_tokens.py`, `date_text.py`, `data_checks.py`, `scale_review.py`, `fill_missing.py` | Become detectors or operations |
| `cleaning_agent.py`, `defect_prompts.py`, `agent_verify.py` | Replaced by the one call of section 14 |
| `audit_ledger.py` | The base of the check, with the two gaps closed |
| `plan_verify.py` | The model for an independent check |
| `versions.py` | Stays. Gets the list of operations and "go back" |
| `arrivals.py` | Stays. Gets the recipe and the new reasons |
| `clean_bench.py`, `clean_score.py`, `validators_targets.py` | Stay, extended |

**Package rule:** `monitoring` would use `data_cleaning`, which the test of the package map does not allow today. The map needs that one line. `monitoring` still asks no AI.

**New libraries: none.** pandas, DuckDB and PyArrow are here and are enough. Checked and not taken: a date library that guesses (the guess is the problem), a validation framework (it checks rules but does not find them or propose fixes), and a record-matching library (near copies are only a proposal here).

## 19. Build steps, in order of value

Each step can be used alone. S is small, M medium, L large.

| Step | What | Tests | Needs | Size |
|---|---|---|---|---|
| **1** | **Stop the proven silent changes** in the present code. Text for codes and long numbers; 999999 stays; decimal comma, lists and unknown currencies stay text; time and percent texts kept; `Total` only with agreeing sums; same-key rows, near copies, future dates and negatives only reported; a failed rule is reported | Every proof of section 3 as a test. Benchmark: no type gets worse, wrong changes go down | The `_category_key` fix, because it is the same file | M |
| **2** | **Say it.** The record of section 13 with what is known today: warnings in the log, failed rules, not cleaned over 50 MB, which sheet. In answers, metrics, alerts | Each place shows it. A cached answer shows the new state. A test finds consumers that open a table without it | 1 | M |
| **3** | **Measure.** Adapter for the app's path, look-alikes, 40 fixed questions, wrong answers without a notice | The scorer on hand-made results with known scores. Manifest matches | – | M |
| **4** | **Text first, operations, exact effects, check, undo.** Automatic fixes only | Same input, same SHA-256. Undo gives the earlier SHA-256. For each operation: change one cell too many, one too few and one wrong, and the check must block. The raw SHA-256 never changes. The check does not import the code that applies | 1, 3 | L |
| **5** | **Review page**, groups, decisions by the uploader | Editor, viewer and other workspace are refused by the database. A changed proposal cannot be approved. Two approvals at once. Uploader gone | 4 | L |
| **6** | **Recipes** for regular tables | Each line of the table in section 12 with a pair of files. A guard stops a second "divide by 1000". The second equal file gives 0 cards. Daily sheet with nobody there | 5 | L |
| **7** | **Detectors from values** and rules between columns, one at a time | Names replaced by `c1`, `c2`: same findings. Each defect with its look-alike. The bars of section 16 for each type | 5 | L |
| **8** | **Large files**: DuckDB text, parts, cleaned Parquet | Same result as in memory on files of 1, 5 and 49 MB. 200 MB inside the memory limit. A stopped job leaves nothing | 4 | L |
| **9** | **One AI call**, and the old agent goes | Counted calls: 1 for a new layout, 0 for a known one, 0 without questions, 0 with *No AI*. Planted emails and phone numbers never in the packet. A column name with an instruction changes nothing. An invented operation is thrown away | 5 | M |
| **10** | **MCP says it** | The notes in each tool, in *Strict* too. No tool can approve | 2, merge of `phase-2` | S |

- Step 1 changes results that `tests/data_cleaning/test_na_policy_golden.py` freezes. Each new hash there needs a reason, not one update of all.
- Step 10 is small and can come straight after step 2 when the branches are merged.
- After step 4, the proofs of the old cleaner are run on the new one.
- The old cleaner is removed only when the new one is at least as good for every type.
- The frozen split is run once, after step 7.

## 20. Questions and accepted answers

All 16 recommendations were accepted on 24 December 2026. They are now decisions for the build.

| # | Question | Accepted answer |
|---|---|---|
| 1 | Do step 1 at once, before the new pipeline? | **Yes.** These errors are in the app now |
| 2 | Date column with both orders possible: ask, or go on with day first? | **Ask, and keep it as text until then.** A setting for the workspace may show its usual order in the card, but does not decide |
| 3 | Are upper and lower case variants (`north`, `North`) automatic? | **No, one card for all.** `US` and `us` can differ. The recipe remembers the answer |
| 4 | A column with only `1,200` and `3,450`: thousands? | **Yes, automatic, if nothing in the file speaks for a decimal comma** (€, semicolons, another column). Strictly there are two readings, so it is listed as "read as thousands". Otherwise ask |
| 5 | Can a question use a column with waiting fixes? | **Yes, with the notice.** Only a waiting *date* stops a calculation over time |
| 6 | What if the uploader does not react? | **An owner can take over after 7 days**, and it is recorded. Fixes never apply because time has passed |
| 7 | Who may change the recipe of a regular table? | **The person who made the regular table, or an owner.** Another uploader decides for their own file only |
| 8 | Do alerts wait while fixes wait? | **No.** They are raised and say so. A held file raises none |
| 9 | A new column in a regular table: hold the file? | **No.** Say it. Holding would block files that work |
| 10 | Remove the code-writing agent? | **Yes, at step 9.** Its fixes cannot be replayed or predicted |
| 11 | Convert currencies? | **No.** Rates and their dates would be a feature of its own |
| 12 | Allow the upload of files over 200 MB? | **No.** First clean what is accepted today |
| 13 | Excel with several sheets: ask each time? | **Ask when two or more sheets have a table.** The recipe remembers the sheet by name |
| 14 | Remove exact copies automatically? | **No.** Two equal sales can be real |
| 15 | Clean old datasets again with the new rules? | **Only when somebody opens them and agrees** |
| 16 | Send category values to the model? | **Only at *Standard*, and only from cleared columns with few values.** Without them it can still help with roles |

## 21. Limits of this design

- **A wrong value that looks normal passes.** 41 typed as 14 is found only if a rule between columns breaks.
- **An approval can be wrong.** The check proves that the fix was done as approved. Undo is the remedy.
- **More questions than today.** That is the price for not guessing. The recipe and the groups must keep it small. If the median is over 12 cards, the design has failed on this point.
- **What was lost before the upload stays lost.** Excel itself cuts numbers after 15 digits and removes zeros. This can be flagged, not repaired.
- **The benchmark is synthetic**, and its author also wrote most detectors. A small set of real public files, labelled by hand, would be a better proof.
- **Section 3 is not complete.** It lists what was suspected from reading the code and then tested. Cases 28 and 30 come from the code and were not run.
