"""
privacy.py - the privacy policy of a workspace at work (docs/design/scale-enterprise.md, section 6).

    with about(space, [open dataset, ...]): ...         a step about datasets that may ask the AI
    with about_document(space, document): ...           ... about a document
    rules_for_the_gate()                                called by the gate at every text: may it go, and to whom. Raises NotSent
    preview(space, open dataset), preview_document()    what the page says before the first step, made from the text that is really sent

Nothing is refused before the AI is really asked, so an answer that needs no AI is still given at every level.
"""
from __future__ import annotations

import contextlib

from llm import gate, llm_provider
from security import sending
from storage import database, datasets, documents, local_store, owner, policy
from storage.space import Space

REFUSED = "The report of this file says that it holds a lot of personal data (high), and this workspace does not send such files to the AI."
ASK_FIRST = ("The report of this file says that it holds a lot of personal data (high). Nothing was sent to the AI yet. Press \"Allow the AI for this file\" "
             "next to the report first.")
NO_ONE = "This could not be done, because it is not clear who asked. Reload the page and try again."


def _personal_data(space: Space, this) -> str:
    """What the report of the original file says. Looked up; made and kept the first time."""
    if this.dataset is None:
        return "high"                           # not one of the listed datasets, so nothing is known about it
    known = policy.personal_data(space, this.dataset.id)
    if known:
        return known
    content = local_store.load(this.url, space)
    if content is None:
        return "high"
    from analysis.profile_service import UNREADABLE_FILE_ERROR, get_pii_scan
    out = get_pii_scan(content, this.filename)
    if not out.get("success"):
        return "none" if out.get("error") == UNREADABLE_FILE_ERROR else "high"         # a file nobody can read is not sent either
    found = out["piiReport"]["risk"]
    policy.note_personal_data(space, this.dataset.id, found)
    return found


def _values(space: Space) -> bool:
    """Whether values may be listed. When the policy cannot be read they are not, and the gate then refuses the text and says why."""
    try:
        return policy.read(space).level == gate.STANDARD
    except Exception as e:
        print(f"[privacy] the policy could not be read: {type(e).__name__}", flush=True)
        return False


def _rules(space: Space, opened: list) -> sending.Rules:
    marks = policy.column_rules(space, [t.dataset.id for t in opened if t.dataset])
    private = {name for of in marks.values() for name, held in of.items() if held}
    # Said to be no personal data: only when that was said for every one of the datasets, whose columns may have the same name.
    public = [{name for name, held in marks.get(str(t.dataset.id) if t.dataset else "", {}).items() if not held} for t in opened]
    return sending.Rules(frozenset(private), frozenset(set.intersection(*public) if public else ()), _values(space),
                         tuple(str(t.dataset.id) if t.dataset else "" for t in opened if _personal_data(space, t) == "high"))


@contextlib.contextmanager
def about(space: Space, opened: list):
    with sending.rules(_rules(space, opened)) as now:
        yield now


@contextlib.contextmanager
def about_document(space: Space, document: documents.Document):
    high = (document.pii_report or {}).get("risk", "high") == "high"
    with sending.rules(sending.Rules(high=(str(document.id),) if high else ())) as now:
        yield now


def rules_for_the_gate() -> gate.Policy:
    """The policy of the open workspace, as it is at this moment. Whatever goes wrong here, nothing is sent."""
    space, now = owner.current(), sending.current()
    if not isinstance(space, Space):
        raise llm_provider.CannotCount(NO_ONE)
    if now is None:
        print("[privacy] refused a text for the AI: it is not known which data it is about", flush=True)
        raise gate.NotSent(gate.UNDECLARED)
    try:
        found = policy.read(space)
    except database.DatabaseUnavailable as e:         # the usual sentence about the database
        raise llm_provider.CannotCount(str(e)) from None
    if found.level != gate.NO_AI and (why := _held(space, found, now.high)):
        raise gate.NotSent(why)
    return gate.Policy(found.level, found.level == gate.STANDARD and (found.backup == "always" or (found.backup == "not_high" and not now.high)))


def why_held(space: Space, high: tuple) -> str:
    """The same for somebody who asks outside of a text for the AI."""
    return _held(space, policy.read(space), high)


def _held(space: Space, found: policy.WorkspacePolicy, high: tuple) -> str:
    """Why a file with a high report is not sent now, or ""."""
    if not high or found.high_risk == "allow":
        return ""
    if found.high_risk == "refuse":
        return REFUSED
    return "" if all(high) and policy.confirmed(space, high) else ASK_FIRST


# ── before the first step ────────────────────────────────────────────────────

def _names(columns: list, most: int = 5) -> str:
    shown = [str(c) for c in columns[:most]] + ([f"{len(columns) - most} more"] if len(columns) > most else [])
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def _state(space: Space, high: tuple) -> dict:
    found = policy.read(space)
    why = gate.TOO_MUCH[gate.NO_AI] if found.level == gate.NO_AI else _held(space, found, high)
    return {"level": found.level, "high": bool(high), "allowed": not why, "why": why, "canAllow": why == ASK_FIRST and all(high) and space.may_change}


def preview(space: Space, this, content: bytes, join: bool = False) -> dict:
    from analysis import analysis_service, multi_table_service
    with about(space, [this]) as now:
        shown = (multi_table_service if join else analysis_service).what_is_sent(content, this.filename, **this.with_table())
        state = _state(space, now.high)
        columns = [{"name": c, "private": c in shown.withheld, "marked": sending.is_private(c), "cleared": sending.is_public(c)} for c in shown.columns]
    if not state["allowed"] and state["level"] == gate.NO_AI:
        return {"success": True, **state, "sentence": "Nothing goes to the AI from this workspace.", "text": "", "columns": columns}
    n = len(shown.columns)
    parts = [f"the {'name and type' if n == 1 else 'names and types'} of {n} column{'' if n == 1 else 's'}"]
    parts += [f"{shown.rows} sample rows"] if shown.rows else []
    parts += [f"the different values of {_names(shown.listed)}"] if shown.listed else []
    parts += [f"the first and last date of {_names(shown.dates)}"] if shown.dates else []
    without = f", without the values of {_names(shown.withheld)}" if shown.withheld else ""
    sentence = f"Goes to the AI with a {'join ' if join else ''}question: your question and {_names(parts, 9)}{without}."
    more = "Also sent: which columns of the datasets could belong together." if join else ("At the level Strict no value from a cell is sent, so Auto-Analyze and the Data Quality Agent are off." if not now.values else
            "Auto-Analyze and the Data Quality Agent also send counts, ranges, frequent values and calculated results.")
    return {"success": True, **state, "sentence": sentence, "more": more, "text": shown.text, "columns": columns}


def preview_document(space: Space, document: documents.Document) -> dict:
    with about_document(space, document) as now:
        state = _state(space, now.high)
    sentence = {gate.STANDARD: "Goes to the AI with a question: your question and up to 5 passages of this document. For key insights: up to 8 passages. "
                               "Emails, phone, card and identity numbers are masked.",
                gate.STRICT: gate.TOO_MUCH[gate.STRICT], gate.NO_AI: "Nothing goes to the AI from this workspace."}[state["level"]]
    return {"success": True, **state, "sentence": sentence, "columns": []}
