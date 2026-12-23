"""
calls.py - one call of an AI program outside of this app, from its right to its audit entry (docs/design/mcp-a2a.md, sections 6 and 7).

    answer(caller, tool, right, work)      {"success": True, ...} or {"success": False, "error": a sentence}

Who calls was looked up before (auth/outside_tokens.py), and the call was counted. Then: the token has the right, the role allows it, the work
is done, leaving.may_leave() looks at the result, its lines are counted, and it is noted in the audit trail. Only when that note was accepted
does the result go out: data leaves the app here, so nothing leaves without a trace.
"""
from __future__ import annotations

from audit import audit_log
from auth import outside_tokens
from outside import leaving

MOST_ROWS_A_DAY = 5_000
NO_RIGHT = "This access token does not allow that. Make one with that right on the Account page of the app."
VIEWER = "You are a viewer in this workspace, so nothing can be calculated in it for you. Ask an owner for the editor role."
ENOUGH = f"Your AI programs have taken their {MOST_ROWS_A_DAY:,} lines for today. It starts again at 00:00 UTC (05:30 IST)."
NOT_NOTED = "This could not be written to the audit log, so nothing was given. Try again in a moment."


def _allowed(caller: outside_tokens.Caller, right: str) -> None:
    if right not in caller.rights:
        raise leaving.NotGiven(NO_RIGHT, "right")
    if right == outside_tokens.COMPUTE and not caller.space.may_change:
        raise leaving.NotGiven(VIEWER, "role")


def answer(caller: outside_tokens.Caller, tool: str, right: str, work) -> dict:
    """work() gives a result with what it contains (leaving.says)."""
    about = {"tool": tool, "token_id": caller.token_id, "program": caller.name}
    try:
        _allowed(caller, right)
        out = leaving.may_leave(caller.space, work())
        counted = outside_tokens.count(caller, out.rows, MOST_ROWS_A_DAY)
        if counted == "gone":
            raise outside_tokens.NotAccepted()
        if counted != "done":
            raise leaving.NotGiven(ENOUGH, "rows")
        if not audit_log.record_now("outside_call", rows=out.rows, masked=out.masked, kinds=out.kinds, **about):
            raise leaving.NotGiven(NOT_NOTED, "audit")
        return {"success": True, **out.body}
    except leaving.NotGiven as e:
        if str(e) == leaving.UNREADABLE and outside_tokens.count(caller, 0, MOST_ROWS_A_DAY) == "gone":        # removed from the workspace meanwhile
            raise outside_tokens.NotAccepted() from None
        audit_log.record("outside_call_refused", reason=e.reason, **about)
        return {"success": False, "error": str(e)}
    except outside_tokens.NotAccepted:
        raise
    except Exception:                               # the app answers with a plain sentence; that somebody asked is noted all the same
        audit_log.record("outside_call_refused", reason="error", **about)
        raise
