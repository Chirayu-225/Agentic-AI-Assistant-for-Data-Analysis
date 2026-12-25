"""
test_utf16_upload.py - a CSV or text file in UTF-16 (Excel: "Unicode text") is read correctly, and a file that is no text
is refused with a reason. Never columns of nonsense.

Run: python -m tests.api.test_utf16_upload
"""
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="utf16_test_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(TMP, "audit.jsonl")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"

from tests.support import signed
import api
from ingestion.file_reader import read_tabular_file
from storage import cache_layer, local_store

os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"
H = {"x-service-secret": "s3cret-for-tests"}
FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


TABLE = "city\tname\tamount\r\nPune\tAsha\t120\r\nZürich\tZoë\t300\r\nदिल्ली\tNeha\t99\r\n"
NAMES = ["city", "name", "amount"]


def main():
    try:
        signed.reset_limits()
        cache_layer.clear_all()
        c = signed.client(api, admin=True)

        def upload(data: bytes, name: str):
            return c.post("/upload", content=data, headers={**H, "x-filename": name})

        for label, data in (("little-endian", b"\xff\xfe" + TABLE.encode("utf-16-le")), ("big-endian", b"\xfe\xff" + TABLE.encode("utf-16-be"))):
            r = upload(data, f"{label}.txt")
            url = r.json().get("url", "")
            check(f"{label}: accepted", r.status_code == 200 and bool(url), r.text[:200])
            p = c.post("/profile", json={"fileUrl": url, "filename": f"{label}.txt"}, headers=H).json()
            got = [s["column"] for s in p.get("schema", [])]
            check(f"{label}: the three columns by their names", got == NAMES, str(p)[:300])
            check(f"{label}: all three rows, letters as written", p.get("totalRows") == 3 and "Zürich" in str(p) and "दिल्ली" in str(p), str(p)[:300])

        for label, data in (("UTF-16 without the mark", TABLE.encode("utf-16-le")), ("a broken UTF-16 file", b"\xff\xfe" + TABLE.encode("utf-16-le") + b"x"),
                            ("UTF-32", TABLE.encode("utf-32")), ("not text at all", b"PK\x03\x04\x14\x00\x00\x00\x08\x00" + bytes(200))):
            r = upload(data, "bad.csv")
            check(f"{label}: refused with a reason", r.status_code == 400 and "not text that can be read" in r.json().get("error", ""), f"{r.status_code} {r.text[:200]}")
        left = [f for _, _, files in os.walk(local_store.data_dir()) for f in files if f.endswith(local_store.PART)]
        check("nothing half-written stays behind", not left, str(left))

        check("a UTF-8 file is stored byte for byte", upload(b"a,b\n1,2\n", "plain.csv").json().get("bytes") == 8)
        check("a file stored before this is read the same way", list(read_tabular_file(b"\xff\xfe" + TABLE.encode("utf-16-le"), "old.csv").columns) == NAMES)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    if FAIL:
        print(f"FAILED: {FAIL}")
        sys.exit(1)
    print("DONE - all passed")


if __name__ == "__main__":
    main()
