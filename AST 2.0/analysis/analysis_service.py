"""
analysis_service.py — the actual analysis pipeline, with no HTTP/FastAPI
dependency at all.

WHY SPLIT FROM api.py
    Keeping this logic free of FastAPI/pydantic means it can be unit
    tested directly (see test_analysis_service.py) without needing a
    running server or any HTTP mocking — you feed it CSV bytes and a
    query, and get back the same dict api.py would return as JSON.
    api.py's job is reduced to: check the secret header, fetch the file
    bytes from the Blob URL, call run_analysis(), return the result.

WHAT THIS DOES NOT DO (yet)
    - No LLM-based secondary cleaning pass — only the deterministic
      rule_based_clean() runs automatically. The original Streamlit app's
      optional LLM cleaning refinement isn't wired in here yet; worth
      adding once the basic contract is confirmed working end-to-end.
    - matplotlib figures aren't converted to something the frontend can
      render — only Plotly figures are, since Next.js's ResultDisplay.tsx
      only speaks Plotly JSON right now. A matplotlib result comes back
      as a clear, explicit error rather than something broken silently.
"""

from __future__ import annotations

import dataclasses
import math
import io
import json
import os
import tempfile
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from data_cleaning.cleaning import rule_based_clean
from ingestion import workbook
from ingestion.file_reader import read_tabular_file, should_use_large_csv_path, MAX_RESULT_ROWS
from ingestion import file_reader as _file_reader
from ingestion.date_display import plain_date, show_plain_dates
from execution.sandbox_limits import SandboxResult, run_sandboxed
from llm import gate
from llm.resilience import UserFacingError
from security import sending
from security.error_scrub import plain_run_error
from security.error_values import for_the_ai

UNREADABLE_FILE_ERROR = "This file could not be read as a table. Check that it is a valid CSV or Excel file."
PIPELINE_ERROR = "This question could not be answered because of a problem on our side. Please try again."


def _failed(exc: BaseException, where: str, **extra) -> dict:
    """The response for an unexpected failure: the detail goes to the server log, a plain sentence to the user.
    An error already written for the user (a busy model, a spent daily limit) is passed on as it is."""
    print(f"[analysis] {where}: {type(exc).__name__}: {exc}", flush=True)
    return {"success": False, "resultType": "error", "resultData": None,
            "error": str(exc) if isinstance(exc, UserFacingError) else PIPELINE_ERROR, **extra}


NO_RESULT = "the code ended without putting anything into `result`"


def _run_failed(detail: str, **extra) -> dict:
    """The response when the generated code or SQL failed. errorDetail is shown only next to that code."""
    print(f"[analysis] calculation failed: {detail}", flush=True)
    return {"success": False, "resultType": "error", "resultData": None,
            "error": plain_run_error(detail), "errorDetail": detail, **extra}


def _is_plotly_fig(obj: Any) -> bool:
    t = str(type(obj))
    return "plotly" in t and "Figure" in t


def _is_matplotlib_fig(obj: Any) -> bool:
    return hasattr(obj, "savefig") and hasattr(obj, "gca")


def _json_safe_scalar(value: Any) -> Any:
    """Convert numpy/pandas scalar types to plain Python so json.dumps
    (or FastAPI's default JSON encoder) doesn't choke on them."""
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return _tidy_float(float(value))
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, float) and np.isnan(value):
        return None
    if isinstance(value, float):
        return _tidy_float(value)
    return value


SUM_NOISE = 5e-14       # of the number itself. 330,000 amounts were off by 5e-15


def _tidy_float(x: float) -> float:
    """Take float noise (4853917.909999996 for 4853917.91) off a number before
    the user sees it; verification compares the unrounded values before this
    runs. A sum of some hundred amounts is wrong in its 15th digit already
    (49150.6499999999): a number that is as near to one of 12 digits as such a
    sum can be off is that number. Any other keeps the 15 digits that a
    double can hold."""
    if math.isnan(x) or math.isinf(x):
        return x
    short = float(f"{x:.12g}")
    return short if abs(short - x) <= SUM_NOISE * abs(x) else float(f"{x:.15g}")


def _dataframe_to_records(df: pd.DataFrame, max_rows: int = MAX_RESULT_ROWS) -> tuple[list[dict], int, bool]:
    """Returns (records, total_row_count, truncated). Caps serialization
    at max_rows — see file_reader.MAX_RESULT_ROWS for why this exists:
    the sandbox already returned a real, correctly-computed DataFrame by
    the time this runs, so capping here only affects how much of an
    already-correct answer gets shipped over the wire, never the
    correctness of the computation itself."""
    total = len(df)
    df = show_plain_dates(df)          # decided on the whole column, before the cut below
    truncated = total > max_rows
    if truncated:
        df = df.head(max_rows)
    df = df.where(pd.notnull(df), None)
    records = df.to_dict(orient="records")
    return [{k: _json_safe_scalar(v) for k, v in row.items()} for row in records], total, truncated


def _shape_result(value: Any) -> dict:
    """Turn whatever SandboxResult.value is into the resultType/resultData
    shape the Next.js frontend expects (see the API contract in the
    Next.js repo's README). For a table result, also returns rowCount
    (rows actually returned) and totalRowCount/truncated so the frontend
    can show "showing 5,000 of 214,003 rows" instead of silently handing
    back a partial table with no indication anything was cut."""
    if isinstance(value, pd.DataFrame):
        records, total, truncated = _dataframe_to_records(value)
        return {
            "resultType": "table", "resultData": records,
            "rowCount": len(records), "totalRowCount": total, "truncated": truncated,
        }

    if isinstance(value, pd.Series):
        records, total, truncated = _dataframe_to_records(value.reset_index())
        return {
            "resultType": "table", "resultData": records,
            "rowCount": len(records), "totalRowCount": total, "truncated": truncated,
        }

    if _is_plotly_fig(value):
        from analysis.chart_layout import finish_chart
        return {"resultType": "chart", "resultData": finish_chart(json.loads(value.to_json()))}

    if _is_matplotlib_fig(value):
        return {
            "resultType": "error",
            "resultData": None,
            "error": (
                "This chart came out in a format that can't be shown here. Try "
                "rephrasing the question, or ask for a table instead."
            ),
        }

    # scalar (int, float, str, bool, numpy scalar, None)
    return {"resultType": "scalar", "resultData": _json_safe_scalar(plain_date(value))}


def _remarks(shaped: dict, res, df: pd.DataFrame, shown: pd.DataFrame, question: str, of_a_ratio: int | None) -> list:
    """What stands beside the answer (analysis/plan_fit.py). `shaped` gets the true number of rows when only the first are in it."""
    from analysis import plan_fit
    try:
        said, total, is_cut = plan_fit.remarks(res.plan, df, res.frame, question)
    except Exception as e:  # noqa: BLE001 - the answer is right without them, but nobody may think that they were looked for
        print(f"[verify] the remarks could not be made: {type(e).__name__}: {e}", flush=True)
        return ["Whether more rows belong to this answer could not be checked."] if len(res.frame) >= res.plan.limit > 1 else []
    if of_a_ratio is not None:                      # its own limit, set after the division
        is_cut, total = len(shown) > 1 and of_a_ratio > len(shown), of_a_ratio
    if shaped.get("resultType") == "table" and (is_cut or shaped["truncated"]):
        whole = total if is_cut else shaped["totalRowCount"]
        shaped["truncated"] = True
        shaped["totalRowCount"] = whole if whole is not None else shaped["totalRowCount"]
        said = [plan_fit.first_of(shaped["rowCount"], whole), *said]
    return said


def _describe_basis(value: Any, method: str, rows_analyzed: int | None) -> dict:
    """What the answer rests on — replaces the old HIGH/MEDIUM/LOW
    "confidence", which only measured whether code ran and returned
    something (a wrong groupby that returned rows scored HIGH). This
    describes the computation instead, so the UI can say exactly how the
    answer was produced and the user can inspect the code itself."""
    labels = {
        "shortcut": "Computed by a rule-based shortcut (no LLM involved)",
        "generated_python": "Computed by AI-written pandas code, run in the sandbox",
        "query_plan": "Computed from a validated query plan (data, not code), run as parameterised SQL",
        "generated_sql": "Computed by AI-written SQL, run in the sandbox",
    }
    result_rows = len(value) if isinstance(value, (pd.DataFrame, pd.Series)) else None
    return {
        "method": method,
        "basis": labels.get(method, method),
        "rowsAnalyzed": rows_analyzed,
        "resultRows": result_rows,
    }


def _run_large_csv_analysis(csv_bytes: bytes, filename: str, query: str, session_id: str) -> dict:
    """Large-CSV counterpart to the pandas path below run_analysis().
    Never runs pd.read_csv() on the full file — a small sample (nrows)
    is read just to build the schema/sample text for the prompt, which
    is negligible regardless of the file's real size. The actual query
    runs against the whole file through sandbox_limits.
    run_large_csv_sql_sandboxed(), which uses DuckDB's own CSV engine
    inside the worker subprocess — see that function's docstring for
    why this is the real fix, not just a bigger memory cap."""
    from execution.sandbox_limits import run_large_csv_sql_sandboxed
    from analysis.multi_table_service import _parse_sql_response  # same REASONING + ```python parser, no need to duplicate it
    from analysis.query_engine import build_large_csv_sql_prompt, llm_with_fallback

    from analysis import dataset_profile
    if dataset_profile.is_describe_question(query):
        try:
            return dataset_profile.profile_large_csv(csv_bytes, _file_reader.detect_delimiter(csv_bytes))
        except Exception as e:
            print(f"[analysis] large-file profile failed: {type(e).__name__}", flush=True)
            return {"success": False, "resultType": "error", "resultData": None,
                    "error": "This file could not be read as a table. Check that it is a valid CSV file."}

    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else "csv"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
            tmp.write(csv_bytes)
            tmp_path = tmp.name

        sample_df, schema_text, _ = _large_file_schema(csv_bytes)

        alias = "data"
        from analysis.masked_question import large_file_values
        from security.question_mask import QuestionMask
        mask = QuestionMask(query, {"": large_file_values(csv_bytes, sample_df, query)})
        prompt = build_large_csv_sql_prompt(schema_text, mask.question, alias=alias)
        raw = llm_with_fallback(gate.says(prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.1, session_id=session_id)
        _reasoning, code = _parse_sql_response(raw)

        if not code or mask.unusable(code):
            return {
                "success": False, "resultType": "error", "resultData": None,
                "error": "This question could not be turned into a query. Try rephrasing it.",
            }

        code = mask.restore_code(code, sql=True)
        sbr = run_large_csv_sql_sandboxed(code, tmp_path, alias=alias, timeout_seconds=60)
    except Exception as e:
        return _failed(e, "large-file analysis failed")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

    if not sbr.success:
        return _run_failed(sbr.error, code=code, method="generated_sql")

    try:
        shaped = _shape_result(sbr.value)
        basis = _describe_basis(sbr.value, "generated_sql", None)
    except Exception as e:
        return _failed(e, f"could not shape a {type(sbr.value).__name__} result", code=code)

    return {
        "success": shaped["resultType"] != "error",
        "error": shaped.get("error"),
        "code": code,
        **basis,
        **{k: v for k, v in shaped.items() if k != "error"},
    }


def _large_file_schema(csv_bytes: bytes) -> tuple[pd.DataFrame, str, int]:
    """(the first rows, what the AI is told about the file, how many sample rows are in that). The one place where this path uses
    pandas, and it is bounded (nrows) whatever the size of the file."""
    from security.pii_redaction import mask_personal_columns, redact_pii_logged
    from security.prompt_injection_guard import wrap_untrusted
    read = lambda **more: pd.read_csv(io.BytesIO(csv_bytes), nrows=20, sep=_file_reader.detect_delimiter(csv_bytes), **more)
    try:
        sample_df = read()
    except UnicodeDecodeError:
        sample_df = read(encoding="latin1")
    text = "  columns: " + ", ".join(f"{c} ({sample_df[c].dtype})" for c in sample_df.columns)
    # AI SECURITY: these sample rows are REAL values from the user's file. Columns with personal data are withheld, patterns in the rest
    # are redacted, and the block is fenced as untrusted data. At the level Strict there are no sample rows.
    rows = mask_personal_columns(sample_df.head(3)).to_dict(orient="records") if sending.values_allowed() else []
    if rows:
        text += f"\n  sample rows: {rows}"
    return sample_df, wrap_untrusted(redact_pii_logged(text, context="large CSV sample rows"), source_label="large CSV schema and sample rows"), len(rows)


@dataclass(frozen=True)
class Sent:
    """What the AI is told about a table with each question."""
    text: str
    columns: list
    withheld: list
    listed: list
    dates: list
    rows: int = 0


def table_or_sample(csv_bytes: bytes, filename: str, table: pd.DataFrame | None = None) -> tuple[pd.DataFrame, bool]:
    """(the table a question works on, False), or (the first rows of a file that is not read as a whole, True)."""
    if table is not None:
        return table, False
    if should_use_large_csv_path(csv_bytes, filename):
        return _large_file_schema(csv_bytes)[0], True
    from storage.cache_layer import cached_rule_clean
    return cached_rule_clean(read_tabular_file(csv_bytes, filename), csv_bytes, rule_based_clean)[0], False


def what_is_sent(csv_bytes: bytes, filename: str, table: pd.DataFrame | None = None) -> Sent:
    """Made by the same functions as the question itself, under the rules of security/sending.py."""
    from security.pii_redaction import personal_columns
    if table is None and should_use_large_csv_path(csv_bytes, filename):
        sample, text, rows = _large_file_schema(csv_bytes)
        return Sent(text, [str(c) for c in sample.columns], [str(c) for c in personal_columns(sample.columns)], [], [], rows)
    from analysis.query_engine import schema_lines
    lines = schema_lines(table_or_sample(csv_bytes, filename, table)[0])
    of = lambda holds: [str(c) for c, _, h in lines if h == holds]
    return Sent("\n".join(line for _, line, _ in lines), [str(c) for c, _, _ in lines], of("withheld"), of("listed"), of("dates"))


def _execute_query_against_df(df: pd.DataFrame, query: str, session_id: str, metrics=None, memory=None) -> dict:
    """The second half of the pipeline — route query (shortcut or LLM) ->
    sandboxed exec -> shape result — split out from run_analysis() so a
    session_cache hit can jump straight here with an already-cleaned
    DataFrame, skipping the fetch + parse + clean that produced it the
    first time. This is the ONLY part of the pipeline that genuinely
    differs between two questions about the same upload; everything
    before it (fetch, parse, clean) is identical every time and is
    exactly what session_cache exists to avoid redoing.

    Imports query_engine/llm_provider lazily, inside the function, rather
    than at module load time. Both transitively require `streamlit`
    (llm_provider.py uses st.cache_data for the code-gen cache) even
    though this is a pure API service with no UI — lazy import means a
    missing/broken streamlit install fails loudly on first real request
    instead of crashing api.py at startup before you even get to see
    what's wrong.
    """
    # RELIABILITY / hazard H1 (wrong answer shown as if verified): a file with
    # headers but no data rows - which is also how arbitrary non-tabular text
    # parses - used to reach the LLM, which would happily write code that
    # "succeeds" on an empty frame. Refuse it here, in code, before any model
    # call, so the outcome never depends on what a model writes.
    if len(df) == 0:
        return {
            "success": False, "resultType": "error", "resultData": None,
            "error": "The file has no data rows, so there is nothing to analyze. "
                     "Check that it is a valid table with a header row followed by data.",
        }
    # Rules that the workspace remembers: their rows are gone before anything is described to the AI or calculated.
    if memory:
        df = memory.table(df)
        if memory.nothing_left(df):
            return {"success": False, "resultType": "error", "resultData": None, "error": "Your saved rules leave out every row of this file, so there is nothing to analyze. Ask without the rules, or change them on the Memory page."}
    # A question about what the data IS has no computation to plan: answer it
    # from the table itself, with no model call (analysis/dataset_profile.py).
    from analysis import answer_guard, dataset_profile
    if dataset_profile.is_describe_question(query):
        return dataset_profile.profile_frame(df)

    retried = False
    try:
        from analysis.query_engine import (
            detect_shortcut,
            build_analysis_prompt,
            llm_with_fallback,
            extract_and_clean_code,
        )

        # Personal data in the typed question never reaches the model: it gets names for the values, and the
        # values are put back here, in the plan or the code that runs. See security/question_mask.py.
        from security.question_mask import QuestionMask
        mask = QuestionMask(query, {"": df})

        # A shortcut answers for the whole table, so it is wrong for a question about one person.
        # ... and for a saved metric, whose name may be the name of a column.
        shortcut_code = None if mask or (metrics and metrics.open(df, mask.hide)) else detect_shortcut(query, df)
        shortcut_used = shortcut_code is not None
        # Column names PLUS value spellings / date ranges, so generated
        # filters match the data (see query_engine.describe_schema). It's
        # user data, so it is fenced as untrusted like every other prompt.
        from analysis.query_engine import describe_schema
        from security.prompt_injection_guard import wrap_untrusted
        schema_text = wrap_untrusted(describe_schema(df), source_label="dataset columns and values")

        plan_fallback = None
        if not shortcut_used:
            # Preferred route for ordinary questions: the model proposes DATA (a plan),
            # code validates and compiles it. See analysis/plan_service.py.
            from analysis import plan_service
            attempt = plan_service.answer_with_plan(df, query, schema_text, llm_with_fallback, session_id, mask, metrics, memory)
            if attempt.unmappable:
                # Never swap in a different computation, and do not try the code route either.
                return answer_guard.unmappable_response(df)
            if attempt.result is not None:
                res = attempt.result
                # Hazard H1: compute the same plan a second, independent way and
                # compare. A disagreement is WITHHELD, never shown and never
                # silently replaced by generated code. See analysis/plan_verify.py.
                from analysis import plan_fit, plan_verify
                verification = plan_verify.verify(res.plan, df, res.frame)
                # A plan that both engines agree on can still have ignored part of
                # the question. Where that is detectable, do not claim a cross-check.
                of_a_metric = bool(metrics and metrics.used)
                asked = dataclasses.replace(res.plan, filters=metrics.asked_filters(res.plan)) if of_a_metric else res.plan
                words = metrics.rest() if of_a_metric else query
                dropped = plan_verify.dropped_condition(words, asked) or attempt.ignored
                if verification.status == "verified" and not dropped:
                    dropped = plan_fit.doubt(words, res.plan, df)
                if verification.status == "verified" and dropped:
                    verification = plan_verify.Verification("unverified", [dropped], verification.checks)
                if verification.status == "disagreement":
                    try:
                        from audit import audit_log
                        audit_log.record("plan_verification_disagreement",
                                         reasons=verification.reasons[:5], sql=res.sql)
                    except Exception:
                        pass
                    return {
                        "success": False, "resultType": "error", "resultData": None,
                        "error": ("I can't verify this answer, so I'm not showing it. Two independent "
                                  "computations of the same question disagreed. Try rephrasing the question."),
                        "errorDetail": verification.reasons[0],
                        "abstained": True,
                        "method": "query_plan",
                        "code": res.sql,
                        "retried": attempt.retried,
                        "verification": verification.to_dict(),
                        "plan": res.plan.to_dict(),
                        "sql": res.sql,
                    }
                shown = metrics.finish(res.frame) if of_a_metric else res.frame
                shaped = _shape_result(shown)
                said = _remarks(shaped, res, df, shown, query, metrics.whole if of_a_metric else None)
                basis = _describe_basis(shown, "query_plan", len(df))
                if verification.status == "verified":
                    basis["basis"] = ("Computed from a validated query plan, run as parameterised SQL and "
                                      "cross-checked by an independent second computation")
                else:
                    why = verification.reasons[0] if verification.reasons else "the second computation could not run"
                    basis["basis"] = ("Computed from a validated query plan, run as parameterised SQL. "
                                      "NOT cross-checked: " + why)
                return {
                    "success": shaped["resultType"] != "error",
                    "error": shaped.get("error"),
                    "code": res.sql,
                    "retried": attempt.retried,
                    **basis,
                    **{k: v for k, v in shaped.items() if k != "error"},
                    "remarks": said,
                    "plan": res.plan.to_dict(),
                    "sql": res.sql,
                    "verification": verification.to_dict(),
                }
            plan_fallback = attempt.fallback_reason

        if shortcut_used:
            code = shortcut_code
        else:
            prompt = build_analysis_prompt(schema_text, mask.question)
            raw = llm_with_fallback(gate.says(prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.1, session_id=session_id)
            written = extract_and_clean_code(raw)       # as the model wrote it, with the names
            code = mask.restore_code(written)

        # 25s, not sandbox_limits.py's 10s default: on Windows (spawn-only,
        # no fork), each sandboxed run cold-imports pandas/numpy/matplotlib/
        # plotly fresh in a new process — this overhead alone can approach
        # 10s locally. Render (Linux, fork) doesn't pay this cost, so
        # production should rarely need anywhere near this ceiling — this
        # is a local-dev accommodation, not evidence the pipeline is slow.
        problem = None if shortcut_used else mask.unusable(written)
        sbr = SandboxResult(False, error=problem) if problem else _run_for_a_result(code, df)

        # One repair attempt, same as Auto-Analyze charts already get: show
        # the model its own code and the exact error. Generated code varies
        # run to run, so one blocked method or wrong column name shouldn't
        # cost the user the whole answer. Shortcuts are deterministic and
        # aren't retried; the repaired code goes through the same sandbox.
        retried = False
        if not sbr.success and not shortcut_used and "timed out" not in (sbr.error or "").lower():
            retry_prompt = _build_query_repair_prompt(schema_text, mask.question, written, for_the_ai(mask.hide(sbr.error), written, [df]))
            raw = llm_with_fallback(gate.says(retry_prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.0, session_id=session_id)
            rewritten = extract_and_clean_code(raw)
            repaired = mask.restore_code(rewritten)
            if repaired.strip() and repaired.strip() != code.strip() and not mask.unusable(rewritten):
                retried = True
                first_error = sbr.error
                code = repaired
                sbr = _run_for_a_result(code, df)
                if not sbr.success:
                    sbr.error = f"{sbr.error} (first attempt: {first_error})"
    except Exception as e:
        # Anything unexpected here (a bad LLM response shape, an import
        # failure, a query_engine bug) becomes a clean error response
        # instead of an unhandled 500 — this is a public API endpoint now,
        # not a Streamlit script with its own error boundary.
        return _failed(e, "analysis failed")

    method = "shortcut" if shortcut_used else "generated_python"
    # The plan language could not express it and the code route then either
    # failed or returned a stand-in: say so plainly instead.
    if not shortcut_used and (
            (not sbr.success and plan_fallback and plan_fallback.startswith(("model reported", "invalid plan")))
            or (sbr.success and answer_guard.result_is_substitute(sbr.value, query, df))):
        return {**answer_guard.unmappable_response(df), "retried": retried,
                **({"planFallback": plan_fallback} if plan_fallback else {})}
    if not sbr.success:
        return _run_failed(sbr.error, code=code, method=method, retried=retried,
                           **({"planFallback": plan_fallback} if plan_fallback else {}))

    try:
        shaped = _shape_result(sbr.value)
        basis = _describe_basis(sbr.value, method, len(df))
    except Exception as e:
        # sbr.value came out of the sandbox successfully, but shaping it
        # into JSON (e.g. fig.to_json() on a malformed Plotly figure)
        # failed. Same principle as the guard above — clean error, not
        # a raw 500, and now we know exactly which stage failed if this
        # message shows up.
        return _failed(e, f"could not shape a {type(sbr.value).__name__} result", code=code)

    if shortcut_used and code.endswith(".head(20)") and len(df) > shaped.get("rowCount", len(df)):
        shaped |= {"totalRowCount": len(df), "truncated": True}
    if shaped.get("truncated"):
        from analysis.plan_fit import first_of
        shaped["remarks"] = [first_of(shaped["rowCount"], shaped["totalRowCount"])]
    return {
        "success": shaped["resultType"] != "error",
        "error": shaped.get("error"),
        "code": code,
        "retried": retried,
        **({"planFallback": plan_fallback} if plan_fallback else {}),
        **basis,
        **{k: v for k, v in shaped.items() if k != "error"},
    }


def _run_for_a_result(code: str, df: pd.DataFrame):
    """Runs the code. When it ends without a result there is no answer: that is an error, so that it is repaired once and never shown as "null"."""
    done = run_sandboxed(code, df, timeout_seconds=25)
    return SandboxResult(False, error=NO_RESULT) if done.success and (not done.produced or done.value is None) else done


def _build_query_repair_prompt(schema_text: str, query: str, code: str, error: str) -> str:
    from analysis.query_engine import build_analysis_prompt
    return (
        build_analysis_prompt(schema_text, query)
        + "\n\nYOUR PREVIOUS ATTEMPT FAILED.\n"
        + "Previous code:\n```python\n" + code + "\n```\n"
        + "Error: " + str(error) + "\n\n"
        + "Rewrite the code so it answers the same request and works. If the error "
        + "says something is 'blocked in the sandbox', do NOT use it — reach the same "
        + "result with basic pandas operations (groupby/agg/value_counts/reset_index/"
        + "sort_values/rename). Output ONLY the corrected Python code."
    )


def _within_deadline(fn) -> dict:
    """Hazard H5: one time budget for the whole request (llm/resilience.py), so
    a slow model cannot hold it open, and a note on the response when the
    second provider had to answer."""
    from llm import resilience
    return resilience.run_with_deadline(fn)


def run_analysis_from_cleaned_df(cleaned_df: pd.DataFrame, query: str, session_id: str, metrics=None, memory=None) -> dict:
    """The cache-hit fast path: session_cache already has this exact
    (session, file) pair's cleaned DataFrame from a previous request, so
    there's nothing to fetch or parse or clean this time — just route
    and run the new question against it. api.py calls this instead of
    run_analysis() whenever session_cache.get() returns a hit, skipping
    the Blob fetch entirely on its side too. Which version of the dataset that
    is, api.py knows and adds to the answer."""
    return _within_deadline(lambda: _execute_query_against_df(cleaned_df, query, session_id, metrics, memory))


def read_table(csv_bytes: bytes, filename: str) -> pd.DataFrame:
    """An uploaded file as the table that is worked on: read, and cleaned by the rules. Raises when it cannot be read."""
    from storage import cache_layer
    return cache_layer.cached_rule_clean(read_tabular_file(csv_bytes, filename), csv_bytes, rule_based_clean)[0]


def run_analysis(csv_bytes: bytes, filename: str, query: str, session_id: str, file_url: str | None = None, metrics=None, memory=None) -> dict:
    """
    The full pipeline: parse CSV -> clean -> route query (shortcut or LLM)
    -> sandboxed exec -> shape result.

    Returns a dict matching the /analyze response contract exactly:
        {success, resultType, resultData, error, code, method, basis,
         rowsAnalyzed, resultRows}

    Files above file_reader.LARGE_FILE_THRESHOLD_BYTES (CSV/TXT only —
    see should_use_large_csv_path) never reach pd.read_csv() at all;
    they're routed to _run_large_csv_analysis() before any parsing
    happens, which queries the file through DuckDB's own CSV engine
    instead. This decision is made on the raw bytes' size, so the
    "expensive" case (a huge file) is exactly the case that skips
    pandas — not a fallback for when pandas already failed. The large-
    file path is also deliberately NOT cached here — see session_cache.py's
    module docstring (SCOPE) for why.

    `file_url` is optional and used ONLY as a session_cache key — this
    function has no other use for it and doesn't fetch anything itself
    (api.py already did that). When provided, and the file takes the
    small/medium path, the cleaned DataFrame is cached so the NEXT
    request for this exact (session_id, file_url) can skip straight to
    run_analysis_from_cleaned_df() instead of landing here again. Callers
    that don't pass it (e.g. existing tests, or any call site that
    doesn't have a stable file_url to key on) simply don't get caching —
    not an error, just no caching for that call.
    """
    if should_use_large_csv_path(csv_bytes, filename):
        if memory:
            memory.no_rules("cannot be used for a file of this size")
        return _within_deadline(lambda: _run_large_csv_analysis(csv_bytes, filename, query, session_id))

    try:
        df = read_table(csv_bytes, filename)
    except Exception as e:
        print(f"[analysis] could not read {filename!r}: {type(e).__name__}: {e}", flush=True)
        return {"success": False, "resultType": "error", "resultData": None, "error": workbook.reason(e, UNREADABLE_FILE_ERROR)}

    if file_url:
        from storage import session_cache
        session_cache.put(session_id, file_url, filename, csv_bytes, df)

    return _within_deadline(lambda: _execute_query_against_df(df, query, session_id, metrics, memory))
