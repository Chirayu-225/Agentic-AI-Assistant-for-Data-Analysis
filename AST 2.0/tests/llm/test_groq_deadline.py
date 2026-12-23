"""
test_groq_deadline.py - the main provider's client never keeps a request past its deadline.

The real Groq client talks to a local server that hangs or fails, so its own retry behaviour is what is measured.
Run from the "AST 2.0" folder:   python -m tests.llm.test_groq_deadline     (no key, no network)
"""
from tests.support.fake_ai import declared
import os
import tempfile
import time

os.environ["LLM_USAGE_PATH"] = os.path.join(tempfile.mkdtemp(), "llm_usage.json")
for _k in ("GEMINI_API_KEY", "FALLBACK_LLM_API_KEY", "FALLBACK_LLM_BASE_URL"):
    os.environ.pop(_k, None)
os.environ["CACHE_ENABLED"] = "0"
os.environ["GROQ_API_KEY"] = "test-key"

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    from tests.llm import fake_provider as fp
    srv = fp.ScriptedServer()
    os.environ["GROQ_BASE_URL"] = srv.url
    from llm import llm_provider as lp
    from llm import resilience as rs
    lp._client = None

    def ask(seconds=None):
        rs.reset_breakers()
        started = time.monotonic()
        try:
            if seconds is None:
                out = lp.llm_chat_call(declared("p"))
            else:
                with rs.request_deadline(seconds):
                    out = lp.llm_chat_call(declared("p"))
        except Exception as e:  # noqa: BLE001
            out = e
        return out, time.monotonic() - started

    srv.reset(fp.ok("hello"))
    out, _ = ask(30)
    check("the real client reaches the local server", out == "hello", repr(out))
    check("the client's own hidden retries are off", lp._get_client().max_retries == 0, lp._get_client().max_retries)

    srv.reset(fp.ok("late"), delay=20)
    out, took = ask(3)
    check("a server that hangs: the request ends at its 3 s deadline", isinstance(out, Exception) and took < 4.5, f"{took:.1f} s")
    check("... after one request, not three", srv.count == 1, srv.count)
    check("... with a plain message", "took too long" in str(out) and "Timeout" not in str(out), str(out))
    srv._wake.set(); srv._wake.clear()

    srv.reset(fp.error(503, "busy"), fp.ok("second try"))
    out, took = ask(30)
    check("a short outage is still retried", out == "second try" and srv.count == 2, f"{out!r} {srv.count}")

    srv.reset(fp.error(503, "busy"))
    out, took = ask(30)
    check("at most two retries", isinstance(out, Exception) and srv.count == 3, srv.count)

    srv.reset(fp.error(503, "busy"), fp.ok("too late"))
    out, took = ask(1.2)
    check("no retry is started when the time left cannot fit it", isinstance(out, Exception) and srv.count == 1 and took < 1.5,
          f"{srv.count} requests, {took:.1f} s")

    for status in (400, 401, 404):
        srv.reset(fp.error(status, "final"), fp.ok())
        ask(30)
        check(f"{status} is final: no retry", srv.count == 1, srv.count)

    srv.stop()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
