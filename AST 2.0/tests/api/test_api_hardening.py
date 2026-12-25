"""
test_api_hardening.py — the real FastAPI app, driven through TestClient with
uploaded-file loading stubbed: shared-secret auth (+audit), X-Request-ID,
per-user 429 + Retry-After, per-user backstop, result caching, piiReport in
/profile, /admin/stats, that remote URLs are refused (SSRF), and that the
audit log never contains file contents.

Run: python -m tests.api.test_api_hardening
"""
import json, os, shutil, sys, tempfile

TMP = tempfile.mkdtemp(prefix="api_test_")
LOG = os.path.join(TMP, "audit.jsonl")
os.environ["AUDIT_LOG_PATH"] = LOG
os.environ.pop("AUDIT_LOG_DISABLED", None)
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
for k in ("RATE_LIMIT_ENABLED", "RATE_LIMIT_MULTIPLIER", "CACHE_ENABLED"):
    os.environ.pop(k, None)

from tests.support import signed
import api
from audit import audit_log
from storage import cache_layer

# api.py loads the developer's real .env with override=True on import, which
# would replace the test secret set above. Pin it back so the test always
# authenticates with its own secret, whatever is in .env.
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

CSV = (b"customer_name,email,city,amount\n"
       b"Asha Rao,asha.secret@example.com,Pune,120\n"
       b"Vikram Shah,vikram@example.org,Delhi,300\n"
       b"Neha Iyer,neha@example.in,Pune,99\n")
fetches = {"n": 0}
def fake_load(url, owner):
    # Stands in for local_store.load: files uploaded via POST /upload are
    # referenced as local://<id>. "dead" simulates an expired upload.
    fetches["n"] += 1
    return None if "dead" in url else CSV
api.local_store.load = fake_load
remote_calls = {"n": 0}
def must_not_fetch(*a, **k):
    remote_calls["n"] += 1
    raise AssertionError("the API must never download a remote URL")
api.requests.get = must_not_fetch

H = {"x-service-secret": "s3cret-for-tests"}
def log_records():
    return signed.audit_entries()

def main():
    # Guarded: on Windows the sandbox uses "spawn", which re-imports this file in
    # each worker; without the guard the whole test would re-run inside the worker.
    try:
        audit_log.reset_for_tests(); signed.reset_limits(); cache_layer.clear_all()
        c = signed.client(api, admin=True)

        print("=" * 70); print("PART 1 — auth and request ids"); print("=" * 70)
        r = c.get("/health")
        check("/health needs no secret", r.status_code == 200)
        r = c.post("/profile", json={"fileUrl": "local://x1", "filename": "a.csv"})
        check("missing secret -> 401", r.status_code == 401)
        r = c.post("/profile", json={"fileUrl": "local://x1", "filename": "a.csv"}, headers={"x-service-secret": "wrong"})
        check("wrong secret -> 401", r.status_code == 401)
        check("401 responses still carry X-Request-ID", bool(r.headers.get("x-request-id")))
        ev = [x["event"] for x in log_records()]
        check("auth failures are audited", ev.count("auth_failure") == 2, str(ev))
        check("the audit log never contains the secret or the wrong guess",
              "s3cret-for-tests" not in signed.audit_text() and '"wrong"' not in signed.audit_text())

        print("\n" + "=" * 70); print("PART 2 — /profile: PII report, caching"); print("=" * 70)
        body = {"fileUrl": "local://file-1", "filename": "customers.csv"}
        r1 = c.post("/profile", json=body, headers=H)
        j = r1.json()
        check("profile succeeds", r1.status_code == 200 and j.get("success"), str(j)[:200])
        pr = j.get("piiReport") or {}
        cols = {f["column"] for f in pr.get("flaggedColumns", [])}
        check("piiReport flags name and email", {"customer_name", "email"} <= cols, str(cols))
        check("piiReport does not flag city/amount", not ({"city", "amount"} & cols))
        check("request id is returned", bool(r1.headers.get("x-request-id")))
        r2 = c.post("/profile", json=body, headers=H)
        check("second identical request returns the same answer", r2.json() == j)
        check("result cache recorded a hit", cache_layer.stats()["result"]["hits"] >= 1)
        r3 = c.post("/profile", json={**body, "filename": "renamed.csv"}, headers=H)
        check("a different filename is not served a stale echo", r3.json().get("filename", "renamed.csv") == "renamed.csv")
        d = c.post("/profile", json={"fileUrl": "local://dead", "filename": "d.csv"}, headers=H).json()
        check("an expired upload gives a clean error, not a 500", d.get("success") is False and "no longer available" in d.get("error", ""))

        print("\n" + "=" * 70); print("PART 2b — remote URLs are refused (SSRF)"); print("=" * 70)
        for url in ("https://example.com/a.csv", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
            d = c.post("/profile", json={"fileUrl": url, "filename": "a.csv"}, headers=H).json()
            check(f"refuses {url}", d.get("success") is False and "uploaded through this app" in d.get("error", ""), str(d)[:120])
        check("no remote download was ever attempted", remote_calls["n"] == 0)
        check("refusals are audited", any(x["event"] == "blocked_remote_url" for x in log_records()))

        print("\n" + "=" * 70); print("PART 2c — a question, a name and a list have an upper size"); print("=" * 70)
        file = {"fileUrl": "local://x1", "filename": "a.csv"}
        loaded = fetches["n"]
        for path, sent in (("/analyze", {**file, "query": "a" * 5001}), ("/profile", {**file, "filename": "a" * 1001}), ("/profile", {**file, "fileUrl": "a" * 2001}),
                           ("/rag/query", {"docId": "d", "filename": "a.pdf", "query": "a" * 5001}),
                           ("/multi-table/query", {"datasets": [{**file, "alias": "a"}] * 51, "query": "q"}),
                           ("/auto-analyze/follow-up", {**file, "question": "q", "insights": [{"finding": "f", "action": "a"}] * 101})):
            r = c.post(path, json=sent, headers=H)
            check(f"{path} refuses what is too long ({max(sent, key=lambda k: len(sent[k]))})", r.status_code == 422, f"{r.status_code} {r.text[:200]}")
        check("and no file was loaded for them", fetches["n"] == loaded)
        import pathlib, re
        shown = re.search(r"LONGEST_QUESTION = (\d+)", (pathlib.Path(api.__file__).parent.parent / "AST NextJS" / "lib" / "limits.ts").read_text(encoding="utf-8"))
        check("the pages stop at the same length", api.AnalyzeRequest(**file, query="a" * int(shown[1])) and int(shown[1]) == 5000)

        print("\n" + "=" * 70); print("PART 3 — rate limiting (real 429s)"); print("=" * 70)
        signed.reset_limits()
        codes = [c.post("/clean", json={"fileUrl": "local://rl", "filename": "a.csv"}, headers=H).status_code for _ in range(32)]
        check("light policy: first 30/min pass, then 429", codes[:30].count(200) == 30 and 429 in codes[30:], str(codes))
        r = c.post("/clean", json={"fileUrl": "local://rl", "filename": "a.csv"}, headers=H)
        check("429 carries Retry-After", r.status_code == 429 and int(r.headers.get("retry-after", 0)) >= 1)
        check("429 body is a readable error", "Too many requests" in json.dumps(r.json()))
        r = c.post("/clean", json={"fileUrl": "local://other-file", "filename": "a.csv"}, headers=H)
        check("a different caller/file key is unaffected", r.status_code == 200)
        check("rate_limited events are audited", any(x["event"] == "rate_limited" for x in log_records()))

        # The heavy endpoint is stubbed: the real pipeline can take many seconds
        # per request (especially where the sandbox starts workers with "spawn",
        # as on Windows), which would let the minute end in the middle of this check.
        signed.reset_limits()
        real_auto = api.run_auto_analyze
        api.run_auto_analyze = lambda content, filename, session_id: {"success": True}
        try:
            codes = [c.post("/auto-analyze", json={"fileUrl": "local://h", "filename": "a.csv"},
                            headers=H).status_code for _ in range(6)]
        finally:
            api.run_auto_analyze = real_auto
        check("heavy endpoint: 429 after 4 per minute per user", codes[:4] == [200] * 4 and codes[4:] == [429, 429], str(codes))

        signed.reset_limits()
        codes = [c.get("/admin/stats", headers=H).status_code for _ in range(305)]
        check("the backstop per user trips at 300/min", codes[299] == 200 and codes[-1] == 429, f"{codes[298:302]}")
        signed.reset_limits()
        check("/health is exempt from the limit", all(c.get("/health").status_code == 200 for _ in range(310)))

        print("\n" + "=" * 70); print("PART 4 — /admin/stats and audit privacy"); print("=" * 70)
        signed.reset_limits()
        check("/admin/stats requires the secret", c.get("/admin/stats").status_code == 401)
        s = c.get("/admin/stats", headers=H).json()
        check("stats has cache / rateLimiter / audit sections", {"cache", "rateLimiter", "audit"} <= set(s))
        check("stats reports sandbox memory cap and LLM usage", "sandboxMemoryCap" in s and "calls" in s.get("llmUsage", {}))
        check("audit chain verifies as intact after all of the above", s["audit"]["chain"]["ok"], str(s["audit"]["chain"]))
        check("event counts include request and rate_limited",
              s["audit"]["eventCounts"].get("request", 0) > 0 and s["audit"]["eventCounts"].get("rate_limited", 0) > 0)
        raw = signed.audit_text()
        for secret in ("asha.secret@example.com", "Asha Rao", "vikram@example.org", "local://file-1"):
            check(f"audit log never contains {secret!r}", secret not in raw)
        check("requests carry method/path/status/duration",
              any(x["event"] == "request" and x.get("path") == "/profile" and x.get("status") == 200 and "duration_ms" in x for x in log_records()))
    finally:
        audit_log.reset_for_tests(); shutil.rmtree(TMP, ignore_errors=True)

    print("\n" + "=" * 70)
    if FAIL:
        print(f"DONE — {len(FAIL)} FAILURE(S): {FAIL}"); sys.exit(1)
    print("DONE — all checks passed.")



if __name__ == "__main__":
    main()
