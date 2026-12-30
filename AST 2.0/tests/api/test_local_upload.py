"""
test_local_upload.py — POST /upload + local:// ids: the no-Vercel-Blob path.
Covers auth, streaming a large file, content-addressing, size cap, empty files,
path-traversal ids, files that are kept for good, the check for unrecorded files, and that every endpoint family can read a local file.

Run: python -m tests.api.test_local_upload
"""
import io, os, shutil, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

TMP = tempfile.mkdtemp(prefix="upload_test_")
os.environ["AUDIT_LOG_DISABLED"] = "1"
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
for k in ("RATE_LIMIT_ENABLED", "RATE_LIMIT_MULTIPLIER", "CACHE_ENABLED", "MAX_UPLOAD_MB"):
    os.environ.pop(k, None)

from tests.support import signed
import api
from storage import cache_layer
from storage import local_store

# api.py loads the developer's real .env with override=True on import, which
# would replace the test secret set above. Pin it back so the test always
# authenticates with its own secret, whatever is in .env.
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
api.SERVICE_SECRET = "s3cret-for-tests"

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

H = {"x-service-secret": "s3cret-for-tests", "x-filename": "sales.csv"}
CSV = b"region,units,price\nNorth,10,2.5\nSouth,20,3.5\nEast,30,4.5\n"

def main():
    try:
        signed.reset_limits(); cache_layer.clear_all()
        c = signed.client(api); me = c.user_id

        print("=" * 70); print("PART 1 — auth, basic round trip, content addressing"); print("=" * 70)
        r = c.post("/upload", content=CSV)
        check("upload without secret -> 401", r.status_code == 401)
        r = c.post("/upload", content=CSV, headers={**H, "x-service-secret": "wrong"})
        check("upload with wrong secret -> 401", r.status_code == 401)

        r = c.post("/upload", content=CSV, headers=H)
        j = r.json()
        check("upload succeeds", r.status_code == 200 and j.get("success") is True, r.text)
        url = j.get("url", "")
        check("returns a local:// id", url.startswith("local://") and len(url) == len("local://") + 32, url)
        check("reports the byte count", j.get("bytes") == len(CSV))
        r2 = c.post("/upload", content=CSV, headers=H)
        check("same bytes -> same id (content addressed)", r2.json().get("url") == url)
        r3 = c.post("/upload", content=CSV + b"West,5,1.0\n", headers=H)
        check("different bytes -> different id", r3.json().get("url") != url)

        def send_again(until):
            while time.monotonic() < until:
                w = local_store.UploadWriter(me)
                w.write(CSV)
                w.finish()
        end = time.monotonic() + 3
        with ThreadPoolExecutor(6) as pool:
            senders, reads = [pool.submit(send_again, end) for _ in range(4)], [0, 0]
            while time.monotonic() < end:
                reads[local_store.load(url, me) == CSV] += 1
            [s.result() for s in senders]
        check("a file can be read while the same one is uploaded again and again", reads[0] == 0 and reads[1] > 50, f"missed {reads[0]} of {sum(reads)}")

        # The check above meets the moment without a file only now and then. These two say why there is none.
        stored = os.path.join(local_store.upload_dir(me), url[len("local://"):] + ".bin")
        def once_more():
            w = local_store.UploadWriter(me); w.write(CSV); w.finish()
            return os.stat(stored).st_ino
        first = os.stat(stored).st_ino
        if os.name == "nt":             # elsewhere a rename over it is atomic, so the file may be another one
            check("a whole file is not replaced by the same upload", once_more() == first)
        with open(stored, "wb") as f:
            f.write(b"?" * len(CSV))
        damaged = local_store.load(url, me)
        once_more()
        check("a damaged file of the same size is replaced", damaged is None and local_store.load(url, me) == CSV)
        check("no unfinished file is left", not [n for n in os.listdir(local_store.upload_dir(me)) if n.endswith(".part")])

        print("\n" + "=" * 70); print("PART 2 — every endpoint family can read a local file"); print("=" * 70)
        r = c.post("/profile", json={"fileUrl": url, "filename": "sales.csv"}, headers=H)
        j = r.json()
        check("/profile reads the uploaded file", j.get("success") and j.get("totalRows") == 3, r.text[:200])
        r = c.post("/clean", json={"fileUrl": url, "filename": "sales.csv"}, headers=H)
        check("/clean reads the uploaded file", r.json().get("success") is True, r.text[:200])
        r = c.post("/multi-table/query", json={"datasets": [{"alias": "s", "fileUrl": url, "filename": "sales.csv"}],
                                              "query": "x"}, headers=H)
        check("multi-table fetch path accepts local ids (no 'fetch' error)",
              "Could not fetch" not in r.text and "no longer available" not in r.text, r.text[:200])

        print("\n" + "=" * 70); print("PART 3 — large file streams through"); print("=" * 70)
        big = b"id,v\n" + b"".join(b"%d,%d\n" % (i, i * 2) for i in range(2_500_000))  # ~ 30 MB
        t0 = time.perf_counter()
        r = c.post("/upload", content=big, headers=H)
        dt = time.perf_counter() - t0
        check(f"{len(big)/1e6:.0f} MB upload accepted ({dt:.1f}s)", r.status_code == 200 and r.json().get("bytes") == len(big), r.text[:200])
        bigurl = r.json().get("url", "")
        check("stored bytes are byte-identical", local_store.load(bigurl, me) == big)

        print("\n" + "=" * 70); print("PART 4 — limits and failure modes"); print("=" * 70)
        before = set(os.listdir(local_store.upload_dir(me)))
        os.environ["MAX_UPLOAD_MB"] = "0.0005"          # ~524 bytes
        r = c.post("/upload", content=b"x" * 5000, headers=H)
        check("over the cap -> 413", r.status_code == 413, str(r.status_code))
        after = set(os.listdir(local_store.upload_dir(me)))
        check("a rejected upload leaves no partial file behind", after == before, str(after - before))
        del os.environ["MAX_UPLOAD_MB"]

        r = c.post("/upload", content=CSV[:20], headers={**H, "x-file-size": str(len(CSV))})
        check("truncated upload (fewer bytes than the declared size) -> 400",
              r.status_code == 400 and "incomplete" in r.text, r.text[:120])
        r = c.post("/upload", content=CSV, headers={**H, "x-file-size": str(len(CSV))})
        check("matching declared size is accepted", r.status_code == 200, r.text[:120])
        r = c.post("/upload", content=b"", headers=H)
        check("empty upload -> 400", r.status_code == 400, str(r.status_code))
        check("empty upload leaves no partial file", not [f for f in os.listdir(local_store.upload_dir(me)) if f.endswith(".part")])

        print("\n" + "=" * 70); print("PART 5 — ids cannot escape the upload folder"); print("=" * 70)
        for bad in ("local://../../etc/passwd", "local://..%2f..%2fsecret", "local://" + "g" * 32,
                    "local://" + "a" * 31, "local://" + "a" * 33, "local://", "local://a/b"):
            r = c.post("/profile", json={"fileUrl": bad, "filename": "a.csv"}, headers=H)
            check(f"malformed id rejected: {bad[:34]}", r.json().get("success") is False and "no longer available" in r.text, r.text[:120])
        r = c.post("/profile", json={"fileUrl": "local://" + "0" * 32, "filename": "a.csv"}, headers=H)
        check("unknown but well-formed id -> clear 're-upload' message", "upload it again" in r.text, r.text[:120])
        check("load() returns None for traversal ids", local_store.load("local://../../etc/passwd", me) is None)

        print("\n" + "=" * 70); print("PART 6 — nothing expires; files nobody recorded are removed"); print("=" * 70)
        from auth import accounts
        from storage.space import personal
        from storage import database, datasets
        folder = local_store.upload_dir(me)
        p = os.path.join(folder, url[len("local://"):] + ".bin")
        check("the file lies in the user's own folder", os.path.isfile(p) and os.path.join("users", me, "uploads") in p, p)
        ago = time.time() - 90 * 24 * 3600
        os.utime(p, (ago, ago))
        check("a file from 90 days ago is still there", local_store.load(url, me) == CSV)
        with database.transaction(me) as conn:
            known = conn.execute("SELECT name, bytes, source FROM datasets WHERE left(file_sha256, 32) = %s", (url[len("local://"):],)).fetchall()
        check("the upload is recorded once, however often it was sent", known == [("sales.csv", len(CSV), "upload")], str(known))

        def put(where, name, age):
            os.makedirs(where, exist_ok=True)
            path = os.path.join(where, name)
            with open(path, "wb") as f:
                f.write(b"x")
            os.utime(path, (time.time() - age,) * 2)
            return path
        orphan, half, fresh = put(folder, "a" * 32 + ".bin", 7200), put(folder, "up_x.part", 7200), put(folder, "b" * 32 + ".bin", 5)
        stranger = put(local_store.upload_dir(personal("00000000-0000-0000-0000-0000000000ff")), "c" * 32 + ".bin", 7200)
        removed = datasets.sweep(accounts.is_known)
        check("an unrecorded file and an unfinished upload are removed", removed == 2 and not os.path.exists(orphan) and not os.path.exists(half), str(removed))
        check("a recorded file is kept, and one that is only just arriving", os.path.exists(p) and os.path.exists(fresh))
        check("a folder this database does not know is left alone", os.path.exists(stranger))
        real = datasets.record
        datasets.record = lambda *a: (_ for _ in ()).throw(database.DatabaseUnavailable())
        r = c.post("/upload", content=CSV + b"x,1,2\n", headers=H)
        datasets.record = real
        check("an upload that cannot be recorded says so, and gives no address", r.status_code == 503 and r.json().get("error") == database.UNAVAILABLE, r.text)

        print("\n" + "=" * 70); print("PART 7 — Excel round trip"); print("=" * 70)
        import pandas as pd
        buf = io.BytesIO(); pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}).to_excel(buf, index=False)
        r = c.post("/upload", content=buf.getvalue(), headers={**H, "x-filename": "t.xlsx"})
        r = c.post("/profile", json={"fileUrl": r.json()["url"], "filename": "t.xlsx"}, headers=H)
        check("xlsx uploaded and profiled", r.json().get("success") and r.json().get("totalRows") == 3, r.text[:200])
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

    print()
    if FAIL:
        print(f"DONE — {len(FAIL)} FAILURE(S): {FAIL}"); sys.exit(1)
    print("DONE — all checks passed.")

if __name__ == "__main__":
    main()
