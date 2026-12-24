"""
audit_service.py — the audit trail behind the dashboard.

  build_audit    re-runs the deterministic pipeline on the upload (the reader and the cleaner come from the cache, so this is
                 cheap) and records every change in an audit_ledger.Ledger. scope "clean" = the rule cleaner only;
                 scope "agent" = also the fill, the value repairs, the exact-arithmetic fill and whatever the AI step and
                 the user's answers left in the working table (storage/working_table.py).
  audit_page     one page of the change list (filters), for the dashboard.
  audit_csv      the whole change list as CSV.
  remove_duplicates   the user's answer to "keep or remove the identical rows": drops the repeats from the working table.

No model is involved anywhere in here.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from audit import audit_ledger as al

RULE_LABELS = {
    "unit_in_text": "Unit in text converted",
    "percent_scale": "Percent scale fixed",
    "magnitude_outlier": "Decimal shift fixed",
    "impossible_negative": "Impossible negative blanked",
    "future_date": "Future date blanked",
    "end_before_start": "End date before start blanked",
    "mixed_dates": "Mixed date formats unified",
    "swapped_values": "Swapped values corrected",
    "near_duplicate": "Near-duplicate row removed",
}
_ACTION_OF = {"rescaled": "changed", "converted": "changed", "swapped": "changed", "unified": "changed",
              "blanked": "blanked", "dropped": "removed"}


def _key(session_id, file_url, scope):
    """With the version the dataset is on: another process may have made a newer one."""
    from storage import working_table
    return (session_id, file_url, scope, working_table.version_of(session_id, file_url))


def _validator_rules(vr: dict):
    rules, ev = {}, {}
    for e in vr.get("entries", []):
        label = RULE_LABELS.get(e.get("rule"), str(e.get("rule")))
        col = e.get("column")
        act = _ACTION_OF.get(e.get("action"), "changed")
        rules[(col, act)] = label
        rules.setdefault(col, label)
        ev[("Value repairs", label, col)] = e.get("evidence", "")
    return rules, ev


class TooLarge(RuntimeError):
    """str(e) is written for the user."""


def build_audit(content: bytes, filename: str, session_id: str, file_url: str, scope: str = "clean", force: bool = False,
                agent_day=None, ops: list | None = None):
    """-> (ledger, summary), from the store when this exact (session, file, scope) was built a moment ago. The steps the user
    took come from the saved version of the dataset, so the trail is the same after a restart. `agent_day` is the day the
    agent ran: what was a future date then is judged as of that day, not of today. `ops`: the list of a version of the new cleaning."""
    from storage import cache_layer
    from storage import working_table
    from data_cleaning.cleaning import rule_based_clean
    from ingestion.file_reader import read_tabular_file

    scope = "agent" if scope == "agent" else "clean"
    key = _key(session_id, file_url, scope)
    if not force:
        hit = al.store_get(key)
        if hit is not None:
            return hit

    if ops is not None:
        from data_cleaning import clean_large, clean_trail
        if len(content) > clean_large.TRAIL_UP_TO:
            raise TooLarge("The list of changed cells is made for files up to 15 MB. “Look at the cleaning” shows every step, with how many cells it changed.")
        ledger, summary = clean_trail.build(content, filename, hashlib.sha256(content).hexdigest(), ops)
        return _kept(key, ledger, summary, scope, filename)

    raw = read_tabular_file(content, filename)
    clean, log = cache_layer.cached_rule_clean(raw, content, rule_based_clean)
    ledger = al.Ledger.for_clean(raw, clean)
    ledger.start(clean)
    ledger.evidence.update({("Rule cleaning", None, None): ""})
    # evidence for the cleaner's rules: the log line that names the column
    wanted = {"Placeholder value (sentinel) replaced by blank": "sentinel", "Spelling variant merged": "Merged spelling",
              "Spacing or case standardised": "Merged spelling", "Value could not be read, left blank": "could not"}
    for line in log:
        for col in clean.columns:
            if f"'{col}'" in line:
                for rule, word in wanted.items():
                    if word in line:
                        ledger.evidence.setdefault(("Rule cleaning", rule, str(col)), line.lstrip("✓⚠ ").strip())
    final = clean
    if scope == "agent":
        from data_cleaning.fill_missing import fill_derived, fill_missing
        from data_cleaning.value_validators import validate_values
        filled, fr = fill_missing(clean)
        fill_rules = {e["column"]: "Filled from other rows that prove the value" for e in fr["filled"]}
        ledger.advance("Fill from evidence", filled, rules=fill_rules,
                       evidence={("Fill from evidence", "Filled from other rows that prove the value", e["column"]): e.get("value", "")
                                 for e in fr["filled"]})
        repaired, vr = validate_values(filled, today=agent_day)
        rules, ev = _validator_rules(vr)
        ledger.advance("Value repairs", repaired, rules=rules, removed_reason="Near-duplicate row removed", evidence=ev)
        derived, de = fill_derived(repaired)
        ledger.advance("Exact arithmetic", derived, default_rule="Computed exactly from other columns",
                       evidence={("Exact arithmetic", "Computed exactly from other columns", e["column"]): e.get("value", "")
                                 for e in de})
        final = derived
    work = working_table.get(session_id, file_url)
    if work is not None and isinstance(work.cleaned_df, pd.DataFrame):
        # the table the questions use: whatever the AI step, the fill buttons and the duplicate choice left in it
        ledger.advance("AI fix and your choices", work.cleaned_df,
                       default_rule="AI-suggested safe change, or your answer", removed_reason="Removed at your request")
        final = work.cleaned_df
    summary = ledger.summary(final, dup_columns=[c for c in clean.columns if c in final.columns])
    return _kept(key, ledger, summary, scope, filename)


def _kept(key, ledger, summary: dict, scope: str, filename: str):
    summary["scope"] = scope
    summary["filename"] = filename
    from datetime import datetime, timezone
    summary["builtAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")   # one pass records every step
    ledger.release()
    al.store_put(key, ledger, summary)
    return ledger, summary


def audit_response(content, filename, session_id, file_url, scope="clean", offset=0, limit=100,
                   rule=None, column=None, action=None, q=None, force=False, agent_day=None, ops=None) -> dict:
    ledger, summary = build_audit(content, filename, session_id, file_url, scope, force=force, agent_day=agent_day, ops=ops)
    page = ledger.page(offset=offset, limit=limit, rule=rule, column=column, action=action, q=q)
    return {"success": True, "summary": summary, **page}


def audit_csv(content, filename, session_id, file_url, scope="clean", agent_day=None, ops=None) -> str:
    ledger, _ = build_audit(content, filename, session_id, file_url, scope, agent_day=agent_day, ops=ops)
    return ledger.to_csv()


def remove_duplicates(content: bytes, filename: str, session_id: str, file_url: str) -> dict:
    """Drop the repeated rows (identical on every original column; the first copy stays) from the working table, keep the
    result as the session's working table, and forget the stored audit so the next one shows the removal."""
    from storage import cache_layer
    from storage import working_table
    from data_cleaning.cleaning import rule_based_clean
    from ingestion.file_reader import read_tabular_file

    hit = working_table.get(session_id, file_url)
    if hit is not None:
        base = hit.cleaned_df
    else:
        raw = read_tabular_file(content, filename)
        base, _ = cache_layer.cached_rule_clean(raw, content, rule_based_clean)
    raw_cols = None
    try:
        raw = read_tabular_file(content, filename)
        clean, _ = cache_layer.cached_rule_clean(raw, content, rule_based_clean)
        raw_cols = [c for c in clean.columns if c in base.columns]
    except Exception:  # noqa: BLE001
        raw_cols = list(base.columns)
    dup = base.duplicated(subset=raw_cols, keep="first")
    removed = int(dup.sum())
    if removed:
        new = base[~dup]                                   # index labels are kept: they are how rows are traced
        working_table.put(session_id, file_url, filename, content, new, "duplicates")
    al.store_drop((session_id, file_url))
    def _stats(d):
        return {"rows": int(len(d)), "columns": int(len(d.columns)), "nullValues": int(d.isna().sum().sum())}
    after_df = base[~dup] if removed else base
    return {"success": True, "removed": removed, "rows": int(len(base) - removed),
            "before": _stats(base), "after": _stats(after_df),
            "message": (f"Removed {removed:,} repeated row{'s' if removed != 1 else ''}; the first copy of each stays. "
                        "The table without them is used for your questions.") if removed else "There were no repeated rows to remove."}
