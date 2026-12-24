"""
activity.py - "My activity": the signed-in user's own audit entries, each as one plain sentence.

Only entries with a sentence here are listed. The rest (the web app asking who is signed in, lists being loaded) is recorded all
the same. Error texts and code excerpts are never shown, only the file name, and only while it has not been erased. The search
looks at exactly what the page shows, in the latest SEARCHED entries.
"""
from __future__ import annotations

import math

from audit import audit_store

PAGE = 25
SEARCHED = 20_000
_SOURCES = {"google_drive": "Google Drive", "mysql": "MySQL", "postgres": "PostgreSQL"}
_PROVIDERS = {"google": "Google", "github": "GitHub"}


def _n(count, one: str, many: str = "") -> str:
    count = int(count or 0)
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def _size(count) -> str:
    count = int(count or 0)
    return _n(count, "byte") if count < 1024 else f"{count / 1024:,.0f} KB" if count < 1024 ** 2 else f"{count / 1024 ** 2:,.1f} MB"


def _calculation(b: dict) -> str:
    return {"ok": "Ran a calculation", "timeout": "A calculation took too long and was stopped",
            "memory": "A calculation needed too much memory and was stopped"}.get(b.get("outcome"), "A calculation did not work")


def _imported(b: dict) -> str:
    what = _n(b["rows"], "row") if "rows" in b else _n(b.get("files") or 1, "file")
    return f"Imported {what} from {_SOURCES.get(b.get('source'), 'another place')}"


_OUTSIDE = {"list_data": "asked for the list of files", "describe_dataset": "asked for the columns of a file", "list_answers": "asked for the list of saved answers",
            "get_answer": "asked for a saved answer", "calculate": "asked for a calculation", "search_document": "searched in a document"}
_SENT = {"question": "the question", "columns": "column names", "values": "values from the table", "results": "calculated results", "document": "text of the document", "metrics": "definitions of saved metrics", "note": "notes of the team"}


def _sent(b: dict) -> str:
    kinds = [_SENT[k] for k in b.get("kinds") or [] if k in _SENT] or ["text"]
    what = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1]
    return f"Sent to the AI{' (backup provider)' if b.get('provider') == 'backup' else ''}: {what}"


SENTENCES = {
    "sign_in": lambda b: f"Signed in with {_PROVIDERS.get(b.get('provider'), 'your account')}",
    "sign_out": lambda b: "Signed out on every device" if b.get("everywhere") else "Signed out",
    "upload": lambda b: f"Added a file, {_size(b.get('bytes'))}",
    "upload_incomplete": lambda b: "A file did not arrive completely and was not kept",
    "connect_import": _imported,
    "connect_failed": lambda b: f"An import from {_SOURCES.get(b.get('source'), 'another place')} did not work",
    "pii_scan": lambda b: f"Checked for personal data. Level: {b.get('risk') or 'unknown'}",
    "pii_redacted": lambda b: f"Hid {_n(sum((b.get('counts') or {}).values()), 'piece')} of personal data before text went to the AI",
    "sent_to_ai": _sent,
    "injection_detected": lambda b: "Found text that looks like instructions to the AI, and treated it as data only",
    "sandbox_run": _calculation,
    "sandbox_blocked": lambda b: "A calculation was stopped by the safety rules",
    "plan_verification_disagreement": lambda b: "Held back an answer because two calculations of it disagreed",
    "rate_limited": lambda b: f"Too many requests. Asked to wait {_n(b.get('retry_after'), 'second')}",
    "join_result_export": lambda b: "A join result could not be downloaded" if b.get("kind") == "refused" else "Saved a join result as a dataset" if b.get("kind") == "dataset" else "Downloaded a join result",
    "dataset_renamed": lambda b: "Renamed a dataset",
    "cleaning_went_back": lambda b: f"Went back to version {b.get('version') or 1} of a dataset",
    "cleaning_help_asked": lambda b: "Asked the AI for help with the cleaning of a dataset",
    "cleaning_decided": lambda b: f"Decided about the cleaning of a dataset: {_n(b.get('decisions'), 'choice')}",
    "dataset_opened": lambda b: f"Opened a dataset, version {b.get('version') or 1}",
    "document_opened": lambda b: "Opened a document",
    "dataset_deleted": lambda b: "Deleted a dataset",
    "document_deleted": lambda b: "Deleted a document",
    "answer_deleted": lambda b: "Deleted a saved answer",
    "result_deleted": lambda b: "Deleted a saved report or join result",
    "privacy_changed": lambda b: f"Changed the privacy level to {({'standard': 'Standard', 'strict': 'Strict', 'no_ai': 'No AI'}).get(b.get('kind'), 'another one')}",
    "outside_changed": lambda b: {"off": "Switched AI programs outside of this app off", "figures": "Allowed figures for AI programs outside of this app",
                                  "figures_and_text": "Allowed figures and text of documents for AI programs outside of this app"}.get(b.get("kind"), "Changed what AI programs outside of this app get"),
    "outside_call": lambda b: f"An AI program {_OUTSIDE.get(b.get('tool'), 'asked for something')}. {_n(b.get('rows'), 'line')} {'was' if b.get('rows') == 1 else 'were'} sent",
    "outside_call_refused": lambda b: f"An AI program {_OUTSIDE.get(b.get('tool'), 'asked for something')}. It got nothing",
    "outside_token_made": lambda b: "An AI program got access",
    "outside_token_ended": lambda b: "An AI program lost its access",
    "column_marked": lambda b: "Marked a column as private" if b.get("kind") == "private" else "Marked a column as not private",
    "ai_allowed": lambda b: f"Allowed the AI for a {b.get('kind') or 'file'} with a lot of personal data",
    "limit_changed": lambda b: "An administrator set your limit of AI calls " + (f"to {b['call_limit']:,} a day" if isinstance(b.get("call_limit"), int) else "back to the usual one"),
    "account_paused": lambda b: "An administrator paused your account",
    "account_resumed": lambda b: "An administrator resumed your account",
    "administered": lambda b: {"limit": "Changed somebody's limit of AI calls, as administrator", "pause": "Paused an account, as administrator",
                               "resume": "Resumed an account, as administrator"}.get(b.get("kind"), "Changed an account, as administrator"),
    "feed_made": lambda b: "Made a regular table",
    "feed_data": lambda b: "Gave a regular table a file that is held for now" if b.get("kind") == "held" else "Gave a regular table newer data",
    "feed_changed": lambda b: "Changed a regular table",
    "feed_deleted": lambda b: "Deleted a regular table",
    "metric_made": lambda b: "Defined a metric",
    "metric_changed": lambda b: "Changed a metric",
    "kpi_made": lambda b: "Started to watch a figure",
    "kpi_changed": lambda b: "Changed the target or the rules of a watched figure",
    "kpi_deleted": lambda b: "Stopped watching a figure",
    "dashboard_made": lambda b: "Made a dashboard",
    "dashboard_changed": lambda b: "Changed a dashboard",
    "dashboard_deleted": lambda b: "Deleted a dashboard",
    "memory_added": lambda b: "Saved a " + (b.get("kind") if b.get("kind") in ("word", "rule", "note") else "text") + " for the workspace to remember",
    "memory_changed": lambda b: "Switched a remembered entry on or off",
    "memory_deleted": lambda b: "Deleted a remembered entry",
    "brief_made": lambda b: "Made a draft of the weekly brief",
    "brief_written": lambda b: "Let the AI write the summary of a weekly brief",
    "investigated": lambda b: "Asked why or how a metric changed",
    "explanation_saved": lambda b: "Saved why a metric changed",
    "brief_changed": lambda b: "Changed the text of a weekly brief",
    "brief_decided": lambda b: "Approved a weekly brief" if b.get("kind") == "approved" else "Rejected a weekly brief",
    "brief_deleted": lambda b: "Deleted a weekly brief",
    "brief_schedule": lambda b: "Switched on the weekly brief" if b.get("kind") == "on" else "Switched off the weekly brief",
    "daily_sheet_set": lambda b: "Switched on the daily sheet of a regular table" if b.get("kind") == "on" else "Switched off the daily sheet of a regular table",
    "daily_sheet": lambda b: {"new": "The daily sheet brought newer data", "held": "The daily sheet is held for now", "same": "The daily sheet had not changed"}.get(b.get("kind"), "The daily sheet could not be read"),
    "alert_handled": lambda b: {"seen": "Marked an alert as seen", "closed": "Closed an alert"}.get(b.get("kind"), "Opened an alert again"),
    "metric_deleted": lambda b: "Deleted a metric",
    "team_created": lambda b: "Created a team",
    "team_renamed": lambda b: "Renamed a team",
    "team_deleted": lambda b: "Deleted a team",
    "team_left": lambda b: "Left a team",
    "member_invited": lambda b: f"Invited somebody to a team as {b.get('role') or 'a member'}",
    "invitation_withdrawn": lambda b: "Withdrew an invitation to a team",
    "invitation_answered": lambda b: "Joined a team" if b.get("accepted") else "Declined an invitation to a team",
    "member_role_changed": lambda b: f"Changed the role of somebody in a team to {b.get('role') or 'another one'}",
    "member_removed": lambda b: "Removed somebody from a team",
}
REQUESTS = {
    "/analyze": "Asked a question about a dataset",
    "/auto-analyze": "Ran Auto-Analyze",
    "/auto-analyze/start": "Started Auto-Analyze",
    "/auto-analyze/follow-up": "Asked a follow-up question",
    "/auto-analyze/chart": "Asked for another chart",
    "/multi-table/query": "Asked a question across several datasets",
    "/metrics/from-words": "Described a metric in words",
    "/metrics/suggestions": "Asked for suggestions for metrics",
    "/jobs/cancel": "Cancelled Auto-Analyze",
    "/clean/fill": "Filled missing values",
    "/clean/scale": "Divided values by 1000",
    "/clean/duplicates": "Removed repeated rows",
    "/clean/audit/csv": "Downloaded the list of cleaning changes",
    "/rag/index": "Indexed a document",
    "/rag/index/start": "Started indexing a document",
    "/rag/index/cancel": "Cancelled indexing a document",
    "/rag/query": "Asked a question about a document",
    "/rag/insights": "Asked for the key insights of a document",
}
# Entries of before, from routes that are gone.
GONE = {
    "/clean/agent": "Ran the Data Quality Agent",
    "/clean/agent/start": "Started the Data Quality Agent",
}
KINDS = [*SENTENCES, *("request POST " + path for path in {**REQUESTS, **GONE})]


def sentence(body: dict) -> str:
    if body["event"] != "request":
        return SENTENCES[body["event"]](body)
    return (REQUESTS.get(body["path"]) or GONE[body["path"]]) + (". It was refused" if (body.get("status") or 200) >= 400 else "")


def _item(at, body: dict, detail, erased: bool) -> dict:
    text, program = sentence(body), (detail or {}).get("program")
    if program:                                 # the name its owner gave it, while it has not been erased
        text = text.replace("An AI program", str(program), 1)
    return {"at": at.isoformat(timespec="seconds"), "text": text, "file": str((detail or {}).get("filename") or ""), "erased": erased}


def page(person, search: str = "", number: int = 1) -> dict:
    wanted = " ".join(search.lower().split())
    if wanted:
        rows, _ = audit_store.mine(person, KINDS, SEARCHED)
        found = [i for i in (_item(*r) for r in rows) if wanted in f"{i['text']} {i['file']}".lower()]
        items, total = found[(number - 1) * PAGE:number * PAGE], len(found)
    else:
        rows, total = audit_store.mine(person, KINDS, PAGE, (number - 1) * PAGE)
        items = [_item(*r) for r in rows]
    return {"items": items, "total": total, "page": number, "pages": max(math.ceil(total / PAGE), 1)}
