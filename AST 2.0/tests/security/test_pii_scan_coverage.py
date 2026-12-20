"""
test_pii_scan_coverage.py - personal-data reporting across all three features:
Spreadsheet Analysis (scan_dataframe), Document Intelligence (scan_text via /rag/index) and
Join Datasets (/pii/scan), plus the UUID false positive.

Offline: no LLM, no embedding model, no vector store.
Run: python -m tests.security.test_pii_scan_coverage
"""
import os, sys, tempfile, uuid

os.environ["LOCAL_UPLOAD_DIR"] = tempfile.mkdtemp(prefix="pii_cov_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="pii_cov_audit_"), "audit.jsonl")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ.pop("PII_USE_NER", None)

import pandas as pd
from security import pii_redaction as pr

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

CARD = "4111 1111 1111 1111"
MOBILE = "98765 43210"
AADHAAR = "23456789012"[:11]
AADHAAR = AADHAAR + str(pr.verhoeff_check_digit(AADHAAR))
EMAIL = "ravi.kumar@example.com"
PAN = "ABCPE1234F"
UUIDS = [str(uuid.UUID(int=i * 0x1234567890ABCDEF1234567890AB + 7)) for i in range(1, 40)]
UUIDS += ["12345678-1234-5678-1234-567812345678", "98765432-1098-7654-3210-987654321098"]


# ---- UUID false positive -------------------------------------------------------------
for u in UUIDS:
    red, counts = pr.redact_pii(u)
    if counts or red != u:
        check(f"uuid left alone: {u}", False, f"{counts} -> {red}"); break
else:
    check("no UUID is flagged or changed (incl. all-digit ones)", True)
red, counts = pr.redact_pii(f"id {UUIDS[-1]} call {MOBILE} card {CARD}")
check("real mobile + card still caught next to a uuid",
      counts.get("INDIAN_MOBILE") == 1 and counts.get("CREDIT_CARD") == 1 and UUIDS[-1] in red, (counts, red))
check("upper-case uuid left alone", pr.redact_pii(UUIDS[-1].upper())[1] == {})
check("phone-like text that is NOT a uuid still caught", pr.redact_pii("+1 415-555-0132")[1].get("PHONE") == 1)

df = pd.DataFrame({"ref": UUIDS[:40], "phone": [MOBILE] * 40, "amount": range(40)})
rep = pr.scan_dataframe(df)
cols = {c["column"]: c for c in rep["flaggedColumns"]}
check("scan_dataframe: uuid column not flagged", "ref" not in cols, cols.get("ref"))
check("scan_dataframe: phone column still high", cols.get("phone", {}).get("severity") == "high", cols)


# ---- scan_text (documents) -----------------------------------------------------------------
pii_part = (f"Contact {EMAIL} or {MOBILE}. Card on file {CARD}. Aadhaar {AADHAAR}, PAN {PAN}. "
            f"Ticket {UUIDS[-1]}. Second email priya@example.org. ")
chunks = [pii_part, "Plain filler text. " * 20, "More filler text. " * 20]
doc = "".join(chunks)
r = pr.scan_text(doc, chunks)
cats = r["categories"]
check("document: categories found", {"EMAIL", "INDIAN_MOBILE", "CREDIT_CARD", "AADHAAR", "PAN"} <= set(cats), cats)
check("document: uuid not reported", r["totalFound"] == sum(c["count"] for c in cats.values()) and "PHONE" not in cats, cats)
check("document: two emails counted", cats["EMAIL"]["count"] == 2, cats["EMAIL"])
check("document: risk high (card/ID numbers present)", r["risk"] == "high", r["risk"])
check("document: masked examples", cats["EMAIL"]["examples"][0] == "r•••@example.com"
      and cats["CREDIT_CARD"]["examples"] == ["•••• 1111"]
      and cats["INDIAN_MOBILE"]["examples"] == ["•••• 10"], cats)
blob = repr(r)
check("document: no full value anywhere in the report",
      all(v not in blob for v in (EMAIL, MOBILE, CARD, AADHAAR, PAN, "98765", "priya@")), blob[:300])
check("document: sections counted", r["sectionsWithPii"] == 1 and r["sectionCount"] == 3, (r["sectionsWithPii"], r["sectionCount"]))
check("document: names-not-detected note", r["namesDetected"] is False and r["summary"].endswith(
      "Names of people are not detected, only emails, phone numbers and similar values."), r["summary"])

clean = pr.scan_text("Quarterly revenue grew 12% to 4,500,000. Order 7234567890.5 shipped. " + UUIDS[0])
check("document: clean text -> risk none", clean["risk"] == "none" and clean["totalFound"] == 0, clean)
med = pr.scan_text(f"write to {EMAIL}")
check("document: one email -> medium", med["risk"] == "medium", med["risk"])
many = pr.scan_text(" ".join(f"user{i}@example.com" for i in range(12)))
check("document: >=10 values -> high, repeated masks shown once", many["risk"] == "high"
      and many["categories"]["EMAIL"]["examples"] == ["u\u2022\u2022\u2022@example.com"], many)
check("document: plural wording", "12 email addresses" in many["summary"], many["summary"])

os.environ["PII_DOC_SCAN_MAX_CHARS"] = "1000"
big = pr.scan_text("x" * 5000 + EMAIL)
check("document: scan is bounded and says so", big["truncated"] and big["totalFound"] == 0
      and big["scannedChars"] == 1000 and "first 1,000" in big["summary"], big)
os.environ.pop("PII_DOC_SCAN_MAX_CHARS")
check("mask_value never returns the input", all(pr.mask_value(l, v) != v for l, v in
      [("EMAIL", EMAIL), ("PAN", PAN), ("SSN", "123-45-6789"), ("PHONE", "415-555-0132"), ("AADHAAR", AADHAAR)]))


# ---- RAG indexing returns the report ----------------------------------------------------------
from rag import rag_engine
calls = {}
rag_engine.parse_document = lambda b, f: doc
rag_engine.embed_chunks = lambda ch: [[0.0]] * len(ch)
rag_engine.build_collection = lambda doc_id, ch, emb: calls.setdefault("stored", len(ch))
meta = rag_engine.index_document(b"ignored", "policy.txt", namespace="s1")
check("rag index: piiReport attached", meta.get("piiReport", {}).get("kind") == "document"
      and meta["piiReport"]["risk"] == "high", meta.get("piiReport"))
check("rag index: report uses the real chunks", meta["piiReport"]["sectionCount"] == meta["chunk_count"], meta["piiReport"])
real_scan = pr.scan_text
pr.scan_text = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
meta = rag_engine.index_document(b"ignored too", "policy.txt", namespace="s1")
pr.scan_text = real_scan
check("rag index: a scan failure never breaks indexing", meta.get("doc_id") and meta.get("piiReport") is None, meta)


# ---- Join Datasets: get_pii_scan + /pii/scan ---------------------------------------------------
from analysis import profile_service
from storage import local_store
csv = pd.DataFrame({"customer_name": ["A B", "C D"], "email": [EMAIL, "priya@example.org"],
                    "ref": UUIDS[:2], "total": [1, 2]}).to_csv(index=False).encode()
out = profile_service.get_pii_scan(csv, "customers.csv")
flag = {c["column"] for c in out["piiReport"]["flaggedColumns"]}
check("get_pii_scan: flags name + email, not uuid", out["success"] and {"customer_name", "email"} <= flag and "ref" not in flag, out)
check("get_pii_scan: unreadable file -> friendly error", profile_service.get_pii_scan(b"\x00\x01PK", "x.xlsx")["success"] is False)
from ingestion import file_reader
old = file_reader.LARGE_FILE_THRESHOLD_BYTES
file_reader.LARGE_FILE_THRESHOLD_BYTES = 10
profile_service.PII_SCAN_MAX_ROWS = 1
out = profile_service.get_pii_scan(csv, "customers.csv")
file_reader.LARGE_FILE_THRESHOLD_BYTES = old
check("get_pii_scan: large CSV read as a bounded sample", out["success"] and out["sampledRows"] == 1, out)
profile_service.PII_SCAN_MAX_ROWS = 20000

import api
api.SERVICE_SECRET = "s3cret-for-tests"
from fastapi.testclient import TestClient
c = TestClient(api.app)
H = {"X-Service-Secret": "s3cret-for-tests"}
url = local_store.save_bytes(csv)
r = c.post("/pii/scan", json={"fileUrl": url, "filename": "customers.csv", "sessionId": "t"}, headers=H)
body = r.json()
check("endpoint: report returned", r.status_code == 200 and body.get("success")
      and body["piiReport"]["risk"] == "high", body)
check("endpoint: no raw value in the response", EMAIL not in r.text and "priya@" not in r.text and "A B" not in r.text, r.text[:300])
check("endpoint: needs the service secret",
      c.post("/pii/scan", json={"fileUrl": url, "filename": "customers.csv"}).status_code in (401, 403))
r = c.post("/pii/scan", json={"fileUrl": "local://does-not-exist", "filename": "x.csv"}, headers=H).json()
check("endpoint: missing file -> success false", r.get("success") is False, r)
# every tab's report is audited, with its source
r = c.post("/profile", json={"fileUrl": url, "filename": "customers.csv"}, headers=H).json()
check("profile endpoint still returns its piiReport", r.get("success") and r["piiReport"]["risk"] == "high", r.get("error"))
api.index_document = lambda content, filename, sid: {"success": True, "doc_id": "d1", "chunk_count": 1,
                                                     "piiReport": pr.scan_text(doc, [doc])}
r = c.post("/rag/index", json={"fileUrl": url, "filename": "policy.txt", "sessionId": "t"}, headers=H).json()
check("rag endpoint passes the document report through", r.get("piiReport", {}).get("kind") == "document", r)
import json
events = [json.loads(line) for line in open(os.environ["AUDIT_LOG_PATH"], encoding="utf-8") if line.strip()]
scans = [e for e in events if e.get("event") == "pii_scan"]
check("audit: pii_scan for join, spreadsheet and document",
      {e.get("source") for e in scans} >= {"join", "spreadsheet", "document"}, scans)
check("audit: document event has a count, table events a column count",
      all(("found" in e) if e["source"] == "document" else ("flagged" in e) for e in scans), scans)
log = open(os.environ["AUDIT_LOG_PATH"], encoding="utf-8").read()
check("audit: pii_scan recorded without values",
      all(v not in log for v in (EMAIL, "priya@", MOBILE, CARD, PAN, AADHAAR)))

print("\n" + ("ALL CHECKS PASSED" if not FAIL else f"{len(FAIL)} FAILED: {FAIL}"))
sys.exit(1 if FAIL else 0)
