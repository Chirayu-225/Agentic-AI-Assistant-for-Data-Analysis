"""
metric_specialist.py - turns words into the definition of a metric, or suggests a few for a new table. Nothing is saved here.

    from_words(space, feed, text)      1 AI call, 2 when the first reply cannot be used. Returns Written or raises Refused
    suggest(space, feed, taken)        1 AI call for up to 8. A suggestion that cannot be used is left out

The AI gets the names, types and spellings of the columns, as for a question (query_engine.describe_schema), and answers with the closed
form of metrics/definition.py. Every reply is checked like something a person sent. The caller sets the privacy rules (jobs/privacy.py).
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import pandas as pd

from analysis import masked_question, query_plan
from analysis.query_engine import describe_schema
from llm import gate, llm_provider
from metrics import catalogue, definition
from metrics.definition import Definition, Unusable
from security import sending
from security.error_values import for_the_ai
from security.prompt_injection_guard import wrap_untrusted
from security.question_mask import QuestionMask

MOST_SUGGESTED, MOST_TEXT = 8, 500
KEYS = {"name", "calculation", "dividedBy", "filters", "splits", "unit", "better"}
CANNOT = "This could not be turned into a metric. Try other words with the names of the columns, or use the form."
NONE_FOUND = "No metric could be suggested for this table. Use the form to define one."


class Refused(ValueError):
    """str(e) is written for the user."""


@dataclass(frozen=True)
class Written:
    name: str
    definition: Definition
    unknown: tuple = ()             # values of filters that no row has: often another spelling


_FORM = """  "name":        a short name, such as "Net revenue"
  "calculation": {"agg": "<aggregate>", "column": "<column or null>"}
                 aggregates: count (column null: number of rows), count_distinct, sum, avg, min, max, median. All but the counts need a number column
  "dividedBy":   null, or a second calculation of the same form, for a ratio
  "filters":     list of {"column": "<column>", "op": "<operator>", "value": <value>}, all combined with AND
                 operators: =, !=, <, <=, >, >=, between ([low, high]), in, not_in (a list), contains (text), is_null, not_null (no value)
  "splits":      up to 5 columns with few different values that it is useful to split by. Never a personal column
  "unit":        "" or a sign such as "₹" or "%", without digits
  "better":      "higher", "lower" or "neither\""""


def _prompt(table: pd.DataFrame, task: str, date_column: str, error: str = "", previous: str = "") -> str:
    again = f"\nYour previous reply was refused.\nPrevious reply:\n{previous[:1500]}\nReason: {error}\nReply again.\n" if error else ""
    return f"""You write the DEFINITION OF A METRIC for a table. You do not calculate anything and you do not write code.

Columns and value spellings (use ONLY these names, exactly):
{wrap_untrusted(describe_schema(table), source_label="dataset columns and values")}

{task}
{again}
A definition is one JSON object with these keys:
{_FORM}

Rules:
- The metric is counted by the date column {date_column!r}. That is set already: do not add it, and do not filter by a date.
- Every condition must be a filter on a listed column. Never invent a column or a value. Never drop a condition.
- No formula other than one calculation, or one divided by another."""


def _json(raw: str, opening: str, closing: str):
    start, end = (raw or "").find(opening), (raw or "").rfind(closing)
    if start < 0 or end <= start or len(raw) > query_plan.MAX_PLAN_CHARS:
        raise Unusable("The reply is not the JSON that was asked for.")
    try:
        return json.loads(raw[start:end + 1])
    except (ValueError, RecursionError):
        raise Unusable("The reply is not valid JSON.") from None


def _definition(space, feed, dataset, table: pd.DataFrame, found) -> tuple[str, Definition]:
    if not isinstance(found, dict) or set(found) - KEYS:
        raise Unusable("The reply has other keys than those that were asked for.")
    name = " ".join(str(found.get("name") or "").split())[:80]
    return name, catalogue.checked(space, feed, {k: v for k, v in found.items() if k != "name"}, table, dataset)


def _unknown(wanted: Definition, table: pd.DataFrame) -> tuple:
    """Texts in filters that are nowhere in their column."""
    out = []
    for column, op, value in wanted.filters:
        if op in ("=", "!=", "in", "not_in"):
            there = set(table[column].dropna().tolist())
            out += [(column, v) for v in (value if isinstance(value, tuple) else (value,)) if isinstance(v, str) and v not in there and definition.kind(table, column) == "str"]
    return tuple(out)


def _ask(space, prompt: str, *kinds: str) -> str:
    return llm_provider.llm_code_call(gate.says(prompt, *kinds), temperature=0.0, session_id=str(space))


def from_words(space, feed, text: str) -> Written:
    text = " ".join(str(text or "").split())[:MOST_TEXT]
    if not text:
        raise Refused("Type what the metric is, such as: revenue without cancelled orders.")
    dataset, table = catalogue.opened(space, feed)
    mask = QuestionMask(text, {"": table})
    fill = masked_question.plan_filler(mask, table)
    task = f'The person describes the metric like this:\n{mask.question}\n\nReply with ONE definition and nothing else. If it cannot be written in this form, reply exactly {{"unsupported": true}}.'
    kinds = gate.QUESTION, *sending.table_kinds()
    error = raw = ""
    for _ in range(2):
        raw = _ask(space, _prompt(table, task, feed.date_column, error, raw), *kinds)
        try:
            found = _json(raw, "{", "}")
            if isinstance(found, dict) and found.get("unsupported") is True:
                break
            name, wanted = _definition(space, feed, dataset, table, fill(found))
            return Written(mask.restore_text(name), wanted, _unknown(wanted, table))
        except (Unusable, query_plan.PlanError) as e:
            error = for_the_ai(mask.hide(e), raw, [table])
    raise Refused(CANNOT)


def suggest(space, feed, taken) -> list[Written]:
    """`taken`: the names that are used already."""
    dataset, table = catalogue.opened(space, feed)
    task = (f"Suggest up to {MOST_SUGGESTED} metrics that a team would want to follow every week with this table. "
            f"Reply with a JSON list of up to {MOST_SUGGESTED} definitions, each different, and nothing else.")
    try:
        found = _json(_ask(space, _prompt(table, task, feed.date_column), *sending.table_kinds()), "[", "]")
    except Unusable:
        found = []
    out, names, seen = [], {str(n).casefold() for n in taken}, set()
    for one in (found if isinstance(found, list) else [])[:MOST_SUGGESTED]:
        try:
            name, wanted = _definition(space, feed, dataset, table, one)
        except Unusable:
            continue
        what = json.dumps({**wanted.to_dict(), "splits": None, "unit": None, "better": None}, sort_keys=True)
        if not name or name.casefold() in names or what in seen:
            continue
        names.add(name.casefold()), seen.add(what)
        out.append(Written(name, wanted, _unknown(wanted, table)))
    if not out:
        raise Refused(NONE_FOUND)
    return out
