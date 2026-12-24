"""The three audit routes end to end through FastAPI: auth, bad input, the trail, the CSV and the duplicate choice.
Skips (exit 0) when fastapi is not installed. Run: python -m tests.api.test_api_audit_routes"""
import os, sys, tempfile

try:
    from tests.support import signed
except Exception:
    print("[SKIP] fastapi not installed")
    sys.exit(0)

TMP = tempfile.mkdtemp(prefix="api_audit_test_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(TMP, "audit.jsonl")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
for k in ("RATE_LIMIT_ENABLED", "RATE_LIMIT_MULTIPLIER", "CACHE_ENABLED"):
    os.environ.pop(k, None)

import api
from storage import datasets
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

H = {"x-service-secret": "s3cret-for-tests"}
rows = ["order_id,customer,amount,state"]
for i in range(60):
    rows.append(f"ORD-{i:04d},C{i % 7},{10 + i},{'CA' if i % 2 else 'NY'}")
rows.append(rows[6])  # one exact copy of an earlier row
raw = ("\n".join(rows) + "\n").encode()

c = signed.client(api)
url = datasets.save(c.user_id, raw, "t.csv", "upload")
body = {"fileUrl": url, "filename": "t.csv"}

for path in ("/clean/audit", "/clean/audit/csv", "/clean/duplicates"):
    r = c.post(path, json=body)
    check(f"{path}: no secret -> rejected", r.status_code in (401, 403), r.status_code)

r = c.post("/clean/audit", json={**body, "fileUrl": "https://evil.example/x.csv"}, headers=H)
check("remote url refused", r.status_code == 200 and r.json().get("success") is False)

r = c.post("/clean/audit", json=body, headers=H)
j = r.json()
check("audit ok", r.status_code == 200 and j.get("success") is True, str(j)[:200])
check("audit has summary + entries", "summary" in j and isinstance(j.get("entries"), list))
# Answer 14 of docs/design/cleaning-engine.md: a copy is never removed alone, also when its order_id repeats.
check("the cleaner keeps the copy, and the trail names both rows",
      j.get("summary", {}).get("totals", {}).get("rowsRemoved") == 0 and (j.get("summary", {}).get("duplicates") or {}).get("extra") == 1, str(j.get("summary", {}).get("totals")))
check("nothing unexplained", j.get("summary", {}).get("unexplained", {}).get("count") == 0)
check("no traceback or path in response", "Traceback" not in r.text and "C:\\" not in r.text)

r = c.post("/clean/audit/csv", json=body, headers=H)
check("csv ok", r.status_code == 200 and "text/csv" in r.headers.get("content-type", ""))

r = c.post("/clean/duplicates", json=body, headers=H)
j = r.json()
check("duplicates endpoint ok", r.status_code == 200 and j.get("success") is True, str(j)[:200])
check("the person can remove it: one row goes, the other 60 stay", j.get("removed") == 1 and j.get("rows") == 60, str(j))
j = c.post("/clean/duplicates", json=body, headers=H).json()
check("... and then there is nothing left to choose", j.get("removed") == 0 and j.get("rows") == 60, str(j))


r = c.post("/clean/scale", json=body)
check("/clean/scale: no secret -> rejected", r.status_code in (401, 403), r.status_code)
r = c.post("/clean/scale", json={**body, "columns": ["amount"]}, headers=H)
check("/clean/scale ok, nothing to change on ordinary data", r.status_code == 200 and r.json().get("success") is True
      and r.json().get("changed") == 0, r.text[:200])

print("\nFAILED: " + ", ".join(FAIL) if FAIL else "\nAll checks passed.")
sys.exit(1 if FAIL else 0)
