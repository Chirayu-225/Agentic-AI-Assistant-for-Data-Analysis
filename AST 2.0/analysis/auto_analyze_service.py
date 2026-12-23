"""
auto_analyze_service.py — proactive, one-click dataset intelligence.

Given a CSV, produces:
  1. Up to 5 ranked business insights, each paired with a concrete action
     (reuses profiler.build_auto_analyze_prompt, already written for this).
  2. Up to 3 visualisations chosen specifically to make those insights
     land visually — not a generic "chart every numeric column" dump.

WHY THIS IS A SEPARATE, USER-TRIGGERED ENDPOINT (not automatic on upload)
    Same reasoning as cleaning_agent.py: this costs several real LLM calls
    (1 for insights, 1 for the chart plan, up to 3 more for chart code),
    so it should be something the user knowingly asks for, not a cost
    incurred silently on every upload.

HOW IT REUSES EXISTING INFRASTRUCTURE
    - profiler.py's build_dataset_profile / format_profile_for_llm for the
      statistical picture handed to the LLM (same profile the interactive
      insight box already uses).
    - query_engine.py's build_chart_code_prompt + extract_and_clean_code
      for turning a chart spec into code, identical post-processing to the
      interactive analysis query path.
    - sandbox_limits.run_sandboxed for executing that code — the exact
      same trust boundary every other piece of LLM-generated code in this
      app goes through. Not a new attack surface.

    A single bad chart (LLM proposes an unanswerable spec, or the
    generated code fails) does not fail the whole request — insights
    always come back if they succeeded, and each chart reports its own
    success/error independently.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import re
import threading
from typing import Any

import numpy as np
import pandas as pd

from data_cleaning.cleaning import rule_based_clean
from storage.cache_layer import cached_rule_clean
from collections import OrderedDict

from llm import gate
from llm.resilience import DeadlineExceeded, UserFacingError
from security import sending
from security.error_values import for_the_ai, without_private
from ingestion.file_reader import read_tabular_file

UNREADABLE_FILE_ERROR = "This file could not be read as a table. Check that it is a valid CSV or Excel file."


def _read_csv(csv_bytes: bytes, filename: str) -> pd.DataFrame:
    # Thin wrapper kept so call sites below don't need touching — the
    # real work (including Excel support) lives in file_reader.py, shared
    # with analysis_service.py, cleaning_agent.py, and profile_service.py.
    return read_tabular_file(csv_bytes, filename)


def _cleaned(raw: pd.DataFrame, csv_bytes: bytes, table: pd.DataFrame | None) -> pd.DataFrame:
    """The table to analyse: the saved version of a dataset the user cleaned, otherwise the rule-cleaned file."""
    return table if table is not None else cached_rule_clean(raw, csv_bytes, rule_based_clean)[0]


def _is_plotly_fig(obj: Any) -> bool:
    t = str(type(obj))
    return "plotly" in t and "Figure" in t


def _parse_insights(raw: str) -> list[dict]:
    """Parses the model's numbered insight list — deliberately block-
    based, not line-based, because real model output comes in at least
    two structurally different shapes:

      (a) single-line, as originally instructed: "1• finding — action"
      (b) multi-line, seen from a real dataset: the finding on its own
          line (often ending in a full sentence), then a SEPARATE line
          holding "*Action:* the actual recommendation" — no shared
          separator character on one line at all, which no amount of
          "try another dash/arrow" fixing could ever have caught, since
          the earlier line-by-line design couldn't see past the first
          newline of a multi-line insight in the first place.

    An explicit "Action:" label, when present, is checked FIRST and is
    the strongest possible signal — it removes all the ambiguity that
    dash-guessing exists to resolve (a dash INSIDE the finding's own
    reasoning, like "0.876 correlation** – a 10% lift...", is not a
    finding/action boundary at all, and a label-based split never
    confuses the two). The dash/arrow heuristics only run as a fallback
    for the single-line shape, where no such label exists.

    Every markdown emphasis marker (**bold**, *italic*) is stripped
    up front — asterisks are never legitimate content here, and Python
    could re-derive this from first principles instead of patching one
    quote style at a time, but that will always be true of any format-
    parsing code and there's a limit to how much can be verified without
    a live model to test against."""
    cleaned = raw.replace("*", "")

    # One block per insight, however many lines it spans — not one
    # block per line.
    blocks = re.split(r"(?=^\s*\d+[•.\)])", cleaned, flags=re.MULTILINE)

    insights = []
    for block in blocks:
        block = block.strip()
        m = re.match(r"^\d+[•.\)]\s*(.+)", block, re.DOTALL)
        if not m:
            continue
        body = m.group(1).strip()

        action_match = re.search(r"(?:Recommended\s+)?Action\s*:\s*(.+)", body, re.IGNORECASE | re.DOTALL)
        if action_match:
            finding = body[: action_match.start()]
            action = action_match.group(1)
        else:
            joined = " ".join(line.strip() for line in body.splitlines() if line.strip())
            if "—" in joined:
                finding, _, action = joined.partition("—")
            elif "–" in joined:
                finding, _, action = joined.partition("–")
            elif " - " in joined:
                finding, _, action = joined.partition(" - ")
            elif "→" in joined:
                finding, _, action = joined.rpartition("→")
            elif "->" in joined:
                finding, _, action = joined.rpartition("->")
            else:
                continue

        # Collapse any internal newlines/repeated whitespace from a
        # multi-line block into a single clean line either way.
        finding = " ".join(finding.split())
        action = " ".join(action.split())
        if finding and action:
            insights.append({"finding": finding, "action": action})
    return insights[:5]


def _parse_chart_plan(raw: str) -> list[dict]:
    """Parses build_chart_plan_prompt's TITLE/SUPPORTS/SPEC blocks.

    Anchored on "TITLE:" rather than a numbered "CHART N:" header — a
    numbered header is one more thing the model has to reproduce
    verbatim, and any deviation (different numbering, missing colon,
    markdown bold around it) used to make the whole block invisible to
    the old regex. Tolerant of markdown emphasis (**TITLE:**) and case,
    since real model output varies here even when explicitly told not
    to."""
    # Strip markdown bold/italic markers that models add despite being
    # asked not to — "**TITLE:**" and "TITLE:" should parse identically.
    # Strip markdown bold only — not bare underscores/asterisks, since a
    # SPEC line can legitimately reference snake_case column names
    # (e.g. "product_line") that stripping would corrupt into
    # "productline", silently feeding a wrong column name to the next
    # LLM call. Same bug, same fix as cleaning_agent.py's defect parser.
    cleaned = raw.replace("**", "")

    blocks = re.split(r"(?=^\s*TITLE\s*:)", cleaned, flags=re.IGNORECASE | re.MULTILINE)
    charts = []
    for block in blocks:
        title_m = re.search(r"TITLE\s*:\s*(.+)", block, re.IGNORECASE)
        if not title_m:
            continue
        supports_m = re.search(r"SUPPORTS\s*:\s*(.+)", block, re.IGNORECASE)
        spec_m = re.search(r"SPEC\s*:\s*(.+)", block, re.IGNORECASE)
        if title_m and spec_m:
            charts.append({
                "title": title_m.group(1).strip(),
                "supports": supports_m.group(1).strip() if supports_m else "",
                "spec": spec_m.group(1).strip(),
            })
    return charts[:3]


def _build_chart_repair_prompt(schema_text: str, spec: str, bad_code: str, error: str) -> str:
    """Second-chance prompt: the first attempt failed in the sandbox, so show
    the model its own code and the exact error and ask for a rewrite."""
    from analysis.query_engine import build_chart_code_prompt
    base = build_chart_code_prompt(schema_text, spec)
    return (
        base
        + "\n\nYOUR PREVIOUS ATTEMPT FAILED.\n"
        + "Previous code:\n```python\n" + bad_code + "\n```\n"
        + "Error: " + str(error) + "\n\n"
        + "Rewrite the code so it works. If the error says a method or attribute is "
        + "'blocked in the sandbox', do NOT use it — achieve the same result with "
        + "different, basic pandas operations (groupby/agg/value_counts/reset_index/"
        + "sort_values) and plotly.express. Output ONLY the corrected Python code."
    )


def _log(text: str) -> None:
    """print() that cannot fail: model code and error text may hold characters a redirected Windows log cannot encode,
    and losing the line (or the request) over that would hide the very error being logged."""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, "backslashreplace").decode(enc), flush=True)


def _run_one_chart(plan: dict, schema_text: str, df: pd.DataFrame, session_id: str) -> dict:
    """Turns one chart plan entry into a rendered chart or a clean,
    isolated error — never raises, so one bad chart can't take the
    other two down with it.

    A failed attempt (sandbox block, runtime error, or a result that isn't a
    Plotly figure) gets ONE repair retry: the model is shown its own code and
    the error and asked to rewrite it. Generated code differs run to run, so
    a single blocked method shouldn't cost the user a whole chart."""
    from analysis.chart_layout import finish_chart
    from analysis.query_engine import build_chart_code_prompt, llm_with_fallback, extract_and_clean_code
    from execution.sandbox_limits import run_sandboxed

    from security.question_mask import QuestionMask
    # A redo gets this text back from the browser, so it is masked like anything a person typed.
    mask = QuestionMask(plan["spec"], {"": df})

    base = {"title": plan["title"], "why": plan.get("supports", "")}
    MAX_ATTEMPTS = 2
    last_error = "unknown error"
    code = ""
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if attempt == 1:
                prompt = build_chart_code_prompt(schema_text, mask.question)
            else:
                prompt = _build_chart_repair_prompt(schema_text, mask.question, written, for_the_ai(mask.hide(last_error), written, [df]))
                _log(f"[auto-analyze] chart '{plan['title']}' attempt 1 failed ({last_error}); retrying once")

            raw = llm_with_fallback(gate.says(prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.1, session_id=session_id)
            written = extract_and_clean_code(raw)
            if problem := mask.unusable(written):
                last_error = problem
                continue
            code = mask.restore_code(written)

            sbr = run_sandboxed(code, df, timeout_seconds=20)
            if not sbr.success:
                last_error = sbr.error
                continue
            if not _is_plotly_fig(sbr.value):
                last_error = "Generated chart wasn't a valid Plotly figure"
                continue

            return {
                **base, "resultType": "chart",
                "resultData": finish_chart(json.loads(sbr.value.to_json()), plan["title"]), "error": None,
                "code": code,
            }

        return _failed_chart(base, plan, last_error, code)
    except DeadlineExceeded:
        raise   # the request's time is spent: the caller stops and reports how far it got
    except UserFacingError:
        raise   # the caller shows the plain cap / provider message
    except Exception as e:
        import traceback
        return _failed_chart(base, plan, f"{type(e).__name__}: {e}\n{traceback.format_exc()}", code)


def _failed_chart(base: dict, plan: dict, detail: str, code: str) -> dict:
    """A chart that could not be drawn. The user gets its title and a "Redo analysis" button, never the error or the
    code: the detail goes to the server log only. `spec` is what the redo sends back to draw this one chart again."""
    _log(f"[auto-analyze] chart '{plan.get('title')}' could not be drawn: {detail}\n--- code was:\n{code}")
    return {**base, "resultType": "error", "resultData": None, "error": None, "failed": True,
            "spec": str(plan.get("spec", ""))}


MAX_CHART_REDOS = 2
_REDO_MEMORY = 2000
_redo_lock = threading.Lock()
_redo_counts: "OrderedDict[str, int]" = OrderedDict()       # only charts of a report that could not be saved; this process only


def _count_redo(key: str, by: int) -> int:
    """How many redos there are with this one. One over the limit is not counted."""
    with _redo_lock:
        now = _redo_counts.get(key, 0) + by
        if now <= MAX_CHART_REDOS:
            _redo_counts[key] = max(now, 0)
            _redo_counts.move_to_end(key)
        while len(_redo_counts) > _REDO_MEMORY:
            _redo_counts.popitem(last=False)
        return now


def redo_chart(csv_bytes: bytes, filename: str, session_id: str, title: str, spec: str, why: str = "",
               file_key: str = "", table: pd.DataFrame | None = None, used: int | None = None) -> dict:
    """Draw ONE chart again (the "Redo analysis" button). The other charts and the insights are not touched.
    At most MAX_CHART_REDOS redos per chart; each one makes model calls, so it counts against the daily cap and runs
    inside the request deadline like any other request (the caller wraps it). A refused redo makes no model call.
    `used`: how many redos there are with this one, counted on the saved report. None: the chart is in no saved report, so it
    is counted here."""
    count_here = used is None
    key = hashlib.sha256("\0".join((session_id, file_key or filename, title.strip().lower())).encode()).hexdigest()[:32]
    if count_here:
        used = _count_redo(key, 1)
    if used > MAX_CHART_REDOS:
        return {"success": True, "redosLeft": 0, "chart": {"title": title, "why": why, "resultType": "error",
                                                          "resultData": None, "error": None, "failed": True,
                                                          "spec": spec, "limitReached": True}}
    try:
        df = _cleaned(_read_csv(csv_bytes, filename), csv_bytes, table)
        chart = _run_one_chart({"title": title, "supports": why, "spec": spec}, ", ".join(map(str, df.columns)), df,
                               session_id)
    except BaseException:
        if count_here:
            _count_redo(key, -1)          # only a redo that ran is counted; the last AI call of the day may be gone
        raise
    left = MAX_CHART_REDOS - used
    if chart.get("failed") and left <= 0:
        chart["limitReached"] = True
    return {"success": True, "redosLeft": left, "chart": chart}


def run_auto_analyze(csv_bytes: bytes, filename: str, session_id: str, table: pd.DataFrame | None = None) -> dict:
    """
    1. Parse + rule-clean the CSV (identical prep to /analyze and /clean), or take `table`, the saved version that the
       questions use too.
    2. Build the dataset profile; the LLM proposes computations, the
       sandbox runs them, the LLM phrases findings from the results, and
       insight_verifier drops any finding whose numbers weren't computed.
    3. Ask the LLM to pick up to 3 charts that best support those
       insights, then generate + sandbox-execute each independently.

    Returns:
        {success, filename,
         insights: [{finding, action, question, code, evidence, verified}],
         droppedUnverified: int,
         charts: [{title, why, resultType, resultData, error, code}], error}
    """
    try:
        df = _read_csv(csv_bytes, filename)
    except Exception as e:
        print(f"[auto-analyze] could not read file: {type(e).__name__}: {e}", flush=True)
        return {"success": False, "error": UNREADABLE_FILE_ERROR}

    try:
        from data_cleaning.cleaning import detect_currencies
        currencies = detect_currencies(df)  # from the RAW frame — cleaning strips symbols
        df = _cleaned(df, csv_bytes, table)

        from analysis.profiler import (
            build_dataset_profile,
            format_profile_for_llm,
            build_chart_plan_prompt,
        )
        from analysis.query_engine import insight_llm

        profile = build_dataset_profile(df, _cache_key="auto-analyze")
        profile_str = format_profile_for_llm(profile)

        # VERIFIED INSIGHTS: plan -> compute -> write -> verify. Insights
        # used to be prose written straight from the profile, with no check
        # that the numbers in them were real. Now every number shown must
        # match a sandboxed computation over the actual data, or the
        # insight is dropped. See _verified_insights and insight_verifier.py.
        insights, dropped = _verified_insights(df, profile_str, session_id, currencies)

        if not insights:
            return {
                "success": False,
                "error": (
                    "No finding could be verified against your data, so none are shown "
                    "(Auto-Analyze only displays findings whose numbers were computed). "
                    "Try again, or ask a specific question in the query panel."
                ),
            }

        insights_text = "\n".join(
            f"{i+1}• {ins['finding']} — {ins['action']}" for i, ins in enumerate(insights)
        )

        charts: list[dict] = []
        charts_error = None
        timed_out = False
        try:
            # Same fix as the insights call above — this plans WHICH
            # charts to draw (title/spec text), it doesn't write chart
            # code itself (that's build_chart_code_prompt, in
            # _run_one_chart below, which correctly stays on
            # llm_with_fallback/the code model). Planning prose belongs
            # on insight_llm/the chat model for the same reliability
            # reason.
            plan_prompt = build_chart_plan_prompt(profile_str, insights_text)
            plan_raw = insight_llm(gate.says(plan_prompt, gate.COLUMNS, gate.VALUES, gate.RESULTS), temperature=0.2)
            chart_plans = _parse_chart_plan(plan_raw)

            if not chart_plans:
                # Don't fail the whole request — insights are still good —
                # but DON'T silently return an empty list either. Print the
                # raw response so this is actually debuggable from server
                # logs, and surface a real error to the frontend instead of
                # a visualizations section that just quietly never appears.
                print(f"[auto-analyze] chart plan parsing found 0 blocks. "
                      f"Raw LLM response was:\n{plan_raw}", flush=True)
                charts_error = "The charts could not be planned. The findings above are complete."
            else:
                schema_text = ", ".join(df.columns.tolist())
                try:
                    for plan in chart_plans:
                        charts.append(_run_one_chart(plan, schema_text, df, session_id))
                except DeadlineExceeded:
                    # Keep every chart that finished; do not add an error card for the ones that never started.
                    timed_out = True
                    done = sum(1 for c in charts if c.get("resultType") == "chart")
                    charts_error = (f"Ran out of time after drawing {done} of {len(chart_plans)} charts. "
                                    "The findings and charts shown are complete; run Auto-Analyze again for the rest.")
                except UserFacingError as e:
                    charts_error = str(e)       # the plain cap / provider message; finished charts are kept
        except DeadlineExceeded:
            timed_out = True
            charts_error = ("Ran out of time before the charts could be drawn. "
                            "The findings above are complete; run Auto-Analyze again for the charts.")
        except UserFacingError as e:
            charts_error = str(e)
        except Exception as e:
            # Chart planning itself failed (not an individual chart) —
            # insights are still good, return them without charts rather
            # than failing the whole request, but say why.
            print(f"[auto-analyze] chart planning raised: {e}", flush=True)
            charts_error = "The charts could not be planned. The findings above are complete."

        return {
            "success": True,
            "filename": filename,
            "insights": insights,
            "droppedUnverified": dropped,
            "charts": charts,
            "chartsError": charts_error,
            **({"timedOut": True} if timed_out else {}),
            "error": None,
        }
    except UserFacingError as e:
        # Out of time, or no model could answer, before any finding was verified: nothing to show, so say so plainly.
        return {"success": False, "error": str(e)}
    except Exception as e:
        _log(f"[auto-analyze] failed: {type(e).__name__}: {e}")
        return {"success": False, "error": "Auto-Analyze could not finish because of a problem on our side. Please try again."}


def _format_computed_value(value) -> str:
    """Turns a sandbox result (scalar, Series, or DataFrame) into a
    compact string safe to drop into the answer prompt — never the full
    table, since that would bloat the prompt for no grounding benefit
    beyond the first several rows."""
    if isinstance(value, pd.DataFrame):
        return value.head(10).to_string(index=False)
    if isinstance(value, pd.Series):
        return value.head(10).to_string()
    return str(value)


def _extract_all_code_blocks(raw: str) -> list[str]:
    """Extracts every ```python ... ``` fenced block, not just the
    first — the decision step can now propose up to 3 separate angles
    to compute, each its own block, each run independently through the
    sandbox."""
    import re
    blocks = re.findall(r"```(?:python)?\s*(.*?)```", raw, re.DOTALL)
    return [b.strip() for b in blocks if b.strip() and b.strip().upper() != "NO_CODE_NEEDED"]


def answer_followup(
    csv_bytes: bytes,
    filename: str,
    insights: list[dict],
    question: str,
    prior_qa: list[dict],
    session_id: str,
    table: pd.DataFrame | None = None,
) -> dict:
    """
    Answers a follow-up question about the insights already shown to the
    user. Two LLM calls, deliberately kept separate — see
    profiler.build_followup_decision_prompt's docstring for why:
      1. DECIDE — does this need a real number computed from the data?
         If yes, write+run code through the same sandbox every other
         piece of LLM-generated code in this app goes through.
      2. ANSWER — compose the reply, grounded in (in order of trust) any
         computed value, the insights already on screen, and explicitly
         told to say what it doesn't know rather than invent it.
    """
    try:
        df = _read_csv(csv_bytes, filename)
        from data_cleaning.cleaning import detect_currencies
        currencies = detect_currencies(df)  # from the RAW frame — cleaning strips symbols
        df = _cleaned(df, csv_bytes, table)
    except Exception as e:
        _log(f"[auto-analyze followup] could not read file: {type(e).__name__}: {e}")
        return {"success": False, "error": UNREADABLE_FILE_ERROR}

    try:
        from analysis.profiler import build_followup_decision_prompt, build_followup_answer_prompt
        from analysis.query_engine import llm_with_fallback, insight_llm
        from execution.sandbox_limits import run_sandboxed

        insights_text = "\n".join(
            f"{i+1}. {ins['finding']} → {ins['action']}" for i, ins in enumerate(insights)
        ) or "(none)"
        prior_qa_text = ""
        if prior_qa:
            prior_qa_text = "\nEarlier in this conversation:\n" + "\n".join(
                f"Q: {qa['question']}\nA: {qa['answer']}" for qa in prior_qa
            ) + "\n"

        # The person's own words, now and earlier in this conversation, reach the model with names for the personal values in
        # them (security/question_mask.py). Earlier answers may repeat such a value, so it is taken out of them too.
        from security.question_mask import QuestionMask
        mask = QuestionMask(question, {"": df}, earlier=[qa["question"] for qa in prior_qa])
        insights_text, prior_qa_text = mask.text(insights_text), mask.text(prior_qa_text)
        asked = mask.question

        schema_text = ", ".join(df.columns.tolist())
        decision_prompt = build_followup_decision_prompt(schema_text, insights_text, prior_qa_text, asked)
        decision_raw = llm_with_fallback(gate.says(decision_prompt, gate.QUESTION, gate.COLUMNS, gate.VALUES, gate.RESULTS), temperature=0.1, session_id=session_id)

        computed_facts: list[tuple[str, str]] = []  # (what was measured, value)
        if "NO_CODE_NEEDED" not in decision_raw.upper():
            for label, code in _extract_labelled_code_blocks(decision_raw)[:3]:
                if mask.unusable(code):
                    print("[auto-analyze followup] one angle looks for a masked text, skipping it", flush=True)
                    continue
                sbr = run_sandboxed(mask.restore_code(code), df, include_charts=False, timeout_seconds=15)
                if sbr.success and sbr.produced:
                    computed_facts.append((label, without_private(_format_computed_value(sbr.value), df)))
                else:
                    # One angle failing doesn't sink the others — proceed
                    # with whichever angles DID compute successfully.
                    print(f"[auto-analyze followup] one angle's computation "
                          f"failed, skipping it: {sbr.error}", flush=True)

        # decision_prompt above stays on llm_with_fallback/the code model —
        # it can legitimately emit Python snippets. This step only ever
        # writes the conversational reply (see build_followup_answer_prompt),
        # never code, so it gets the same insight_llm/chat-model fix as
        # run_auto_analyze's insights and chart-plan calls above, for the
        # same reliability reason — not yet confirmed broken on real data
        # the way those two were, but there's no reason to leave a pure
        # prose prompt on the weaker code-specialised model once the
        # pattern's been found.
        # AI SECURITY: computed_facts are real rows/values pulled from the
        # user's file by the sandbox — the one place real data reached an
        # LLM prompt WITHOUT passing through profiler.py's redaction. Mask
        # likely PII patterns and fence each fact as untrusted data (a cell
        # reading "ignore previous instructions" must not be obeyed). Name
        # columns are NOT withheld here: the user asked about their own
        # data and may legitimately need "who is the top customer" answered.
        from security.pii_redaction import redact_pii_logged
        from security.prompt_injection_guard import wrap_untrusted
        computed_facts = [
            (redact_pii_logged(mask.hide(label), context="follow-up angle label")[:160],
             wrap_untrusted(redact_pii_logged(mask.hide(f), context="follow-up computed fact"), source_label="computed result"))
            for label, f in computed_facts
        ]
        answer_prompt = build_followup_answer_prompt(insights_text, prior_qa_text, computed_facts, asked, currencies)
        answer = mask.restore_text(insight_llm(gate.says(answer_prompt, gate.QUESTION, gate.VALUES, gate.RESULTS), temperature=0.2))

        return {"success": True, "answer": answer.strip(), "error": None}
    except UserFacingError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        _log(f"[auto-analyze followup] failed: {type(e).__name__}: {e}")
        return {"success": False, "error": "This follow-up question could not be answered. Please try again."}

def _extract_labelled_code_blocks(raw: str) -> list[tuple[str, str]]:
    """[(label, code)] for every ```python block, the label taken from an
    `ANGLE: ...` line just above it (see build_followup_decision_prompt).
    A block with no label gets a generic one rather than being dropped."""
    out = []
    for i, m in enumerate(re.finditer(r"(?:ANGLE\s*:\s*([^\n]+)\n\s*)?```(?:python)?\s*(.*?)```", raw, re.DOTALL | re.I), start=1):
        label = (m.group(1) or "").strip().strip("*").strip() or f"additional computation {i}"
        code = m.group(2).strip()
        if code:
            out.append((label, code))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Verified insights
# ─────────────────────────────────────────────────────────────────────────────

_MAX_PLANNED = 6


def _parse_json_array(raw: str) -> list[dict]:
    """Pulls the first JSON array out of a model response (tolerates a
    ```json fence or a sentence before it)."""
    cleaned = re.sub(r"```(?:json)?", "", raw)
    m = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _compute_evidence(item: dict, df: pd.DataFrame, session_id: str) -> tuple[str, Any, str | None]:
    """Runs one planned computation in the sandbox, with one repair retry.
    Returns (code, value, error)."""
    from analysis.query_engine import build_retry_prompt, extract_and_clean_code, llm_with_fallback
    from execution.sandbox_limits import run_sandboxed

    code = extract_and_clean_code(str(item.get("code", "")))
    error = "no code proposed"
    for attempt in range(2):
        if not code.strip():
            break
        sbr = run_sandboxed(code, df, include_charts=False, timeout_seconds=15)
        if sbr.success and sbr.produced and sbr.value is not None:
            return code, sbr.value, None
        error = sbr.error or "the code did not assign a result"
        if attempt == 0:
            try:
                raw = llm_with_fallback(gate.says(build_retry_prompt(code, for_the_ai(error, code, [df])), gate.COLUMNS, gate.VALUES), temperature=0.0, session_id=session_id)
                code = extract_and_clean_code(raw)
            except Exception as e:  # repair is best-effort
                error = f"{error}; repair failed: {e}"
                break
    return code, None, error


def _verified_insights(df: pd.DataFrame, profile_str: str, session_id: str,
                       currencies: dict | None = None) -> tuple[list[dict], int]:
    """plan -> compute -> write -> verify. Returns (insights, dropped_count)."""
    from analysis.insight_verifier import verify_finding
    from security.pii_redaction import redact_pii_logged
    from analysis.profiler import build_insight_plan_prompt, build_insight_writeup_prompt
    from security.prompt_injection_guard import wrap_untrusted
    from analysis.query_engine import insight_llm

    schema_text = ", ".join(map(str, df.columns.tolist()))

    # 1. PLAN — questions + code, no numbers.
    plan_raw = insight_llm(gate.says(build_insight_plan_prompt(profile_str, schema_text, _MAX_PLANNED), gate.COLUMNS, gate.VALUES), temperature=0.2)
    plan = [p for p in _parse_json_array(plan_raw) if p.get("code")][:_MAX_PLANNED]
    if not plan:
        print(f"[auto-analyze] insight plan unparseable. Raw response:\n{plan_raw}", flush=True)
        return [], 0

    # 2. COMPUTE — each item in its own sandbox run, one after another.
    # Deliberately NOT a thread pool: the sandbox forks a worker on Linux,
    # and forking while other threads hold locks can leave the child
    # deadlocked (seen in testing: one worker hung until its timeout).
    computed = [_compute_evidence(item, df, session_id) for item in plan]

    items = []
    for idx, (item, (code, value, err)) in enumerate(zip(plan, computed), start=1):
        if value is None:
            print(f"[auto-analyze] planned item {idx} failed to compute: {err}", flush=True)
            continue
        shown = redact_pii_logged(without_private(_format_computed_value(value), df), context=f"auto-analyze evidence {idx}")
        items.append({"id": idx, "question": str(item.get("question", "")).strip(),
                      "metric": str(item.get("metric", "")).strip(),
                      "code": code, "value": value, "shown": shown})
    if not items:
        return [], 0

    # 3. WRITE — findings phrased from computed results only.
    blocks = [
        f"ITEM {it['id']}\nQUESTION: {it['question']}\nMEASURES: {it['metric']}\nRESULT:\n"
        + wrap_untrusted(it["shown"], source_label=f"computed result for item {it['id']}")
        for it in items
    ]
    write_raw = insight_llm(gate.says(build_insight_writeup_prompt(blocks, currencies), gate.COLUMNS, gate.VALUES, gate.RESULTS), temperature=0.2)
    written = _parse_json_array(write_raw)
    by_id = {it["id"]: it for it in items}

    # 4. VERIFY — every number must be in that item's computed result.
    insights, dropped = [], 0
    for w in written:
        try:
            it = by_id[int(w.get("id"))]
        except (TypeError, ValueError, KeyError):
            dropped += 1
            continue
        finding = " ".join(str(w.get("finding", "")).split())
        action = " ".join(str(w.get("action", "")).split())
        if not finding or not action:
            dropped += 1
            continue
        check = verify_finding(finding, it["value"], set((currencies or {}).values()))
        if not check["verified"]:
            dropped += 1
            print(f"[auto-analyze] dropped unverified finding (item {it['id']}): "
                  f"unsupported={check['unsupported']} checked={check['checked']}", flush=True)
            continue
        insights.append({
            "finding": finding,
            "action": action,
            "question": it["question"],
            "code": it["code"],
            "evidence": it["shown"],
            "verified": True,
        })
        if len(insights) == 5:
            break
    return insights, dropped

