# System test of all existing features

25 December 2026, branch `phase-2`, starting at `30b265e`. Nothing was added to the features. The faults below were written down first and fixed afterwards.

**How it was tested.** The whole app (two backends, the worker, the web app) ran from a copy of the tracked files outside the project, on ports 8100 and 3100, with its own PostgreSQL server, its own data folder, secrets made for the test, and stand-ins for Google, GitHub and both AI models. The pages were used in a headless browser, and the same things were tried through the API. The sign-in used the switch for test providers that the app already has. The security tests were a separate piece of work by a separate tester. Every figure was compared with a second calculation outside the app.

**What a stand-in cannot show.** Whether real models answer well, whether the real sign-in works, and how a real AI program behaves. See "Not tested" at the end.

## Faults

Severity: *critical* stops the service or exposes data, *high* shows wrong figures or loses work, *medium* misleads or blocks somebody without a way round that they are told, *low* is a flaw in words or comfort.

| No. | Severity | Fault | State |
|---|---|---|---|
| 1 | critical | A long run of letters in one cell or one question freezes the backends for everybody | fixed, 20d6e65 |
| 2 | high | An answer that comes late is shown under another file | fixed, b93d0f4 |
| 3 | medium | Rows between two stray quotation marks vanish, and nothing says so | fixed, 57ab68b |
| 4 | medium | The cleaning report gives a wrong number of rows | fixed, 03468fe |
| 5 | medium | Sums are shown with digits that are not real | fixed, 2684a71 |
| 6 | medium | Code of the AI that gives no result is shown and saved as an answer | fixed, b90e0b9 |
| 7 | medium | After a failed upload the same file cannot be chosen again | fixed, e9b0156 |
| 8 | medium | Questions and lists in requests have no upper size | fixed, d787615 |

### 1. A long run of letters freezes the backends (critical)

1. Make a CSV file in which one cell holds 300,000 letters without a space (such as an attached picture written as text), upload it and open it. Or ask a question of 200,000 letters.
2. Ask for `/health`, or open any page as somebody else.

The backend that works on it answers nobody for minutes, and with two such requests both backends are blocked. Nobody needs to mean harm: the file is an ordinary one. Cause: the pattern for email addresses in `security/pii_redaction.py` starts again at every letter, so its time grows with the square of the length: 0.06 s for 8,000 letters, 0.9 s for 32,000, 4.5 s for 50,000. The other patterns are not affected.

### 2. A late answer under another file (high)

1. Open `alpha.csv` (60 rows) and ask for its total. While the answer is being worked out, open `beta.csv` (30 rows).
2. The page of `beta.csv` shows "60 rows, 35871.96". That is the total of `alpha.csv`.

The same happens on the Documents tab (the rent of `house.pdf` under `shop.pdf`) and on Join Datasets (an answer about tables that were taken off the page). The review of the cleaning and the profile that is read again after a cleaning have the same gap in the code.

### 3. Rows between two stray quotation marks vanish (medium)

1. Upload a CSV file of 100 rows where a note in row 50 begins with a quotation mark (`"5 inch`) and one in row 80 holds another (`6" pipe`).
2. The app reads 70 rows. The sum is 3115 instead of 5050. Neither the profile nor the page about the cleaning mentions it.

By the rules of CSV the text between the two marks is one cell, and Excel reads it the same way. But this app counts lines that it could not read safely and says so, and this case gets past that check.

### 4. A wrong number of rows in the cleaning report (medium)

1. Upload a file of two rows with a `price` column of `"12,50"` and `"8,90"`, and open the report of the cleaning.
2. It says that 1,250 rows are concerned. The first number of the sentence was taken as the count, and that is the example value.

### 5. Digits that are not real (medium)

1. Ask for a sum over some hundred amounts with two decimals. The page shows 49150.6499999999. The true sum is 49150.65.
2. In a join the page shows 14414.759999999998 and 15187.350000000002. This path does not round at all.

### 6. No result is shown as an answer (medium)

When the code that the AI wrote runs but gives nothing (such as `x = 1`), the page shows "null" as an answer and saves it in the History.

### 7. The same file cannot be chosen again (medium)

Upload a file while the app cannot be reached. The page says "Please try again". Choosing the same file again does nothing, because the browser sees no change in the field. Another file or a reload helps, but the page does not say so.

### 8. No upper size for questions and lists (medium)

The questions about data, documents and joins, the names of files, the list of tables of a join and the earlier questions of a follow-up are taken at any length. It makes fault 1 worse, and a request with thousands of tables is worked on. Other requests of the app do have limits.

### Low faults (first only listed, fixed afterwards on the same day)

| Fault | State |
|---|---|
| A file in UTF-16 (Excel: "Unicode text") is read as nonsense columns instead of being refused with a reason. A question about it says that the file has no rows. | fixed, c8c0374 |
| The web app sends no security headers (against being shown inside another page, for example). The cookie and the check of the sender already prevent the usual attacks. | fixed, 3083546 |
| After *Cancel*, Auto-Analyze says that it was cancelled, but not that the data was not changed, as the checklist expects. | fixed, 1d4dd33 |
| A viewer still sees the upload buttons on the analysis page. The backend refuses, as it must. | fixed, d955c9c |
| Amounts on metric pages can have one decimal (₹2,246.4). | fixed, 7a0070c |
| "with 1 choices" and "1 notes". | fixed, 845afe7 |
| "Please try again in a minute" also when the daily quota of a provider is used up. | fixed, 0810164 |
| The checklist says that a metric is watched on *Monitor*. The button is on the page of the metric. | fixed, 820d1d8 |
| The checklist does not say that a change of the privacy level ends every "Allow the AI for this file". That is intended, but the row "Strict still answers" needs a second press. | fixed, f17815a |

How they were fixed, where it is more than a change of words:

- **UTF-16.** A CSV or text file with a byte order mark is turned into UTF-8 when it comes in, so the copy the app keeps is in UTF-8, not byte for byte the file that was chosen. A file whose first line holds empty bytes (UTF-16 without the mark, or not text) is refused with a reason. A UTF-16 file stored before this change is converted each time it is read.
- **Headers.** Every page, file and answer of the web app says: not to be framed (`X-Frame-Options`, `frame-ancestors 'none'`), no guessing of the content type, and `strict-origin-when-cross-origin` for the referrer. This is not a full content security policy.
- **Money** means the units ₹ $ € £ ¥, as before. It applies to the pages and to the sentences of alerts and briefs. Sentences that were saved earlier stay as they were.

Two expectations of existing tests asked for the old behaviour and were changed with it: the ending of the message when the daily quota is used up, and the amounts "₹1,234.5" and "₹91.1" in one alert sentence.

Seen while fixing, and left: the cleaning page can also say "1 automatic steps".

## The manual checklist

"Passed" means passed with stand-ins for the sign-in and the models.

| Section | Rows | Result |
|---|---|---|
| Sign-in and two accounts | 4 | All passed with stand-in providers. The real ones cannot be tested by me |
| Real model answers | 8 | The steps all passed (figures, Auto-Analyze and follow-up, close and reopen, cancel, join, documents, B sees "not available"). The quality of real answers cannot be tested by me. Cancel: the low fault about its words is fixed |
| Restart and history | 4 | All passed |
| Limits | 1 | Passed. B can still ask |
| Teams | 6 | All passed |
| Private data | 11 | All passed. *Allow* has to be pressed again after a change of level (intended) |
| Access for outside AI programs | 4 | All passed |
| A real AI program | 14 | 13 passed with the real bridge and a program that speaks MCP. That a model asks before it uses a tool, and Claude Desktop and Claude Code themselves, cannot be tested by me |
| Metrics, monitoring and briefs | 17 | 16 passed. The shared Google Sheet cannot be tested by me |
| Cleaning | 4 | Row 1 **failed** (fault 4), and passes since the fix. Row 2 and 4 passed. Row 3 passed with a made-up file; your own export and Excel cannot be tested by me |
| Where both meet | 5 | All passed |
| Service page | 5 | All passed |
| Look at the cleaning | 6 | All passed ("with 1 choices" was a low fault, fixed) |
| Words, yes and no, and stand-ins for missing | 5 | All passed |
| Values that look wrong | 3 | All passed |
| Help of the AI with cleaning | 4 | All passed with a stand-in. The quality of real suggestions cannot be tested by me |
| A large file | 4 | All passed, with 8 MB and 330,000 rows |
| Odd files | 4 | All passed |
| Newer data with a recipe | 7 | All passed |
| Delete | 6 | All passed |
| Audit chain | 1 | Passed, 5,696 entries |

## What held

- **Figures.** Sum, average, median, smallest, largest, count and different values, groups with blanks, conditions with `%`, `_` and `'`, the first five, joins, and metrics by day, week and month (sum, ratio, different values, filtered, median) are equal to my own calculation, apart from the digits of fault 5 (fixed).
- **Access.** 122 addresses were tried as a stranger, a removed member, somebody whose invitation was withdrawn and somebody who had not accepted yet: always "not found". A viewer could change nothing (50 addresses), an editor nothing that belongs to an owner. The rows of the database were compared before and after. Eleven kinds of forged sign-in were refused.
- **What reaches the AI.** Values of private columns, addresses and masked names did not reach the stand-in at any level tried. *Strict* sent no value of a cell. *No AI* sent nothing.
- **Outside AI programs.** Private columns, single people, "everybody but the smallest" and the second file of a table about people were refused, also after the first file was deleted. An ended token stays ended.
- **Hostile content.** Orders in cells, file names, column names and documents stayed data. Ten ways out of the sandbox and six harmful SQL statements were refused. Scripts in the names of teams, files and notes were shown as text. Zip bombs and XML bombs were refused.
- **Failures.** A killed worker is started again and its job is done after its lease. A killed backend comes back while the other one answers. With the database stopped every page and address says so in one sentence, and works again without a restart. Errors of the AI (limits, daily quota, outage, wrong key, empty or broken replies) go to the backup and then to a plain sentence without the text of the provider. A sixth waiting job is refused in words. Of two people who change one metric, one brief or one role at the same moment, one wins and the other is told; a team always keeps an owner.
- **Broken files.** 21 kinds of odd files and 6 of documents each got a table or a sentence, never a server error. The exceptions were fault 1 and fault 3.

## Upgrade

- **Empty database:** all 43 migrations were applied. A second run had nothing to do.
- **Database at 0029 with data:** there are no files 0024 to 0029, so "at 0029" is the state after 0023. The version of the app from that time put the data in. The 20 newer migrations were applied; the content was the same before and after, the audit chain stayed intact, a private mark and an old access token were still in force, and deletion worked.

## After the fixes

- All 215 test modules passed, none skipped (with the bridge for outside AI programs).
- The evaluation gate passed, with no wrong answer that was called checked.
- The type check and the production build passed.
- The steps of faults 1, 2, 3, 5, 7 and 8 were repeated in the running app. The slowest reply to `/health` while files with 300,000 letters in one cell were read was 0.4 s. Faults 4 and 6 are covered by their tests.
- No migration was added.

A file that loses lines between two quotation marks (fault 3) still gives figures without those lines, as in Excel. The app now says so and names the line; it does not guess where the value should have ended.

## After the fixes of the low faults

- All 216 test modules passed, none skipped. The evaluation gate, the type check and the production build passed.
- In the running app: sign-in with both stand-in providers, the headers, a page that tries to frame the app, a chart of Auto-Analyze, the downloads of a join (CSV, Excel) and of a brief (PDF), a UTF-16 file and an unreadable one, *Cancel*, a viewer's pages and a target with one decimal all behaved as expected. The quota message and the two plurals are covered by their tests.
- No migration was added.

## Not tested

- Google and GitHub themselves, real models, Claude Desktop and Claude Code, a real shared Google Sheet, your own export against Excel.
- The memory limit for code of the AI. It is switched on, but it was not attacked, so as not to disturb the computer.
