"""
The model-facing half of the typed query plan (see analysis/query_plan.py).

Asks the model for a JSON plan, validates it, gives it ONE repair attempt that
shows the validator's message, and executes it. Reports why it gave up when it
does, so the caller can fall back to the sandboxed-Python route and the
response can say which route produced the answer.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd

from analysis import answer_guard
from analysis import masked_question
from analysis import query_plan as qp
from llm import gate
from security import sending
from security.error_values import for_the_ai
from security.question_mask import QuestionMask

PLAN_PROMPT_MARKER = "JSON QUERY PLAN"

_CHART_WORDS = ("plot", "chart", "graph", "visuali", "scatter", "histogram", "heatmap", "pie ")


def plan_path_enabled() -> bool:
    return os.environ.get("AST_QUERY_PLAN", "1").strip().lower() not in ("0", "false", "no", "off")


def wants_chart(question: str) -> bool:
    q = question.lower()
    return any(w in q for w in _CHART_WORDS)


def build_plan_prompt(schema_text: str, question: str, error: str | None = None,
                      previous: str | None = None, metrics: str = "") -> str:
    repair = ""
    if error:
        repair = (
            "\nYour previous reply was rejected by the validator.\n"
            f"Previous reply:\n{(previous or '')[:1500]}\n"
            f"Validator message: {error}\n"
            "Reply again with a corrected plan (or {\"unsupported\": true}).\n"
        )
    return f"""You translate a data question into a {PLAN_PROMPT_MARKER}. You do NOT write code.

Table columns and value spellings (use ONLY these column names, exactly):
{schema_text}
{metrics}
Question:
{question}
{repair}
Reply with ONE JSON object and nothing else. Keys (all optional except select):
  "select":   list of items. Each item is either
                 {{"column": "<column>", "as": "<optional name>"}}                 plain column
                 {{"agg": "<aggregate>", "column": "<column or null>", "as": "<name>"}}  aggregate
             aggregates: count, count_distinct, sum, avg, min, max, median
             (count with "column": null or "*" counts all rows; sum/avg/median need numeric columns)
  "filters":  list of {{"column": "<column>", "op": "<operator>", "value": <value>}}, all combined with AND
             operators: =, !=, <, <=, >, >=, between (value [low, high]), in, not_in (value is a list),
             contains (text, case-insensitive), is_null, not_null (no "value")
             dates are text like "2024-03-01"; text values must match the listed spellings exactly
  "group_by": list of columns. Required when select mixes plain columns with aggregates.
  "order_by": list of {{"by": "<output name>", "dir": "asc" or "desc"}}
  "limit":    integer 1-10000

Rules:
- Output names given with "as" use letters, digits and underscores only and must not equal an existing column name.
- If the question needs something this language cannot express (a chart, a join, a regression, a custom
  formula, anything else), reply exactly: {{"unsupported": true}}
- Every condition in the question ("excluding ...", "only ...", "net", "above ...", "in 2024") must become a
  filter. If a condition cannot be written as a filter on the listed columns and values, reply
  {{"unsupported": true}}. Never drop a condition.
- An aggregate works DOWN one column. If the answer needs several columns of the same row combined
  (added, subtracted, averaged, compared - for example a yearly total from a table with one column per month),
  reply {{"unsupported": true}}.
- Never name an output something it is not (do not call one month's sum "total").
- Never invent columns or values."""


@dataclass
class PlanAttempt:
    result: Optional[qp.PlanResult]
    llm_calls: int
    fallback_reason: Optional[str]
    retried: bool = False
    unmappable: bool = False  # the plan was only a stand-in for the question: do not answer
    ignored: Optional[str] = None  # why the plan may have left out a masked value of the question


def _unsupported(raw: str) -> bool:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return False
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return False
    return isinstance(obj, dict) and obj.get("unsupported") is True


def answer_with_plan(df: pd.DataFrame, question: str, schema_text: str,
                     llm: Callable, session_id: str = "", mask: Optional[QuestionMask] = None, metrics=None, memory=None) -> PlanAttempt:
    """`question` stays here; the model gets the masked one. `metrics`: saved metrics that the question names (metrics/in_questions.py). `memory`:
    what the workspace remembers (metrics/remembered.py); its notes go with the question."""
    mask = mask or QuestionMask(question, {"": df})
    fill = masked_question.plan_filler(mask, df)
    known = metrics.prompt() if metrics else ""
    if known:                                       # the filters of a metric hold real values, so they come after the names are put back
        put_back = fill
        fill = lambda plan: metrics.fill(put_back(plan))
    if not plan_path_enabled():
        return PlanAttempt(None, 0, "plan route disabled")
    if wants_chart(question):
        return PlanAttempt(None, 0, "chart request")

    notes = memory.notes(df, mask) if memory else ""
    kinds = gate.QUESTION, *sending.table_kinds(), *([gate.METRICS] if known else []), *([gate.NOTE] if notes else [])
    raw = llm(gate.says(build_plan_prompt(schema_text, mask.question, metrics=known + notes), *kinds), temperature=0.0, session_id=session_id)
    calls, retried = 1, False
    if _unsupported(raw):
        return PlanAttempt(None, calls, "model reported the question is outside the plan language")
    try:
        plan = qp.parse_plan(raw, df, fill)
    except qp.PlanError as first_error:
        raw2 = llm(gate.says(build_plan_prompt(schema_text, mask.question, error=for_the_ai(mask.hide(first_error), raw, [df]), previous=raw, metrics=known + notes), *kinds),
                   temperature=0.0, session_id=session_id)
        calls, retried = 2, True
        if _unsupported(raw2):
            return PlanAttempt(None, calls, "model reported the question is outside the plan language", True)
        try:
            plan = qp.parse_plan(raw2, df, fill)
            raw = raw2
        except qp.PlanError as second_error:
            return PlanAttempt(None, calls, f"invalid plan after repair: {second_error}", True)

    if not (known and metrics.used):                # the name and the calculation of a saved metric are a person's own
        if answer_guard.plan_is_substitute(plan, question, qp.DEFAULT_LIMIT):
            return PlanAttempt(None, calls, "the plan did not answer the question", retried, unmappable=True)
        plan = answer_guard.honest_plan(plan, question, df)

    try:
        result = qp.execute_plan(plan, df)
    except qp.PlanExecutionError as e:
        return PlanAttempt(None, calls, f"plan failed to execute: {e}", retried)
    return PlanAttempt(result, calls, None, retried, ignored=masked_question.unused_value(mask, raw))
