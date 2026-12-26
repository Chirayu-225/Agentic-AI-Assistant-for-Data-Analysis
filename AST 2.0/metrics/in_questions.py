"""
in_questions.py - a saved metric that is named in a question. The AI only says that it is meant, with {"metric": "Net revenue"}; what it
means is put in here, from the saved definition, before the plan is checked.

    named(space, dataset id, question)     the metrics whose name stands in the question, or None. Without one, nothing changes for a question
    Named.open(table, hide)                keeps those that fit the table
    Named.prompt()                         what the AI is told about them
    Named.fill(plan)                       puts the definition into the plan. Raises PlanError
    Named.finish(frame)                    divides, sorts and cuts for a ratio, after both computations agreed
    Named.said(answer)                     adds to the answer which definition it uses, or that it uses none

One metric to a question, without another calculation beside it: the filters of a plan count for everything in it.
"""
from __future__ import annotations

import re
from typing import Callable, Optional

import pandas as pd

from analysis import query_plan
from analysis.query_plan import PlanError
from metrics import definition as defs
from security.pii_redaction import withheld_columns
from security.sending import values_allowed
from storage import metric_rows

_ALONE = 'a saved metric stands alone in select, next to plain columns only; if the question needs another calculation too, reply {"unsupported": true}'


def _words(text) -> list[str]:
    return re.findall(r"\w+", str(text).casefold())


def _within(name: str, question: str) -> bool:
    return bool(_words(name)) and f" {' '.join(_words(name))} " in f" {' '.join(_words(question))} "


def named(space, dataset_id, question: str) -> Optional["Named"]:
    found = [m for m in metric_rows.of_dataset(space, dataset_id) if _within(m.name, question)]
    # "Revenue" is not meant where "Net revenue" is written
    found = [m for m in found if not any(o is not m and _within(m.name, o.name) and not _within(m.name, _without(question, o.name)) for o in found)]
    return Named(found, question) if found else None


def _without(question: str, name: str) -> str:
    return f" {' '.join(_words(question))} ".replace(f" {' '.join(_words(name))} ", " ")


class Named:
    def __init__(self, metrics: list, question: str):
        self.metrics, self.question = metrics, question
        self.used = None
        self._names, self._sentences, self._ratio, self._added = {}, {}, None, 0

    def open(self, table: pd.DataFrame, hide: Callable[[str], str] = str) -> bool:
        """`hide`: takes personal values of the question out of a name and a definition as well."""
        held = {str(c) for c in withheld_columns(table.columns)}
        self._columns = {str(c) for c in table.columns}
        for m in self.metrics:
            try:
                wanted = defs.read(m.definition)
                defs.fits(wanted, table, new=False)
            except defs.Unusable:
                continue
            name = hide(m.name)
            self._names[" ".join(_words(name))] = (m, wanted)
            self._sentences[name] = hide(defs.sentence(wanted, lambda column: values_allowed() and column not in held))
        return bool(self._names)

    def prompt(self) -> str:
        if not self._names:
            return ""
        listed = "\n".join(f'- {name}: {says}' for name, says in self._sentences.items())
        return (f"\nSaved metrics of this team. Their calculation and their filters are fixed and are put in for you:\n{listed}\n"
                'When the question asks for one of them, write {"metric": "<its name>"} as the only calculation in select. Do not write its calculation or its filters yourself. '
                "Add the other conditions of the question as filters, and group_by as usual. To sort, use its name in order_by.\n")

    def fill(self, plan):
        self.used, self._ratio, self._added = None, None, 0
        if not isinstance(plan, dict) or not isinstance(plan.get("select"), list):
            return plan
        asked = [i for i in plan["select"] if isinstance(i, dict) and "metric" in i]
        if not asked:
            return plan
        if len(asked) > 1 or any(isinstance(i, dict) and i.get("agg") for i in plan["select"]):
            raise PlanError(_ALONE)
        item = asked[0]
        if set(item) - {"metric", "as"} or " ".join(_words(item["metric"])) not in self._names:
            raise PlanError("unknown metric; use one of the listed names, exactly")
        metric, wanted = self._names[" ".join(_words(item["metric"]))]
        out = self._free("_".join(re.findall(r"[a-z0-9]+", metric.name.lower()))[:50] or "metric")
        parts = [{"agg": wanted.calculation.agg, "column": wanted.calculation.column, "as": out}]
        if wanted.below:
            parts.append({"agg": wanted.below.agg, "column": wanted.below.column, "as": self._free(out + "_divided_by")})
        select = [p for i in plan["select"] for p in (parts if i is item else [i])]
        filters = plan.get("filters", [])
        if not isinstance(filters, list):
            raise PlanError("filters must be a list")
        own = [f if f["op"] not in ("is_null", "not_null") else {"column": f["column"], "op": f["op"]} for f in wanted.to_dict()["filters"]]
        order = plan.get("order_by", [])
        if isinstance(order, list):
            known = {" ".join(_words(n)) for n in (item["metric"], item.get("as") or item["metric"], metric.name)}
            order = [{**o, "by": out} if isinstance(o, dict) and " ".join(_words(o.get("by"))) in known else o for o in order]
        new = {**plan, "select": select, "filters": [*filters, *own], "order_by": order}
        if wanted.below:
            limit = plan.get("limit", query_plan.DEFAULT_LIMIT)
            if not query_plan._is_int(limit) or not 1 <= limit <= query_plan.MAX_LIMIT or not isinstance(order, list):
                raise PlanError(f"limit must be an integer between 1 and {query_plan.MAX_LIMIT}")
            self._ratio = (out, parts[1]["as"], [(o.get("by"), o.get("dir", "asc")) for o in order if isinstance(o, dict)], limit)
            new |= {"order_by": [o for o in order if isinstance(o, dict) and o.get("by") != out], "limit": query_plan.MAX_LIMIT}
        self.used, self._added = metric, len(own)
        return new

    def _free(self, name: str) -> str:
        name = name if not name[0].isdigit() else "m_" + name
        while name in self._columns:
            name += "_metric"
        return name

    def asked_filters(self, plan: query_plan.Plan) -> tuple:
        """The filters that came from the question, without those of the metric."""
        return plan.filters[:len(plan.filters) - self._added]

    def rest(self) -> str:
        """The question without the name of the metric, whose words are no condition."""
        return _without(self.question, self.used.name) if self.used else self.question

    def finish(self, frame: pd.DataFrame) -> pd.DataFrame:
        """`self.whole`: for a ratio, how many rows there are before its limit."""
        self.whole = None
        if self._ratio is None:
            return frame
        out, below, order, limit = self._ratio
        if len(frame) >= query_plan.MAX_LIMIT:
            raise query_plan.PlanExecutionError("too many groups for a ratio")
        top, under = pd.to_numeric(frame[out], errors="coerce"), pd.to_numeric(frame[below], errors="coerce")
        frame = frame.assign(**{out: (top / under.where(under != 0)).astype("float64")}).drop(columns=[below])
        if any(by == out for by, _ in order):
            frame = frame.sort_values([by for by, _ in order], ascending=[d != "desc" for _, d in order], kind="stable", na_position="last")
        self.whole = len(frame)
        return frame.head(limit).reset_index(drop=True)

    def said(self, answer: dict) -> dict:
        if not answer.get("success") or "basis" not in answer:
            return answer
        if self.used is not None and answer.get("method") == "query_plan":
            text = f"Uses your definition of {self.used.name}, version {self.used.version_no}: {defs.sentence(defs.read(self.used.definition))}"
            return {**answer, "basis": f"{answer['basis']}. {text}", "metric": {"id": str(self.used.id), "name": self.used.name, "version": self.used.version_no}}
        names = " and ".join(m.name for m in self.metrics)
        return {**answer, "basis": f"{answer['basis']}. This does not use your saved definition of {names}"}
