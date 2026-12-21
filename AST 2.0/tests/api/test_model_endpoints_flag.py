"""
test_model_endpoints_flag.py - every model-backed endpoint runs inside a request deadline and reports
llmFallbackUsed when the backup model answered; /health says whether a backup is configured; /admin/stats counts
backup calls.

Run from the "AST 2.0" folder:   python -m tests.api.test_model_endpoints_flag

The services behind the endpoints are stubs, so no model is called and no key is needed.
"""
import os
import tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="api_flag_"), "audit.jsonl")
os.environ["LLM_USAGE_PATH"] = os.path.join(tempfile.mkdtemp(prefix="api_flag_"), "llm_usage.json")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ["RATE_LIMIT_ENABLED"] = "0"
os.environ.pop("CACHE_ENABLED", None)

from tests.support import signed
import api
from llm import llm_provider as lp
from llm import resilience as rs

# api.py loads the developer's .env with override=True: pin the test secret back, and make sure no real
# backup key from that file can make anything here reach a provider.
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"
for _k in ("GEMINI_API_KEY", "FALLBACK_LLM_API_KEY", "FALLBACK_LLM_BASE_URL"):
    os.environ.pop(_k, None)
for _k in ("REQUEST_DEADLINE_S", "AUTO_ANALYZE_DEADLINE_S", "CLEANING_AGENT_DEADLINE_S"):
    os.environ.pop(_k, None)

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


H = {"x-service-secret": "s3cret-for-tests"}
CSV = b"a,b\n1,2\n3,4\n"
signed.files(api, lambda url: CSV)
state = {"mode": "primary", "left": None}


def stub(result):
    """A service stand-in: records the time budget it runs in, and plays 'the backup answered' or not."""
    def run(*args, **kwargs):
        state["left"] = rs.remaining()
        if state["mode"] == "fallback":
            rs.note_fallback_used()
        elif state["mode"] == "deadline":
            raise rs.DeadlineExceeded("This request took too long and was stopped. Please try again, or ask a simpler question.")
        elif state["mode"] == "cap":
            raise lp.DailyLimitReached("The daily AI usage limit for this demo has been reached. It resets at 00:00 UTC (05:30 IST).")
        return dict(result)
    return run


# (endpoint, request body, api attribute to stub, stub result, budget: (low, high) seconds)
CASES = [
    ("/auto-analyze", {"fileUrl": "local://x", "filename": "f.csv"}, "run_auto_analyze", {"success": True, "insights": []}, (250, 300)),
    ("/auto-analyze/follow-up", {"fileUrl": "local://x", "filename": "f.csv", "insights": [], "question": "q"},
     "answer_followup", {"success": True, "answer": "a"}, (100, 120)),
    ("/clean/agent", {"fileUrl": "local://x", "filename": "f.csv"}, "run_cleaning_agent", {"success": True, "defects": []}, (150, 180)),
    ("/multi-table/query", {"datasets": [{"alias": "a", "fileUrl": "local://x", "filename": "a.csv"},
                                         {"alias": "b", "fileUrl": "local://y", "filename": "b.csv"}], "query": "q"},
     "run_multi_table_query", {"success": True, "resultData": []}, (100, 120)),
    ("/rag/query", {"docId": "DOC", "filename": "n.txt", "query": "q"}, "answer_question", {"success": True, "answer": "a"}, (100, 120)),
    ("/rag/insights", {"docId": "DOC", "filename": "n.txt"}, "get_insights", {"success": True, "insights": "i"}, (100, 120)),
]


def main():
    c = signed.client(api, admin=True)
    doc = signed.document()         # questions are asked about a document of one's own
    for path, body, attr, result, (lo, hi) in CASES:
        body = {k: doc if v == "DOC" else v for k, v in body.items()}
        setattr(api, attr, stub(result))
        state["mode"] = "primary"
        r = c.post(path, json=body, headers=H).json()
        check(f"{path}: answered by the main model -> no flag", r.get("success") is True and "llmFallbackUsed" not in r, str(r)[:120])
        check(f"{path}: runs inside a time budget of {lo}-{hi} s", state["left"] is not None and lo < state["left"] <= hi, state["left"])
        state["mode"] = "fallback"
        r = c.post(path, json=body, headers=H).json()
        check(f"{path}: answered by the backup -> llmFallbackUsed true", r.get("success") is True and r.get("llmFallbackUsed") is True, str(r)[:120])
        state["mode"] = "deadline"
        r = c.post(path, json=body, headers=H).json()
        check(f"{path}: a spent budget gives a clear message, not 'Something went wrong'",
              r.get("success") is False and "took too long" in str(r.get("error")) and "Reference" not in str(r.get("error")), str(r)[:140])
        state["mode"] = "cap"
        r = c.post(path, json=body, headers=H).json()
        check(f"{path}: the daily cap gives its own message", r.get("success") is False and "daily AI usage limit" in str(r.get("error")), str(r)[:140])

    state["mode"] = "primary"
    h = c.get("/health").json()
    check("/health: says no backup is configured when none is", h.get("fallbackConfigured") is False, h)
    os.environ["GEMINI_API_KEY"] = "test-key"
    h = c.get("/health").json()
    check("/health: says a backup is configured when it is", h.get("fallbackConfigured") is True, h)
    check("/health: still lists the models", set(h.get("models", {})) == {"code", "chat"}, h)
    os.environ.pop("GEMINI_API_KEY")

    lp._usage.update(day=lp._today(), calls=5, fallbackCalls=2, fallbackFailures=1)
    s = c.get("/admin/stats", headers=H).json()["llmUsage"]
    check("/admin/stats: llmUsage has the backup counters", s.get("fallbackCalls") == 2 and s.get("fallbackFailures") == 1 and s.get("calls") == 5, s)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
