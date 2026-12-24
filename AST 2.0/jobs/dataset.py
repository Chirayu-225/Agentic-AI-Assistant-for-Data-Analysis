"""
dataset.py - what a request or a job about one dataset has in common: which table it works on, and what is kept of a report.
"""
from __future__ import annotations

import json

from fastapi.encoders import jsonable_encoder

from audit import audit_log
from data_cleaning import notice
from security.secret_text import without_secrets
from storage import cache_layer, datasets, versions, working_table


class Open:
    """The dataset that is worked on: this file under this name, and the table cleaning has made of it."""

    def __init__(self, owner, url: str, filename: str, dataset: datasets.Dataset | None = None):
        self.owner, self.url, self.filename = owner, url, filename
        self.dataset = dataset or datasets.find(owner, url, filename)
        if self.dataset is not None:        # so that this dataset's audit details can be erased with it
            audit_log.bind(dataset_id=str(self.dataset.id), filename=self.dataset.name[:80])
        self.key = working_table.key(url, self.dataset.id if self.dataset else None)
        version = self.dataset.version if self.dataset else None
        self.version = version if version is not None and not version.is_original else None      # None: not cleaned yet
        self.agent_day = self.dataset.agent_since.astimezone().date() if self.dataset and self.dataset.agent_since else None

    def table(self):
        """The current version's table (a copy), or None while the dataset is still the original file."""
        hit = working_table.get(self.owner, self.key) if self.version else None
        return hit.cleaned_df.copy() if hit else None

    def with_table(self) -> dict:
        table = self.table()
        return {} if table is None else {"table": table}

    def was_read(self, out) -> None:
        """Version 1, as soon as a report says how many rows and columns the file has. Looking changes nothing for a viewer."""
        if self.owner.may_change and self.dataset is not None and self.dataset.version is None and isinstance(out, dict) and out.get("success") and out.get("totalRows") is not None:
            versions.record_original(self.owner, self.dataset.id, out["totalRows"], out["totalColumns"])

    def cleaning(self, answer: dict | None = None, name: str = "", names=()) -> list[dict]:
        """What is still open in the cleaning of this table, for something computed from it: nothing, or one notice. Looked up now."""
        if self.dataset is None:
            return []
        said = notice.of(self.owner, self.dataset).about(notice.used_columns(answer, names) if answer is not None else None)
        return [{**({"name": name} if name else {}), **said}] if said else []

    def facts(self) -> dict:
        """What the page shows when a dataset was cleaned before: which version this is, what made it and when."""
        if self.version is None:
            return {}
        return {"dataset": {"versionNo": self.version.number, "changedBy": self.version.words, "changedAt": self.version.created_at.isoformat(timespec="seconds"),
                            "agentRan": self.agent_day is not None}}


def replace_damaged(this: Open, content: bytes, keep) -> None:
    """The agent found nothing to change, and the current version cannot be read: go on from the original file."""
    try:
        this.table()
    except versions.Damaged:
        from ingestion.file_reader import read_tabular_file
        from data_cleaning.cleaning import rule_based_clean
        keep(cache_layer.cached_rule_clean(read_tabular_file(content, this.filename), content, rule_based_clean)[0])


# ── what is kept of an answer ────────────────────────────────────────────────
# Only what the page shows, named here field by field, so a field added to an answer later is not saved by accident.
_REPORT_FIELDS = ("success", "filename", "droppedUnverified", "chartsError", "timedOut", "llmFallbackUsed", "cleaning")
_FINDING_FIELDS = ("finding", "action", "question", "code", "evidence", "verified")
_CHART_FIELDS = ("title", "why", "resultType", "resultData", "code", "failed", "spec", "limitReached")


def only(value: dict, fields: tuple) -> dict:
    return {k: value[k] for k in fields if k in value}


def as_text(body: dict) -> str:
    """The answer as the browser gets it, as JSON text without secrets."""
    return without_secrets(json.dumps(jsonable_encoder(body), ensure_ascii=False, allow_nan=False))


def report_chart(chart: dict) -> dict:
    return only(chart, _CHART_FIELDS)


def report_to_save(out: dict) -> tuple[str, str]:
    """(its title, its text) for storage/saved.py."""
    findings = [only(f, _FINDING_FIELDS) for f in out.get("insights") or []]
    body = only(out, _REPORT_FIELDS) | {"insights": findings, "charts": [report_chart(ch) for ch in out.get("charts") or []], "followUps": []}
    n = len(findings)
    return f"Auto-Analyze, {n} finding{'' if n == 1 else 's'}", as_text(body)
