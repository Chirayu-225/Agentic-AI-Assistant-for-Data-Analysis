"""
test_frontend_timeouts.py - the web app must not give up on a model-backed route before the Python service's own
request budget for it runs out; otherwise the user sees a generic client abort instead of the plain message.

Run from the "AST 2.0" folder:   python -m tests.llm.test_frontend_timeouts
"""
import os
import re

from llm import resilience as rs

HERE = os.path.dirname(os.path.abspath(__file__))
TS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS", "lib", "pythonClient.ts"))

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    if not os.path.exists(TS):
        print("SKIP - the web app is not next to the Python service in this checkout")
        return
    src = open(TS, encoding="utf-8").read()

    def num(name):
        m = re.search(rf"const {name}\s*=\s*([\d_]+)", src)
        return int(m.group(1).replace("_", "")) if m else None

    # Route -> (frontend timeout constant used by that route, backend budget kind)
    routes = {
        "/analyze": ("MODEL_TIMEOUT_MS", "default"),
        "/rag/query": ("MODEL_TIMEOUT_MS", "default"),
        "/rag/insights": ("MODEL_TIMEOUT_MS", "default"),
        "/auto-analyze/follow-up": ("MODEL_TIMEOUT_MS", "default"),
        "/auto-analyze/chart": ("MODEL_TIMEOUT_MS", "default"),
        "/multi-table/query": ("MODEL_TIMEOUT_MS", "default"),
    }
    for route, (const, kind) in routes.items():
        front = num(const)
        back = rs.default_request_seconds(kind) * 1000
        check(f"{route}: frontend waits longer than the {kind} backend budget ({back/1000:.0f} s)",
              front is not None and back < front <= back + 30_000, f"{const}={front}")

    # Each route really passes (directly or through a named constant) one of those timeouts.
    for route in routes:
        m = re.search(rf'callPythonService<\w+>\(who, "{re.escape(route)}",\s*req,\s*(\w+)\)', src)
        check(f"{route}: call passes an explicit timeout", bool(m), "no timeout argument")

    # Indexing makes no model call, so it has its own limit (rag/index_deadline.py).
    from rag.index_deadline import INDEX_DEADLINE_S

    src = open(os.path.join(os.path.dirname(TS), "indexProgress.ts"), encoding="utf-8").read()     # read by num() below
    front, back = num("INDEX_GIVE_UP_MS"), INDEX_DEADLINE_S * 1000
    check(f"indexing: the page keeps asking for longer than the indexing limit ({back/1000:.0f} s)",
          front is not None and back < front <= back + 30_000, f"INDEX_GIVE_UP_MS={front}")
    from security.rate_limiter import POLICIES
    poll_ms, (limit, window) = num("POLL_MS"), POLICIES["poll"][0]
    check("indexing: asking at the page's pace stays well inside the rate limit", window * 1000 / poll_ms <= limit / 2 + 1, (poll_ms, limit))

    # Auto-Analyze and the Data Quality Agent are jobs too: no request waits for them.
    check("no request waits for a long job", not re.search(r'"/(auto-analyze|clean/agent)"', open(TS, encoding="utf-8").read()))
    src = open(os.path.join(os.path.dirname(TS), "jobProgress.ts"), encoding="utf-8").read()
    front, back = num("JOB_GIVE_UP_MS"), max(rs.default_request_seconds(k) for k in ("auto_analyze", "cleaning_agent")) * 1000
    check(f"a long job: the page keeps asking for longer than its limit ({back/1000:.0f} s)", back < front <= back + 60_000, front)
    check("indexing and both long jobs followed at once stay inside the rate limit", window * 1000 / poll_ms + 2 * window * 1000 / num("JOB_POLL_MS") <= limit, limit)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
