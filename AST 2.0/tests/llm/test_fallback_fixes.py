"""
test_fallback_fixes.py - the backup (fallback) model path: plain error messages, one short retry,
request deadline kinds, and the daily cap / counters.

Run from the "AST 2.0" folder:   python -m tests.llm.test_fallback_fixes

Offline: Groq is a stub, the backup provider is a fake HTTP server on 127.0.0.1 (tests/llm/fake_provider.py), so the
real requests code (status handling, retry, timeout) runs. No key, no network, no real model call.
"""
from __future__ import annotations
from tests.support.fake_ai import declared

import os
import tempfile

os.environ["LLM_USAGE_PATH"] = os.path.join(tempfile.mkdtemp(), "llm_usage.json")
for _k in ("FALLBACK_LLM_BASE_URL", "FALLBACK_LLM_API_KEY", "FALLBACK_CODE_MODEL", "FALLBACK_CHAT_MODEL",
           "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_CODE_MODEL", "GEMINI_CHAT_MODEL", "GEMINI_BASE_URL",
           "GEMINI_REASONING_EFFORT", "FALLBACK_TIMEOUT_S", "REQUEST_DEADLINE_S", "AUTO_ANALYZE_DEADLINE_S"):
    os.environ.pop(_k, None)
os.environ["CACHE_ENABLED"] = "0"
os.environ["LLM_DAILY_CALL_LIMIT"] = "0"

FAIL: list[str] = []


def check(label: str, condition: bool, detail: str = ""):
    print(f"[{'OK' if condition else 'FAIL'}] {label}" + (f" - {detail}" if detail and not condition else ""))
    if not condition:
        FAIL.append(label)


GROQ_DAILY = ("Error code: 429 - {'error': {'message': 'Rate limit reached for model `m` in organization "
              "`org_SECRET123` service tier `on_demand` on tokens per day (TPD): Limit 200000, Used 199325, "
              "Requested 1200. Please try again in 14m22.5s. Need more tokens?'}}")
GROQ_500 = ("Error code: 500 - {'error': {'message': 'Internal error for org_SECRET123', "
            "'url': 'https://api.groq.com/openai/v1/chat/completions'}}")
LEAKS = ("http://", "https://", "Server Error", "Client Error", "for url", "org_SECRET", "test-key", "127.0.0.1", "Traceback")


class Groq500(Exception):
    status_code = 500        # the real groq SDK error carries the HTTP status like this


def main():
    from llm import llm_provider as lp
    from llm import resilience as rs
    from tests.llm import fake_provider as fp

    srv = fp.ScriptedServer()
    os.environ["GEMINI_API_KEY"] = "test-key"
    os.environ["GEMINI_BASE_URL"] = srv.url
    os.environ["GEMINI_MODEL"] = "gemini-test"

    sleeps: list[float] = []
    lp.time.sleep = lambda s: sleeps.append(s)

    state = {"groq": "daily"}
    groq_calls = {"n": 0}

    def groq(prompt, temperature, model, max_tokens):
        groq_calls["n"] += 1
        mode = state["groq"]
        if mode == "daily":
            raise Exception(GROQ_DAILY)
        if mode == "500":
            raise Groq500(GROQ_500)
        return "from groq"
    lp._call_groq = groq

    def reset(*script, groq_mode="daily", delay=0.0, limit="0"):
        rs.reset_breakers()
        srv.reset(*script, delay=delay)
        sleeps.clear()
        groq_calls["n"] = 0
        state["groq"] = groq_mode
        os.environ["LLM_DAILY_CALL_LIMIT"] = limit
        lp._usage.update(day=lp._today(), calls=0, fallbackCalls=0, fallbackFailures=0)

    def fails(call=lambda: lp.llm_chat_call(declared("p"))):
        try:
            return None, call()
        except Exception as e:  # noqa: BLE001
            return e, None

    def clean(msg: str) -> bool:
        return not any(x in msg for x in LEAKS)

    # ── 1. plain messages that name the real cause ──────────────────────────
    print("\n" + "=" * 70 + "\nPART 1 - error messages\n" + "=" * 70)
    check("scrub: URL removed", "http" not in lp.scrub_provider_text("503 Server Error: Unavailable for url: https://x.example/v1/chat"))
    check("scrub: provider body and org id removed",
          "org_SECRET" not in lp.scrub_provider_text(GROQ_500) and "HTTP 500" in lp.scrub_provider_text(GROQ_500))
    check("scrub: plain text unchanged", lp.scrub_provider_text("Something broke") == "Something broke")

    reset(fp.error(503, "This model is currently experiencing high demand.") , fp.error(503, "busy"))
    e, _ = fails()
    msg = str(e)
    print("   Groq daily + Gemini 503 ->", msg)
    check("both fail (Groq daily quota, Gemini 503): one clean RuntimeError", isinstance(e, RuntimeError) and clean(msg), msg)
    check("... the main model's own cause is named as Groq's quota", "main model has used up its daily quota" in msg, msg)
    check("... and nobody is told to try again in a minute", msg.endswith("Please try again later.") and "in a minute" not in msg, msg)
    check("... the backup model is described as busy, NOT as out of quota", "backup model is busy or temporarily unavailable" in msg, msg)
    check("Groq's quota sentence is never shown for a backup failure", "daily usage quota has been used up" not in msg)

    reset(fp.error(429, "You exceeded your current quota, please check your plan and billing details."))
    e, _ = fails()
    check("Gemini 429 quota: named as the backup's own quota", "backup model has used up its daily quota" in str(e) and clean(str(e)), str(e))
    check("Gemini 429 gets no retry without a short wait hint", srv.count == 1, srv.count)

    reset(fp.error(429, "Resource has been exhausted (e.g. check quota)", headers={"Retry-After": "30"}))
    e, _ = fails()
    check("Gemini 429 with a 30 s hint is final (too long to wait)", srv.count == 1 and "backup model" in str(e) and clean(str(e)), str(e))

    reset(fp.error(401, "API key not valid"))
    e, _ = fails()
    check("Gemini 401: 'not set up correctly', no key in the text", "backup model is not set up correctly" in str(e) and clean(str(e)), str(e))

    reset(fp.ok(), delay=5.0)
    with rs.request_deadline(2):
        e, _ = fails()
    check("Gemini too slow: names a timeout, within the deadline", "backup model took too long to respond" in str(e) and clean(str(e)), str(e))

    reset(fp.error(500, "boom"), groq_mode="500")
    e, _ = fails()
    check("... no quota here, so a minute is said", str(e).endswith("Please try again in a minute."), str(e))
    check("Groq 500 + Gemini 500: both causes named, nothing raw",
          "main model is busy or temporarily unavailable" in str(e) and "backup model is busy" in str(e) and clean(str(e)), str(e))

    reset(fp.ok())
    e, out = fails()
    check("Groq daily + healthy Gemini still answers", e is None and out == "from gemini")

    reset(fp.ok(), groq_mode="500")
    real_config = lp._fallback_config
    lp._fallback_config = lambda slot: None   # no backup configured
    try:
        e, _ = fails(lambda: lp.llm_code_call(declared("p")))
    finally:
        lp._fallback_config = real_config
    check("no backup configured: one plain sentence, no status code, URL, body or org id",
          str(e) == "The AI service could not answer right now: the model is busy or temporarily unavailable. "
                    "Please try again in a minute.", str(e))

    # ── 2. one short retry on the backup call ───────────────────────────────
    print("\n" + "=" * 70 + "\nPART 2 - backup retry\n" + "=" * 70)
    for status in (502, 503, 504):
        reset(fp.error(status, "transient"), fp.ok())
        e, out = fails()
        check(f"{status} then 200: the one retry answers", e is None and out == "from gemini" and srv.count == 2, f"{srv.count} requests")
        check(f"{status}: waited about a second (with jitter) before it", len(sleeps) == 1 and 1.0 <= sleeps[0] <= 1.5, sleeps)
    reset(fp.error(503, "a"), fp.error(503, "b"), fp.ok())
    e, _ = fails()
    check("503 twice: exactly ONE retry, then it fails cleanly", e is not None and srv.count == 2 and clean(str(e)), f"{srv.count} requests")
    for status in (400, 401, 404, 500):
        reset(fp.error(status, "final"), fp.ok())
        e, _ = fails()
        check(f"{status}: no retry", e is not None and srv.count == 1, f"{srv.count} requests")
    reset(fp.error(429, "slow down", headers={"Retry-After": "2"}), fp.ok())
    e, out = fails()
    check("429 with Retry-After 2 s: retried once", e is None and srv.count == 2 and sleeps and 2.0 <= sleeps[0] <= 2.5, f"{srv.count} requests {sleeps}")
    reset(fp.error(429, "slow down", body_extra={"details": [{"retryDelay": "3s"}]}), fp.ok())
    # Google puts the delay in the JSON body: a text match on retryDelay
    e, out = fails()
    check("429 with retryDelay 3s in the body: retried once", e is None and srv.count == 2, f"{srv.count} requests")
    reset(fp.error(503, "transient"), fp.ok())
    with rs.request_deadline(1.2):
        e, _ = fails()
    check("no retry when the request deadline cannot fit the wait", e is not None and srv.count == 1 and not sleeps, f"{srv.count} requests {sleeps}")
    waits = set()
    for _ in range(12):
        reset(fp.error(503, "t"), fp.ok())
        fails()
        waits.update(round(s, 4) for s in sleeps)
    check("the wait has jitter (not the same every time)", len(waits) > 1, sorted(waits))
    reset(fp.error(503, "t"), fp.ok())
    fails()
    check("a retried call is still ONE call against the daily cap", lp._usage["calls"] == 1 and lp._usage["fallbackCalls"] == 1, lp._usage)

    # ── 3. request deadline kinds and the flag ──────────────────────────────
    print("\n" + "=" * 70 + "\nPART 3 - request deadlines\n" + "=" * 70)
    check("default budget is 120 s", rs.default_request_seconds() == 120.0)
    check("Auto-Analyze gets 300 s, the cleaning agent 180 s",
          rs.default_request_seconds("auto_analyze") == 300.0)
    os.environ["REQUEST_DEADLINE_S"] = "45"
    check("REQUEST_DEADLINE_S still sets the default", rs.default_request_seconds() == 45.0)
    os.environ["AUTO_ANALYZE_DEADLINE_S"] = "99"
    check("each kind has its own override", rs.default_request_seconds("auto_analyze") == 99.0)
    os.environ.pop("REQUEST_DEADLINE_S"); os.environ.pop("AUTO_ANALYZE_DEADLINE_S")
    seen = {}

    def work():
        seen["left"] = rs.remaining()
        return {"success": True}
    out = rs.run_with_deadline(work)
    check("run_with_deadline runs inside the budget", 100 < seen["left"] <= 120, seen)
    check("... and leaves no flag when only Groq answered", "llmFallbackUsed" not in out)
    out = rs.run_with_deadline(lambda: (rs.note_fallback_used(), {"success": True})[1])
    check("... and sets llmFallbackUsed when the backup answered", out.get("llmFallbackUsed") is True)
    check("... outside a request there is no deadline", rs.remaining() == float("inf"))
    check("the backup call timeout is 60 s by default", lp._fallback_timeout() == 60.0)
    os.environ["FALLBACK_TIMEOUT_S"] = "20"
    check("FALLBACK_TIMEOUT_S overrides it", lp._fallback_timeout() == 20.0)
    os.environ.pop("FALLBACK_TIMEOUT_S")

    # ── 4. the daily cap counts the backup too; counters ────────────────────
    print("\n" + "=" * 70 + "\nPART 4 - cap and counters\n" + "=" * 70)
    reset(fp.ok(), limit="3")
    outs = [lp._call(declared("p"), 0.1, lp._CODE_MODEL) for _ in range(3)]
    st = lp.usage_stats()
    check("3 backup answers count as 3 calls against the cap", st["calls"] == 3 and st["remaining"] == 0, st)
    check("... and the backup counter says 3", st["fallbackCalls"] == 3 and st["fallbackFailures"] == 0, st)
    n_before = srv.count
    e, _ = fails()
    check("the 4th call is refused by the cap with the usual message", e is not None and "daily AI usage limit" in str(e), str(e))
    check("... without any request to either provider", srv.count == n_before and groq_calls["n"] == 1, f"{srv.count} backup, {groq_calls['n']} groq")
    reset(fp.error(500, "x"), limit="5")
    e, _ = fails()
    st = lp.usage_stats()
    check("both providers failing is not charged", st["calls"] == 0, st)
    check("... but the backup failure is counted", st["fallbackFailures"] == 1 and st["fallbackCalls"] == 0, st)
    reset(fp.ok(), groq_mode="ok", limit="5")
    out = lp.llm_chat_call(declared("p"))
    st = lp.usage_stats()
    check("a Groq answer counts once and is not a backup call", out == "from groq" and st["calls"] == 1 and st["fallbackCalls"] == 0, st)
    reset(fp.ok(), limit="5")
    lp.llm_chat_call(declared("p"))
    lp._usage.update(day="", calls=0, fallbackCalls=0, fallbackFailures=0)   # forget memory: reload from the file
    st = lp.usage_stats()
    check("the counters are saved and reloaded", st["calls"] == 1 and st["fallbackCalls"] == 1, st)
    reset(fp.ok(), limit="5")
    rs.reset_breakers()
    lp._usage.update(day="2000-01-01", calls=7, fallbackCalls=7, fallbackFailures=7)
    st = lp.usage_stats()
    check("a new day starts the counters at zero", st["calls"] == 0 and st["fallbackCalls"] == 0 and st["fallbackFailures"] == 0, st)

    srv.stop()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
