# Build report: one cleaning pipeline

One section for each step of section 19 of [the design](design/cleaning-engine.md). Every check used throwaway databases and folders, and stand-ins for the AI. The real database, `AST 2.0/data` and real models were not used.

"Checks" are the full backend suite, the eval gate, the type check and the build, on a copy of exactly what was committed. "Safeguards broken" means: one safeguard was taken out in a throwaway copy, and a test had to fail.

"Benchmark" is `evaluation.clean_score` on the dev split, full profile: 15 files, 795,906 cells. The frozen split is run once, at the very end.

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
