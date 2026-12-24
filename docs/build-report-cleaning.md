# Build report: one cleaning pipeline

One section for each step of section 19 of [the design](design/cleaning-engine.md). Every check used throwaway databases and folders, and stand-ins for the AI. The real database, `AST 2.0/data` and real models were not used.

"Checks" are the full backend suite, the eval gate, the type check and the build, on a copy of exactly what was committed. "Safeguards broken" means: one safeguard was taken out in a throwaway copy, and a test had to fail.

"Benchmark" is `evaluation.clean_score` on the dev split, full profile: 15 files, 795,906 cells. The frozen split was run once, at the very end; see the last section.

## Scores before the first step

| Measure | `legacy` | `stage0` |
|---|---|---|
| Files that crashed | 5 of 15 | 0 |
| Precision of all changes | 33.4% (4,370 of 13,092) | 100% (14,476) |
| Correct cells made wrong | 8,722 of 701,475 (1.2%) | 0 |
| Cells equal to the truth, before 89.9% | 89.2% | 91.6% |
| Cells touched in files without defects | 1.1% | 0% |
| Date columns with two readings: asked | 0 of 5 | 0 of 5 |

## Step 1: stop the proven silent changes

- **Checks:** 204 test modules on a copy: 196 passed in the first run, 1 was skipped (the outside client's environment is not installed) and 7 failed. Three of the seven met the new rules and were changed, see below (`test_api_audit_routes`, `test_several_backends`, `test_user_isolation`). `test_outside_calculate` needed the decided file of the eval gate. `test_chart_retry`, `test_old_index` and `test_roles` failed only because the computer was overloaded, and passed when they ran alone. All seven pass on the committed code. Eval gate 56 of 56, type check and build without a fault.
- **Benchmark:**

  | Measure | `legacy` before → after | `stage0` before → after |
  |---|---|---|
  | Files that crashed | 5 → 5 | 0 → 0 |
  | Precision of all changes | 33.4% → **100%** | 100% → 100% |
  | Correct cells made wrong | 8,722 → **0** | 0 → 0 |
  | Cells equal to the truth | 89.2% → **90.3%** | 91.6% → 91.1% |
  | Cells touched in files without defects | 1.1% → **0%** | 0% → 0% |
  | Date columns with two readings: asked | 0 → 1 (4 are in files that crash) | 0 → **5 of 5** |
  | Spaces | 80.6% → 85.4% | 100% → 100% |
  | Near copies found | 29% → 86% | 35% → 100% |
  | Exact copies "correct" | 88% → **0%** | 100% → **0%** |

  The last line, and the 0.5 points of `stage0`, are a decision and not a fault. The benchmark counts an exact copy as solved only when it is *removed*. Answer 14 says that copies are kept and shown. All of them are found (88 of 88 readable, 100 of 100). For the same reason `stage0` meets 20 of its 21 old targets. The target was not changed.
- **Safeguards broken:** 43, all caught. Two were missed at first: `$` with only `A$` beside it, and a time with an offset. Both have a check now.
- **Eval gate:** at first it failed: expenses 0 of 14 and invoices 1 of 19. The recorded replies are kept under the exact prompt, and the prompt describes the cleaned table. That table changed on purpose: 12 rows with a repeated `expense_id` are kept now, and `N.`, `W.` and `S.M.B.` are not joined with `North`, `West` and `SMB`. The expected answers ("300 claims", "4 regions") are true only after a person has decided these two things. The gate now names the decisions in `gate.json` and applies them to the file first. The questions, expected answers, recorded replies and baseline were not touched, and it passes 56 of 56. **What this does not show:** how the real AI answers about the undecided files. That needs a new recording with the real model.
- **Migration:** none.
- **What is new:** `number_text.py` (reads numbers strictly), `total_rows.py` (when a row is a total), `findings.py` (what a rule found, found nothing, did not apply, or failed). `test_silent_changes.py` holds every proof of section 3 except number 28, which is about answers and belongs to step 2.
- **Changes from the design:**
  - A total row that does not add up is still set aside when it is the last row, has only the label and numbers, and at least three other columns are filled in all other rows. The log says that the sum is not right. Otherwise a rounded total would be counted as data.
  - A row with one extra value at the end stays when its other values fit, and the extra value gets a column `extra_value`. If a comma may be part of a number (`30,1,200`) the whole row is set aside and said.
  - When every line has one field more than the header, pandas moved all values under the wrong names. This was not in section 3. The last column gets a name now, and it is said.
  - Upper and lower case variants are still merged alone until step 4, because the page that asks comes with step 5.
  - Units in one family (`2500 g` among kilograms) are still converted by the agent. `M`, `MM`, `G` and `MG` in capitals are not units.
- **Older tests changed, each because an accepted answer says the opposite:** the same claim kept once, and copies with one ID removed (proof 14, answer 14); a date column "assumed" day first (answer 2); `Pu.` read as Pune (proof 20); `May-45` read as 2045 (section 11); a last line with two filled cells taken away (section 6); a value called TOTAL that is not a sum (proof 12); the agent's negatives, future dates, swaps and percent scale (section 6). The repairs themselves are still tested, with the approval switched off. Two of the 12 frozen results have a new hash, each with its reason beside it: 12 rows with a repeated ID are kept, and `N.`, `W.` and `S.M.B.` stay (25 cells). Every other cell is equal. Three tests of the app use a file whose cleaning changes with the new rules: a copied row stays and a person can remove it (`test_api_audit_routes`), `--` stays until it is decided (`test_several_backends`), and a cleaned file is read from its version, so "worked out once" needs a fresh one (`test_user_isolation`).
- **Known gap:** nothing asks yet whether `N.` is `North`. They stay apart until a spelling proposal exists (step 7).
- **Risks:** more columns stay text than before, and until step 5 there is no page to answer the question. The log says what to correct in the file.

## Step 2: what is open is said beside every figure

- **Checks:** every backend module passes (one is skipped: `outside.test_bridge` needs an environment that is not installed here). The full run had 17 failures. 15 came from the load on this computer and pass when run again. 2 were real and are corrected: the note “since then” was written into the saved answer, and a migration test counted on the last file being the newest. Eval gate PASS, type check 0 errors, web build ok.
- **Benchmark:** unchanged. This step cleans nothing.
- **Safeguards broken:** 16, all caught. 3 of them were missed at first: a viewer who writes past the app, a state that names no version when its dataset is deleted, and an answer whose columns cannot be told. Each has a check now.
- **Migration:** `0042_cleaning_state.sql`, table `cleaning_states`: for one version of a dataset the names of rules, names of columns and counts, never a value. Members read, editors add, nobody changes a row, and it goes with its dataset.
- **What is new:** `data_cleaning/notice.py` looks up what is open each time a figure is shown, and never keeps it inside a cached answer. `metrics/notices.py` does the same for a metric. `tests/architecture/test_notices.py` reads the code and fails when a function opens a table and does not ask.
- **Where it stands:** answers, joins, Auto-Analyze and its follow-ups, the profile, history, saved items, metric pages and lists, watched figures, alerts, dashboards, explanations, investigations, briefs, and the PDF of a report and of a brief.
- **Changes from the design:**
  - The points come from the rules of step 1, because there are no proposals before step 5. `who` and `recipe` are in the record and stay empty until steps 5 and 6.
  - An answer that ran code and not a plan has no list of columns. They are searched in the code by name. When none is found, every open point counts as touching. That says too much rather than too little.
  - A viewer who is the first to look keeps the state only in memory, because a viewer may not write.
- **Risks:** the first look at a dataset runs the rules once, so the first answer about an older dataset takes longer. After that it is one row from the database.

## Step 3: measuring before building

- **Checks:** every backend module passes (one is skipped, as in step 1). The full run had 9 failures. 8 came from the load on this computer and pass when run again. 1 was real: the new scorer read the file past the app's only entrance (`test_na_policy_app`), and now goes through it. Eval gate, type check and build pass.
- **Benchmark:** three measures on the dev split, for the app as it is after step 1 (`app`: the real reader and the real rule cleaner). They are the baseline for the new pipeline.

  | Measure (section 16) | `app` |
  |---|---|
  | Files that crashed | 0 of 15 |
  | Precision of all changes | 100% (10,276) |
  | Correct cells made wrong | 0 of 701,475 |
  | Cells equal to the truth | 89.9% → 91.1% |
  | Look-alikes, 220 defects | 88 right, 22 asked, **110 silent**, 0 wrong |
  | Look-alikes, 198 correct ones | 0 false questions (at most 1.9% with 95% certainty), 0 changed |

  | 160 answers from 4 files | Right | Refused | Wrong, with a notice | Wrong and silent |
  |---|---|---|---|---|
  | Raw file | 41 | 92 | 0 | 27 (39.7% of those answered) |
  | `app` | 71 | 15 | 71 | 3 (2.1%) |

  The three silent ones ask about warehouses in a file where two columns are swapped in some rows. That rule comes with step 7.
- **Safeguards broken:** 14, all caught. 2 were missed at first: a frozen run that prints single cases, and a frozen run with changed look-alikes. Both have a check now.
- **Migration:** none.
- **What is new:** `evaluation/clean_look.py` has 20 kinds of defect, each with a file that looks alike and is right. `evaluation/clean_answers.py` asks 40 closed questions and compares the answers with those of the clean table. `evaluation/clean_adapter_app.py` scores the app itself and not one part of it. `MANIFEST_LOOK.json` holds the digest of the files, for both splits.
- **Frozen split:** the look-alikes and the answers have a frozen part of their own. It is scored in the same single run, after the same checks, and only sums are shown and logged.
- **Changes from the design:** two look-alikes may be asked about without counting as a false question, a decimal comma beside other numbers and a row called Total, because the design itself asks there. Variants 3 to 5 of the answers (new pipeline automatic, approved, clean) come with the pipeline.
- **Risks:** the files are made up. They show that a rule works, not how often a defect is met in real files.

## Step 4: operations, the check, versions, undo

- **Checks:** 209 of 210 test modules pass and 1 is skipped (outside.test_bridge, whose own environment is not installed). In the full run 5 failed: 4 went over their time limit on a busy computer and passed alone, and `test_versions` found that a function had got another shape, which was corrected. Eval gate PASS, type check and build clean.
- **Benchmark:** the new pipeline with automatic steps only (`engine`), on the dev split.

  | Measure | `app` | `engine` |
  |---|---|---|
  | Precision of all changes | 100% (10,276) | 100% (31,416) |
  | Correct cells made wrong | 0 of 701,475 | 0 of 701,475 |
  | Cells equal to the truth | 91.1% | 91.1% |
  | Look-alikes, 220 defects: right, asked, silent, wrong | 88, 22, 110, 0 | 88, 33, 99, 0 |
  | Look-alikes, 198 correct ones: false questions | 0 | 0 |
  | 160 answers: right, refused, wrong with a notice, silent | 71, 15, 71, 3 | 68, 15, 74, 3 |

  Three answers fewer are right, because spelling variants are now a question and no longer merged unasked. They are said to be open.
- **Safeguards broken:** 33 of 33 are caught. In the first round 2 were not: a check that only the row numbers fail, and a list of operations from a viewer. Both have a test now.
- **Migration:** `0043_cleaning_lists.sql`, table `cleaning_lists`: the list of operations of a version, its digest, the digest of the raw file and the exact effects. The database refuses a list for another file, for a version that something else made, and one that was not verified. Nobody changes a row.
- **What is new:** `clean_ops.py` is the closed list of operations. `text_table.py` reads the file as text and accounts for every line. `clean_plan.py` decides what is certain and what is a question. `clean_apply.py` does the operations, and `clean_check.py` does them a second time with code of its own, straight from the bytes of the file. It may import only the list of operations, and a test holds that. `clean_versions.py` saves, replays and undoes.
- **How the two computations were compared:** 623,124 made-up texts for each of three starting numbers. The first runs found a two-digit year with "PM" that was guessed, "+5 -" read as a number, "Rs.5" and minus zero. All are fixed, and the last runs have no difference.
- **Changes from the design:**
  - The mark of a cleaning is kept inside the Parquet file, so another list gives another SHA-256 even when the cells are the same.
  - `audit_ledger.py` stays as it is, because `audit` may import nothing of the app. The trail is made from the operations in step 5, and that closes both gaps.
- **Not there yet:** the app does not use this pipeline before step 5. "Several rows for one key" needs the roles of columns, which come with step 7.
- **Risks:** a large file is read into memory as text. Until step 8, files over 50 MB stay uncleaned, as before.

## Step 5: a person reviews and decides

- **Checks:** 211 of 212 test modules pass on the committed code and 1 is skipped (as in step 1). The full run had 5 failures. 2 went over their time limit on a busy computer and passed alone. 3 were real: the lists of all routes in `test_roles`, `test_user_isolation` and `test_sign_in_rules` did not know the new routes. They do now, so each of them is tried as owner, editor, viewer, former member and stranger. Eval gate PASS, type check and build clean.
- **Benchmark:** unchanged on all three measures. This step adds who decides, not what is found.
- **Safeguards broken:** 22 of 22 are caught. In the first round 3 were not: two checks of who decides, where only the database said no, and the comparison with what the card promised. Each has a test now.
- **Migration:** `0044_cleaning_decisions.sql`: `cleaning_proposals` (what a page showed: rule, column, counts and a digest, never a value from a cell) and `cleaning_decisions` (who, when, which choice, by which right). `ast_cleaning_right()` says who may decide, and a trigger on `datasets` holds the same rule for the table in use.
- **What is new:** **Look at the cleaning** on the page of a file. Each card shows a sentence, the choices, what each choice does to the figures, and up to five examples read from the file at that moment. Equal questions share one card. The automatic steps are in one folded list and each can be taken back. The audit trail of such a table is made from its operations, for every cell.
- **Who decides:** the person who added the file. An owner can when that person is gone, may only look, or has not reacted for 7 days. The decision keeps by which right it was made.
- **Changed for users:** another editor could clean any file until now. That is refused now, also by the old buttons, by the Data Quality Agent and by the database.
- **Changes from the design:**
  - The state of a cleaning is only the uploaded file and the decisions. An undo is a decision as well, so nothing has to be kept twice.
  - The 7 days begin when the page has shown a question for the first time.
  - "Set aside" and "Leave blank" are offered where they fit, not on every card.
- **Not switched on:** a file gets the new cleaning only when a person presses **Use the new cleaning**. Whether new files get it at once is decided after step 7, when it is as good as the old one for every kind of defect.
- **Risks:** the examples show values of the file to members of the workspace. They are not kept and not logged.

## Step 6: a recipe for each regular table

- **Checks:** 212 of 213 test modules pass on the committed code and 1 is skipped (as in step 1). Eval gate PASS, type check and build clean. Three tests were added to `test_recipes` after that run, and the module passes with them.
- **Benchmark:** unchanged on all three measures. A recipe repeats what was decided and finds nothing new in a first file.
- **Safeguards broken:** 21 of 21 are caught. In the first round 3 were not: a held file that is tried a second time, the words of a private column in a recipe, and words that nobody decided about. Each has a test now.
- **Migration:** `0045_cleaning_recipes.sql`: `feed_recipes`, one row for each version. Only the person who made the regular table, or an owner, can add one, also past the app. `cleaning_decisions.recipe` says which version of a recipe gave an answer.
- **What is new:** a newer file is cleaned with the answers of the file before, checked as always and used at once when it fits. It needs no person and no AI call. `tests/monitoring/test_recipes.py` has a pair of files for each line of the table in section 12.
- **A file is held** when a column that is used has another name, when the order of the dates, the decimal sign or the currency changed, when many more texts cannot be read, when the usual size is 50 times another one, or when most values of a column are new.
- **An answer of the recipe never releases a held file.** Only a person does, for that file.
- **Said:** the metric says that newer data waits. An alert says when the cleaning was changed after the current file came.
- **Changes from the design:**
  - A recipe gets its first version when a file is decided with the new cleaning. Regular tables without one work as before, with the reason `cleaned`.
  - "Keep only the first of each copy" is repeated only up to three times the share of rows it was agreed for, or 5%. For more, a person is asked again.
  - A currency sign that appears or goes also holds the file.
  - Sentences about waiting data say "the person who added it" and give no name, because briefs and AI programs can read them.
  - There is no question about a changed size yet. A person says yes with "Use it as it is".
- **Risks:** the limits 50 times, 50% and 5% are start values. The recipe keeps the known values of category columns until the regular table is deleted, also when the file they came from is deleted.

## Step 7: values that look wrong

- **Checks:** 208 of 214 test modules passed in the full run and 1 was skipped (as in step 1). The other 5 (`test_cleaning_notice`, `test_old_index`, `test_roles`, `test_typed_question_privacy`, `test_sandbox_indexers`) ran into time limits while the computer was overloaded, and each passed when run again alone. Eval gate PASS, type check and build clean.
- **Benchmark** (dev split, before → after this step):

| Measure | Before | After |
|---|---|---|
| Defects with a look-alike: right / asked / silent / wrong, of 220 | 88 / 33 / 99 / 0 | 88 / 132 / **0** / 0 |
| False questions on correct look-alikes, of 198 | 0 | 0 |
| Correct cells made wrong, of 701,475 | 0 | 0 |
| Precision of what is touched or marked | 100% | 100% |
| Cells or rows marked in files without defects | 0 | 0 |
| Wrong answers without a notice, of 160 | 3 (2.1%) | **0** |

- **Found, by type** (dev split): impossible values 102 of 102, units 36 of 36, percent scale 32 of 32, lost zeros 67 of 67, swapped values 104 of 104, near copies 100 of 100, end before start 53 of 59, 100 times too large 86 of 103, future dates 80 of 100. The other 20 future dates are in columns where the order of day and month is still a question. They are found once that is answered, and the test checks it.
- **Not found:** keys that belong to no row of another file (68). That needs two files, and the design does not ask for it.
- **Safeguards broken:** 22, all caught. 9 of them were missed at first: the tests did not hold correct data that a wider rule would ask about. Those tests were added.
- **Migration:** none.
- **What is new:** `data_cleaning/clean_detect.py`, with 14 checks. Nothing looks at the name of a column: with `c1`, `c2`, `c3` the same questions about the same cells come out. Rules between columns (A × B = C, A + B = C, one date never before another, one name for each code) are found in the data and only point at rows that break them.
- **A new operation:** `blank_cells` leaves chosen cells blank. It always needs a person.
- **Changes from the design:**
  - Values that are only far from the others are said and not asked. A question about each large order would be a false alarm.
  - A refund in a column of money is said and not asked.
  - A rule between columns needs 95% of the rows, not 99%. With 99%, two mistakes in 130 rows hide the rule that shows them.
  - There is no question "Is `ref` a code or a quantity?".
  - A step whose answer is about chosen rows is not repeated by a recipe.
- **Time:** 100,000 rows with 10 columns: 8.8 s for all rules together, 2.1 s of it for these checks, on a busy computer. The goal is 10 s.
- **Risks:** the benchmark holds only the mistakes that its author thought of. A wrong value that looks normal is not found.

## Step 8: large files

- **Checks:** 201 of 215 test modules passed in the full run, on a computer that was overloaded. 11 failed and 3 were skipped. Of these 14, 12 passed when run again with nothing else heavy beside them, `test_bridge` is skipped as in step 1, and `test_cleaning_job` showed a real fault (below). After it was fixed, that module and the 14 others that use the corrected file passed. Eval gate PASS, type check and build clean.
- **Benchmark:** the same figures as after step 7. The reader is another one inside and gives the same result on all 145 files of the dev split.
- **The same result as in memory:** files of 1, 5 and 49 MB give exactly the same cards, the same list of operations and the same table in the job as in memory (49 MB: 860,749 rows, compared with the final code). At 195 MB only the job was run, and its second computation agreed.
- **Time and memory:** On a computer that was busy with tests: 49 MB (860,749 rows): 9.5 minutes to look, 5.5 to apply. 195 MB (3,425,403 rows): 22.5 minutes to look, 21 to apply, both inside the limit of 4.6 GB. A job is stopped after 45 minutes.
- **Safeguards broken:** 19, all caught. 4 of them were missed at first. Tests were added: a card that shows another result, a version that changed while the job worked, a cancel just before saving, and two pages that open at the same moment.
- **Migration:** 0046, `cleaning_work`: one row for each look at a large file and for each press of Apply.
- **What is new:** a file over 5 MB is looked at and cleaned by a job, in a process of its own with a memory limit (`data_cleaning/clean_large.py`, `jobs/cleaning_job.py`). Files over 50 MB, which were used as they came until now, can be cleaned. The page shows how far it is and has a Stop button.
- **A job that stops leaves nothing:** cancelled, out of memory, out of time, killed, or the dataset deleted. The version, the decisions and the end of the job are one transaction.
- **Changes from the design:**
  - Not DuckDB in parts but the same Python reader as for small files, made to use less memory and half the time. Two readers would be two sets of rules about headers, totals and quotes. One reader cannot disagree with itself.
  - The cards of a large file are kept in the database until the file changes, with their few examples. The design wants no example values there. Without them, every visit to the page would read the whole file again. They go with the dataset, and only members of the workspace can read them.
  - The list of every changed cell is offered up to 15 MB.
  - A workbook may have 5 million cells. A larger one is refused with a sentence.
  - Newer data over 5 MB for a regular table is still cleaned in the step that brings it, not by this job.
- **Found by the last tests:** switching off a step of a large file always failed, with nothing changed. The check of what the card had shown did not expect a card without a picture of the result. It is fixed, and a test does it.
- **Risks:** a large file with many different texts needs more memory than one of the same size with few. If it is too much, the user reads that and nothing changes.

## Step 9: one AI call, and the old agent is gone

- **Checks:** 204 of 207 test modules passed in the full run and 1 was skipped (as in step 1). 2 failed for real reasons: the page of a person's activity still named the route of the agent that is gone as one that exists, and the new AI call did not say at the call what it sends. Both were fixed, and the two modules and those around them passed after that. Eval gate PASS, type check and build clean.
- **Benchmark:** the same figures as after step 7. The AI changes no result by itself, and the benchmark makes no call.
- **Counted calls** (stand-in model): a new layout 1, a known layout 0, a file without questions 0, with *No AI* 0, four presses at once 1, after a failed call 0 more.
- **Safeguards broken:** 18, all caught. 8 of them were missed at first, because a second safeguard behind each gave the same result. Tests were added that look at each one directly.
- **Migration:** `0047_cleaning_help.sql`: one row for each layout of a workspace, so that a layout is asked about once. It is deleted with the dataset it was asked for.
- **What is new:** `data_cleaning/clean_ai.py`. The AI can only choose among ids that it was given: a choice that the card offers anyway, a role from a fixed list, two values of one column. A choice gets the mark "Suggested by AI, not checked". A pair of values becomes a question.
- **What is sent:** names, types, shares, shapes of texts, and the values of columns with few of them. Never a row, a private column or a value with an email or phone number. With *Strict*, only names and types.
- **Gone:** the Data Quality Agent with its prompts, its route and nine test files that tested only it. Versions that it made stay as they are and can be read. A job of it that still waits ends with a sentence.
- **Moved:** a version whose stored file was altered used to be replaced by the agent. The cleaning page does that now.
- **Changes from the design:**
  - The call is made by a button and not when the page opens. A call costs one of the daily number, and most files need none.
  - The AI writes no wording for a card. A sentence of a model beside a decision could talk somebody into it.
  - `clean_schema.py` stays as it was; only its part about how columns look is used.
  - When the main provider is down, the backup answers in its place, as everywhere in the app. That is one counted call.
- **Left:** `/clean/fill` and `/clean/scale` still work, but no page uses them any more.
- **Exemption in a test:** the check that no value of the benchmark is written into the rules allows two words in `clean_plan.py`: `off` (the name of a switch) and `-999` (a usual stand-in for "missing").
- **Risks:** no real model was used. How good the suggestions are is not measured.

## First attack, after step 5

A separate agent attacked the code of step 5: the cleaning itself, who decides, and the borders between workspaces. By the time it had finished, steps 6 to 9 were built. So its findings are fixed in one commit on top of them, and not between steps 5 and 6.

- **Between workspaces: nothing found.** Strangers, former members and forged workspace ids got nothing, through the pages and directly against the database.
- **Checks:** 207 of 209 test modules passed in the full run and 1 was skipped (as in step 1). 1 failed for a real reason: the new check of how many rows go did not expect the card of a step, so switching off a step of a large file failed, as before in step 8. It was fixed, and that module and the 19 others that use the corrected file passed after that. Eval gate PASS, type check and build clean.
- **Benchmark:** no figure changed: precision 100%, 0 of 701,475 correct cells made wrong, right values 89.9% → 91.1%, look-alikes 88 right / 132 asked / 0 silent / 0 wrong. The benchmark held none of these faults, which shows its limits.
- **Safeguards broken:** 44, all caught.
- **Migration:** `0048_cleaning_rights.sql`.

| Found | Now |
|---|---|
| **Values changed without a word** | |
| `0101.21` became 101.21; long numbers with a sign or groups, and telephone numbers, became rounded numbers | They stay text |
| The offset and the fraction of a second of a time were dropped | The fraction is kept. The text with its offset stays beside the time |
| In a column in percent, plain amounts were read as percentages; amounts without a currency were taken for the others' | A question each |
| Dates written in both orders were partly read while the question waited | None is read before the answer |
| **Rows and answers** | |
| "Copies" removed more rows than the card said (rows equal only after reading) | Copies are rows with the same text in the file, in the card and in the step |
| Rows above the names were left out silently | A question with their number |
| An answer about one sheet of a workbook was used for another one | Each sheet has its own questions |
| An answer about more than 5,000 rows was called done and did nothing | It works up to 1,000,000 rows. An answer that cannot be applied is refused with a sentence |
| A formula without a result, an Excel error or another alphabet gave wrong or blank cells silently | Each is said |
| **The second computation agreed with wrong tables** | It reads the workbook again itself, tests that every line left out has a reason that fits it, and compares names, side texts and marks |
| **Rights** | |
| An owner got the 7-day right although nothing waited, or never after going back | Only while a question has waited for 7 days, and the uploader neither answered nor went back in that time |
| Past the app, another editor could take the table in use away, or call a decision automatic | The database refuses both |
| **Size and time** | |
| A 5 KB workbook with one value in its last cell took all the memory, in the whole app | A sentence. The size is looked up before the file is opened |
| Long runs of spaces, one very long cell or many waiting texts took minutes or gigabytes | Seconds |
| **Smaller ones** | Long names are cut, and it is said. An answer that changes no cell is kept. The list of changes cannot run formulas in a spreadsheet. No value of a first row is stored as a name |

- **Found while fixing:** a file with names and no rows made the value checks fail. 7,000 random files with random answers now give no difference between the card and the result.
- **An answer can make another one pointless:** joining "pune" and "Pune" makes two nearly equal rows equal. Then nothing is applied, and the page names the question to leave out.
- **Accepted, not changed:** somebody who already knows the id of a dataset can learn from a database error that it exists, but only with direct access to the database. An editor with such access can also store a proposal with a false digest; no decision can be made with it. `PEN 12` is read as twelve Peruvian sol.
- **Not attacked:** joins, metrics, alerts, saved answers and what is sent to the AI. They are part of the second attack.

## Step 10: AI programs outside of the app are told

- **Checks:** 209 of 210 test modules pass and 1 is skipped (as in step 1). Eval gate PASS, type check and build clean.
- **Benchmark:** unchanged. This step cleans nothing.
- **Safeguards broken:** 14, all caught.
- **Migration:** none.
- **What is new:** `outside/open_points.py`. `list_data` and `describe_dataset` give the number of open points. `calculate` also says how many of them touch the columns that were used, and which columns. `get_answer` gives a fixed sentence.
- **Never given:** a value, an example, which kind of question is open, or who decides.
- **Files about people:** when a file belongs together with other files about the same people, its number of rows is already held back, because two numbers could be compared. The number of open points is held back in the same cases, and the sentence is then always the same.
- **With *Strict*:** the numbers and the fixed sentence. With *No AI*: nothing.
- **No approval:** there is no tool for it, and an access token opens no page of the cleaning. Asking does not count as a person having seen a question, so the 7 days of an owner do not begin.
- **Changes from the design:**
  - `get_answer` names no column, because the columns that were used say what was asked, and a question is not always given.
  - A file that nobody has looked at since its upload has no number in the list, and not 0.
- **Not changed:** the names, descriptions and fields of the tools, so the approved list of them is the same.
- **Risks:** the sentence asks the AI program to pass the note on. Whether it does is up to that program.

## Second attack, after step 10

A separate agent attacked what the first attack left out: recipes and regular tables, large files, the AI help, AI programs outside of the app, metrics, and the database rules of steps 6 to 10. It reported 16 findings, 6 of them serious.

- **Between workspaces: nothing found.**
- **Checks:** 211 of 212 test modules pass and 1 is skipped (as in step 1). Eval gate PASS, type check and build clean. A fuzzer compared what the cards promise with what happens in 8,682 cleanings, without a difference.
- **Benchmark:** on the dev split the same figures as after step 8: precision 100%, 0 of 701,475 correct cells made wrong, 91.1% of the cells match the truth (89.9% before). Look-alikes: 88 right, 132 asked, 0 silent, 0 wrong of 220. Answers: 0 of 160 silently wrong.
- **Safeguards broken:** 32, all caught. 7 of them were missed at first, and tests were added. Two more pieces of code turned out to do nothing that another one did not do already, and were removed.
- **Migration:** `0049_after_the_second_attack.sql`.

| Found | Now |
|---|---|
| **Serious** | |
| With more than 20 words written in two ways, the recipe turned the remaining different words into one word | Each word stays its own, also in the last question that is about many words |
| The text beside a private column (`pay_original`) was not private, for the AI and for programs outside of the app | What stands beside a private column is private with it |
| A private column that was given the name of an old column lost its mark | The mark counts under both names |
| A program outside of the app could ask for the same sum before and after a decision about one row, and work out that person's value | For data about people it gets figures from the first version it asked about. This was only so for regular tables |
| Any answer about a column released a held file, also one in euros instead of rupees | An answer settles only what its question was about |
| An answer about 1 row called "Total" was used for 15 rows, and one about percentages for the opposite case | Answers about some cells count for at most three times that share of the rows. A percent scale is asked about in each file |
| **Medium** | |
| Going back to the file as it came did not take the answers back, so the next file repeated them | The decisions are open again, and the recipe has no answers |
| A metric stayed without values after "Keep as it is" | A reason that somebody can settle is not kept with the metric. The answer starts a new check |
| A first row with a mail address or a date could be taken for the names, with no question, and its cells reached the AI as names | It is a question. Until it is answered, the AI help sends nothing |
| 57 KB of new words took 88 seconds with a recipe | 900 new words beside 200 known ones take seconds |
| Past the app, another editor could change what the page shows to the person who decides, or what the AI suggested | The database accepts both only from the person concerned |
| **Small** | |
| A new sheet in a workbook was not mentioned | The file is held, and the sheet is named |
| The words of a column that was marked private later stayed in the recipes | They leave every version of the recipes |
| Fewer than 10 numbers of another size, and a text column that became numbers, were not mentioned | Both are said. The size is compared from 3 numbers on |

- **Also changed:** a large file is no longer cleaned a second time for the recipe. When it cannot be looked up whether a date waits, no metric over time is computed.
- **Accepted, not changed:**
  - A column such as `assigned` whose cells are full names is not recognised as personal data by its name or its cells. An owner or editor can mark it as private.
  - A file of 5 to 50 MB that arrives for a regular table with a recipe is cleaned while the page waits. The agent measured 47 seconds for 7 MB.
  - While a file waits for the question which line holds its names, the ordinary questions to the AI still send the names as they are.
- **Not reached by either attack:** dashboards and alerts with real figures, a file deleted during a job, and a systematic search of the logs for values.

## The frozen split, run once at the end

Run on 25 December 2026 at commit `a3b265e`, with the adapter `engine` and nobody answering a question. The log is `AST 2.0/eval_data/clean_bench/FROZEN_RUNS.jsonl`. Nothing was changed after it, and single cases were not looked at.

| Measure | Before the work, old cleaner, dev | Final engine, dev (15 files) | Final engine, frozen (19 files) |
|---|---|---|---|
| Files that crashed | 5 | 0 | 0 |
| Precision of all changes | 33.4% | 100% | 100% (333,888 changes) |
| Correct cells made wrong | 8,722 of 701,475 | 0 of 701,475 | 0 of 1,049,683 |
| Good rows removed | see the first table | 0 | 0 of 127,510 |
| Cells that match the truth, before → after | → 89.2% | 89.9% → 91.1% | 70.7% → 92.2% |
| Unclear date columns that were asked about | | 5 of 5 | 7 of 7 |
| Look-alikes: right / asked / silent / wrong | | 88 / 132 / 0 / 0 of 220 | 88 / 132 / 0 / 0 of 220 |
| False questions at correct look-alikes | | 0 of 198 | 0 of 198 |
| Answers that are wrong with no warning, raw data → engine | | 39.7% → 0% | 52.9% → 0% |

**What holds:** no damage, and no wrong answer without a warning, also on files that nobody had looked at.

**What does not hold as well as on the dev split:** some defects are found less often. They are neither changed nor asked about.

| Defect | Found, dev | Found, frozen |
|---|---|---|
| A word written in two ways (`category_variant`) | 103 of 103 | **0 of 242** |
| Yes and no written in several ways | 4 of 4 | 0 of 4 |
| A percent on another scale | 32 of 32 | 43 of 99 |
| A stand-in for "missing" (999, N/A) | 100 of 104 | 145 of 243 |
| A unit that differs | 36 of 36 | 54 of 72 |
| An amount that is 100 times too large | 86 of 103 | 179 of 243 |
| A key that is in no other table | 0 of 68 | 0 of 171 |

- The reason is not known. To look for it in the frozen files would mean tuning on them. The next step is new dev files of other kinds, and the frozen split stays as it is.
- A key without a partner is not looked for by design: one file does not show it.
- "Wrong" answers of the engine (72.5% of those it gave) all come with the sentence that a question about these columns is open. They become right when somebody answers, which this run does not do.

## After the frozen run: three weak spots

**These fixes came after the frozen run of 25 December 2026, so its scores do not measure them.** The frozen split was not run again and its files were not opened. While searching the code, a few lines of the frozen settings came on the screen: names of people and cities, column names, and sizes of files. None is about these three kinds of mistake, and the lists of frozen words were not read. After the rules were written, a test that guards the frozen words failed and named nine of them that were also in the new lists of words for yes and no and for "missing". Nothing was changed in the rules because of that. The rules for words written in two ways hold no such list.

The misses were rebuilt in new development files, `evaluation/clean_forms.py`: 75 forms of the three mistakes and 33 kinds of correct data that only look like them, three files each. The forms are those that spreadsheets and exports commonly hold. Whoever wrote the fixes also wrote the forms, so a full score there shows that the fixes work, and not how much is found in files of other people.

### Words written in two ways

**Cause.** Two words were compared after evening out capital letters, spaces and one full stop, and nothing else. `Garden-Tools`, `Garden_Tools`, `GardenTools`, `Health and Beauty` and `Healtth` were words of their own, with no question. There was also a fault: one sign that is not English, also an unseen one such as a hard space, switched off the comparison of capital letters for that cell, so it never met its twin.

**Fix.** The comparison leaves out hyphens, underscores, slashes, "&" and "and" between letters, quotes and unseen signs. A rare word that is one letter away from a frequent one is a question too. All of it is only asked. Texts with digits and words of fewer than five letters keep every sign, and accents always count, so "A+" and "A-", "C" and "C++", or "Peña" and "Pena" are not even asked about. In columns that hold people, a letter more or less is no question: Ben Carter and Ben Cartek are two people.

**Also fixed.** A remembered answer about many words could have joined two of them that were never joined with each other. It now counts only for words that were one word in that answer.

| New files | n | Silent before | Silent after | Right once answered | Made wrong |
|---|---|---|---|---|---|
| Words written in two ways | 57 | 51 | 0 | 57 | 0 |
| Correct words that look like it | 48 | | 0 asked | | 0 |

**Not found:** short forms (`Dept.`), another order of the words, a lost accent (`Munchen`), a plural, two slips in one word, and a slip in a word that is not ten times in the column.

### Yes and no

**Causes.** Only yes, y, true, t, 1 and their opposites were known. One other word such as "maybe" cancelled the question. Two words of different pairs ("Yes" and "N") counted as normal. A column with mostly 1 and 0 was treated as numbers, so the wrong question was asked.

**Fix.** On/off, enabled/disabled, ticks and the pairs of five more languages are known. Up to 5% other words do not hide the question, and the card says that they would be blank with their text beside them. The question comes before the one about numbers. One pair alone, such as Y and N, is not asked about, and neither are N and S, which can be north and south.

| New files | n | Silent before | Silent after | Right once answered | Made wrong |
|---|---|---|---|---|---|
| Yes and no in several ways | 45 | 21 | 0 | 45 | 0 |
| Correct columns that look like it | 24 | | 0 asked | | 0 |

**The frozen split no longer measures this fairly.** Four of the words here ("enabled", "disabled", "1.0", "0.0") and five of those for "missing" ("unknown", "not available", "n.a.", "nil", "tba") are also in the frozen vocabulary. They were chosen as common words before a test named them. The owner of the project allowed exactly these nine, by name, in `test_clean_bench`; any other frozen word still makes that test fail. A later frozen run would find these forms because the words are in the code, so its score for yes and no and for stand-ins must not be used as proof.

**Not found:** words outside of the list, such as "active" beside "yes", and a column with more than 5% other words.

### Stand-ins for "missing"

**Causes.** Only 13 words were known, so "Unknown", "N.A.", "(blank)" and "?" passed as values. 999 was compared as a text, so "-999.00" and "99999" were not seen. In a column of codes nobody looked, not even for "N/A". A day such as 1900-01-01, which many programs write for "no date", was never questioned.

**Fix.** More words and signs are asked about, also in columns of codes. Numbers are compared by their value. A first day of a calendar is asked about when it is more than five years from every other date. "Unknown" is a question of its own beside "N/A", because it is more often a real value.

| New files | n | Silent before | Silent after | Right once answered | Made wrong |
|---|---|---|---|---|---|
| Stand-ins for "missing" | 123 | 84 | 0 | 123 | 0 |
| Correct values that look like one | 27 | | 0 asked | | 0 |

Before the fix, 3 files counted as wrong and not as silent, because the score took "-9999.0" for another number than "-9,999.00". That form is now "-9999.00" in the files, and the one with a comma is in the test.

**Not found:** 999 where other values are of that size, as among prices, and stand-ins such as 0, 12345 or "x".

The frozen split no longer measures this fix fairly either, for the reason given under "Yes and no".

### Checks

- With all three fixes: 212 of 213 test modules passed, 1 skipped (`tests.outside.test_bridge`), 0 failed; eval gate, type check and build passed. For the states after the first and after the second fix alone, the modules next to the cleaning were run and not the full suite.
- In an earlier run of the full suite the guard of the frozen vocabulary failed because of the nine words. With them allowed by name, each of the 8 other words of that vocabulary that were tried still makes it fail.
- 39 of 39 broken safeguards were caught. Three were missed at first: two tests got sharper, and one rule that was there twice was removed.
- The development scores from before are the same: 0 correct cells made wrong, look-alikes 88 right, 132 asked, 0 silent, 0 wrong of 220, 0 false questions of 198, and no wrong answer without a warning.
- On the old development files, 4 of 104 stand-ins still count as missed. They are "n/a" in columns of dates that wait for the order of day and month. The answer to that makes them blank.
- The first version of the rule for slips asked about two people with nearly the same name in 11 of the 198 look-alikes. The rule for columns with people came from that.
- A plan for 150,000 rows took 26.7 seconds instead of 23.4 in one run.

### An unseen set, made by somebody else and run once

After the three fixes were committed (`6edc4c6`), a separate agent made 270 small tables: for each of the three mistakes 60 with the mistake and 30 correct ones that only look like it. The scorer was finished before the set existed. The set was run once, on 25 December 2026, and nothing in the cleaning, the scorer or the set was changed because of the result.

| Cells with the mistake | Cells | Right or asked about | Silent | Made wrong | Tables found whole | in part | missed |
|---|---|---|---|---|---|---|---|
| Words written in two ways | 1,125 | 378 (33.6%) | 747 | 0 | 17 of 60 | 9 | 34 |
| Yes and no | 6,453 | 2,449 (38.0%) | 4,004 | 0 | 16 of 60 | 19 | 25 |
| Stand-ins for "missing" | 931 | 783 (84.1%) | 148 | 0 | 47 of 60 | 4 | 9 |

| Correct tables that look like a mistake | Tables | Asked about | Cells changed without an answer |
|---|---|---|---|
| Words | 30 | 2 | 0 |
| Yes and no | 30 | 0 | 0 |
| "Missing" | 30 | 9 | 0 |

**What this says.** No cell was made wrong without an answer. But the full scores on the development files above do not hold for files of somebody else: most words and most yes/no variants of this set are still passed over in silence. On the correct tables 11 of 90 got a needless question, where the development files had none.

**When a person says yes to everything.** Then all marked cells are right in 17, 16 and 48 of the 60 tables.

- *Words:* 31 marked cells end with a value that is not the usual spelling. In three tables two rare spellings were joined with each other and not with the usual one; in the fourth, sizes were also converted to one unit, which rewrote 68 correct cells there too.
- *Yes and no:* 400 marked cells count as wrong. In all of these tables only the question about spelling came, so "yes", "Yes" and "YES" became one word and not a true or false. For the same reason part of the 38.0% is a question about capital letters and not about yes and no.
- *Correct tables:* a yes to a needless question does harm: 444 correct cells in the 9 tables for "missing" would be blank, for example `NA` as the code of Namibia or "None" as a level of damage, and 29 in the 2 tables for words (`304L`, `2.0.1`).

**What was missed most.**

- *Words:* swapped, doubled or wrong letters in these tables, accents, short forms, codes beside names, British and American spelling, plurals, another order of the words, another language. "Ampersand or and" was missed in one table too, although the fix was made for that mistake.
- *Yes and no:* most other languages, words of the column beside yes and no (active, passed, present), and yes or no with a remark. "1.0/0.0 beside 1/0" was missed as well.
- *Missing:* 99, -1, a year 0, 9999-12-31, codes and phone numbers of zeros, invented e-mail addresses, Dutch words.

**How blind it was.** The agent worked in an empty folder with a description of the three mistakes and no examples. Its log shows that it opened nothing of the project. But its starting context held the titles of the last commits, which name some forms that the fixes handle, the messages of the project owner, and one line of notes. It says that it did not choose forms by them; some of those forms are common and are in the set. So the set is not perfectly blind, and any help from this would make the scores better and not worse. The truth of a few tables can be disputed, such as old and new names of a place, or 9999-12-31, which some programs use for "no end". They were all kept.

**It can be used once only.** The forms have been read now. Whoever changes the rules after this needs another set.

The files are in `AST 2.0/eval_data/clean_unseen`: `cases.json` (SHA-256 `fe7f08cd3d8f3b2e37ab77283c094674dab75854b3364dcc7aba5cf4ee7c63b5`, with LF line ends), `make_set.py`, which writes it, `forms.md`, and `result.json`, the result of the one run. The scorer is `evaluation/clean_unseen.py`.

With the set, its scorer and the scorer's test added: 213 of 214 test modules passed, 1 skipped (`tests.outside.test_bridge`), 0 failed; eval gate, type check and build passed.
