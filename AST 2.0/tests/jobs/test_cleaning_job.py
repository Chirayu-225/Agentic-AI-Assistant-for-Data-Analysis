"""
test_cleaning_job.py - the cleaning of large files, by a job in a process of its own (step 8 of docs/design/cleaning-engine.md, section 15).

  * the reader keeps no second copy of the text and still gives what it gave; a line with an odd end is read as before
  * the cards, the list of steps and the table are exactly those of a request with the same file
  * opening the page starts the job, once; a viewer starts none; nobody of another workspace sees anything of it
  * Apply is one version, made with the decisions and the end of the job in one transaction
  * cancelled, out of memory, out of time, killed, the dataset deleted, the cleaning changed meanwhile: no version, no file, no decision
  * a workbook with too many cells is refused with a sentence
  * with AST_TEST_LARGE set to a folder that has 1.csv, 49.csv and 195.csv: the same result in memory and in the process, inside the memory limit

Run from the "AST 2.0" folder:   python -m tests.jobs.test_cleaning_job
"""
import contextlib
import glob
import hashlib
import io
import json
import os
import random
import sys
import tempfile
import threading
import time

from tests.support import fake_ai, signed, signing
from tests.api.test_cleaning_review import FILE, answer, items, send

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""), flush=True)
    if not cond:
        FAIL.append(label)


def big(rows=30_000) -> bytes:
    r = random.Random(8)
    out = ["key,day,city,qty,price,amount,note"]
    for i in range(rows):
        q, p = r.randint(1, 9), r.randint(100, 9999) / 100
        city = r.choice(["Pune", "Delhi", "Mumbai"]) if i % 40 else "pune"
        out.append(f'K{i:06d},{i % 12 + 1:02d}/{i % 11 + 1:02d}/2025,{city},{q},{p:.2f},{q * p * (100 if i % 3000 == 7 else 1):.2f},{"" if i % 3 else chr(34) + "two" + chr(10) + "lines, ok" + chr(34)}')
    return ("\n".join([*out, "Total,,,,,,"]) + "\n").encode()


def in_memory(data, answers=None):
    from data_cleaning import clean_engine, clean_plan, clean_review, clean_versions
    s = clean_review.state_of(data, "t.csv", {}, clean_plan.Known(), None)
    done = clean_engine.clean(data, "t.csv", answers or {})
    return json.loads(json.dumps(clean_review._found(s), ensure_ascii=False)), json.loads(json.dumps(clean_versions.record_of(done, True, answers)._asdict(), ensure_ascii=False)), done.frame()


def in_the_process(path, answers=None, cards=None, **limits):
    from data_cleaning import clean_large
    from storage import versions
    with open(path, "rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    place = os.path.join(tempfile.mkdtemp(prefix="ast_large_"), "w")
    if answers is None:
        return clean_large.run(clean_large.Order(path, "t.csv", sha, {}, ([], []), None), place, lambda: None, **limits)["found"]
    out = clean_large.run(clean_large.Order(path, "t.csv", sha, {}, ([], []), None, answers, cards), place, lambda: None, **limits)
    file = f"{place}.table{clean_large.PART}"
    with open(file, "rb") as fh:
        table = versions._read(fh.read())
    os.remove(file)
    return out, table


def compare(label, data, path):
    import pandas as pd
    from data_cleaning import clean_large
    look, _, _ = in_memory(data)
    there = in_the_process(path)
    there.pop("compared", None)
    check(f"{label}: the cards and steps of the process are those of a request", there == look, [k for k in look if look[k] != there.get(k)])
    chosen = [{**answer(c, c["choices"][0]["key"])} for c in look["waits"]]
    cards = {c["question"]: c for c in look["waits"]}
    if any(c["rule"] == "near_copies" for c in look["waits"]) and any(c["rule"] == "spelling" for c in look["waits"]):
        # two rows that differ only in “pune” and “Pune” are the same once the words are joined: then nothing asks about them, and that is said
        place = os.path.join(tempfile.mkdtemp(prefix="ast_large_"), "w")
        out = clean_large.run(clean_large.Order(path, "t.csv", hashlib.sha256(data).hexdigest(), {}, ([], []), None, chosen, cards), place, lambda: None)
        said = out.get("refused", "")
        check(f"{label}: an answer that the others make pointless is named, and nothing is saved", "Nothing was changed" in said and "except for a letter or two" in said and not os.path.exists(f"{place}.table{clean_large.PART}"), out)
        chosen = [a for a in chosen if cards[a["question"]]["rule"] != "near_copies"]
    _, made, table = in_memory(data, {a["question"]: a["choice"] for a in chosen})
    out, stored = in_the_process(path, chosen, cards)
    check(f"... with all {len(chosen)} answers: the same list of steps with the same effects", out["made"] == made and out["status"] == "verified")
    same = list(stored.columns) == list(table.columns) and all(pd.Series(stored[c].to_numpy()).equals(pd.Series(table[c].to_numpy())) or stored[c].astype(object).where(stored[c].notna(), None).tolist() == table[c].astype(object).where(table[c].notna(), None).tolist() for c in table.columns)
    check(f"... and the same table, {len(table)} rows", same and len(stored) == len(table) == out["rows"])


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    fake_ai.install()
    from data_cleaning import clean_large, clean_read, text_table
    from jobs import worker
    from storage import job_queue, versions
    from storage.space import Space

    print("== the reader ==")
    odd = b'a,b\r\n1,"x\r\ny"\r\n\r\n2,z\rTotal,3'
    got = clean_read.read(odd)
    check("lines that end in three ways, and one inside a cell", got["rows"] == [(2, ["1", "x\ny"]), (5, ["2", "z"]), (6, ["Total", "3"])] and got["blanks"] == [4] and got["flags"][0]["raw"] == "Total,3", got)
    raw = clean_read._Raw("one\ntwo\n\nfour")
    check("each line by its number, and none past the end", [raw(k) for k in range(0, 7)] == ["", "one", "two", "", "four", "", ""], [raw(k) for k in range(0, 7)])
    r = clean_read.read(b"a,b\n" + b"same,1\n" * 50)["rows"]
    check("equal texts are kept once", r[0][1][0] is r[40][1][0])

    print("\n== the same result ==")
    folder = tempfile.mkdtemp(prefix="ast_large_")
    data, path = big(), os.path.join(folder, "big.csv")
    with open(path, "wb") as fh:
        fh.write(data)
    compare(f"{len(data) / 2 ** 20:.1f} MB", data, path)

    print("\n== limits ==")
    for label, limits, words in (("out of memory", {"memory_mb": 150}, clean_large.NO_MEMORY), ("out of time", {"seconds": 0.5}, clean_large.NO_TIME)):
        place = os.path.join(folder, label.replace(" ", "_"), "w")
        try:
            clean_large.run(clean_large.Order(path, "t.csv", hashlib.sha256(data).hexdigest(), {}, ([], []), None), place, lambda: None, **limits)
            said = "it ran"
        except clean_large.Stopped as e:
            said = str(e)
        check(f"{label}: a sentence, and no file", said == words and not os.listdir(os.path.dirname(place)), said)
    out = clean_large.run(clean_large.Order(path, "t.csv", "0" * 64, {}, ([], []), None), os.path.join(folder, "w"), lambda: None)
    check("another file than the recorded one is not used", "changed outside the app" in out.get("refused", ""), out)
    whole = data.rsplit(b"Total", 1)[0]                          # without a row that is set aside
    card = next(c for c in in_memory(whole)[0]["waits"] if c["column"] and c["_after"].get(c["choices"][0]["key"]))
    with open(os.path.join(folder, "whole.csv"), "wb") as fh:
        fh.write(whole)
    said = {}
    for label, after in (("shown", card["_after"]), ("other", {k: "0" * 64 for k in card["_after"]})):
        order = clean_large.Order(os.path.join(folder, "whole.csv"), "t.csv", hashlib.sha256(whole).hexdigest(), {}, ([], []), None, [answer(card, card["choices"][0]["key"])], {card["question"]: {**card, "_after": after}})
        said[label] = clean_large._work(order, os.path.join(folder, label))
    check("a column that would not become what the card showed is not written", said["shown"].get("status") == "verified" and "would not become what was shown" in said["other"].get("stopped", "") and not os.path.exists(os.path.join(folder, f"other.table{clean_large.PART}")), {k: list(v) for k, v in said.items()})
    from data_cleaning import clean_versions, findings
    order = clean_large.Order(path, "t.csv", hashlib.sha256(data).hexdigest(), {}, ([], []), None, [], {})
    real, clean_versions.problem_of = clean_versions.problem_of, lambda cleaned, sha: "It differs."
    out = clean_large._work(order, os.path.join(folder, "d", "w"))
    clean_versions.problem_of = real
    check("a result that the second computation does not give is not written", out == {"stopped": "It differs.", "by_check": True} and not os.path.exists(os.path.join(folder, "d")), out)

    def empty():
        raise MemoryError
    try:
        findings.run("x", empty)
        said = "left out"
    except MemoryError:
        said = ""
    check("a check without memory is not left out in silence", not said, said)
    import openpyxl
    book, there = openpyxl.Workbook(), text_table.MOST_CELLS
    book.active.append(["a", "b"]), book.active.append([1, 2]), book.active.append([3, 4])
    buffer = io.BytesIO()
    book.save(buffer)
    text_table.MOST_CELLS = 5
    try:
        text_table.read(buffer.getvalue(), "t.xlsx")
        said = ""
    except text_table.Unreadable as e:
        said = str(e)
    text_table.MOST_CELLS = there
    check("a workbook with too many cells", "million cells" in said, said)

    print("\n== the page and the job ==")
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    asha = signed.client(api)
    ben, cleo, eve, dora = asha.another("ben"), asha.another("cleo"), asha.another("eve"), asha.another("dora")
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dora="editor")
    maker, looker = ben.within(team), cleo.within(team)
    space = Space(str(team), ben.user_id.person, "editor")

    def put(who, data=FILE, name="stock.csv"):
        with contextlib.redirect_stdout(io.StringIO()):
            url = who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]
        return url, send(who, "POST", "/profile", {"fileUrl": url, "filename": name}).json()["datasetId"]

    url, ds = put(maker)
    path_of = lambda d: f"/datasets/{d}/cleaning"
    small = send(maker, "GET", path_of(ds)).json()                # as a small file
    clean_large.AS_A_JOB = 100

    def work():
        """One turn of a worker."""
        job = job_queue.take(job_queue.LONG)
        with contextlib.redirect_stdout(io.StringIO()):
            worker.do(job)
        return job
    leftovers = lambda: [f for f in glob.glob(os.path.join(os.environ["AST_DATA_DIR"], "**", "w_*"), recursive=True)]
    count = lambda: (one("SELECT count(*) FROM dataset_versions WHERE dataset_id = %s", ds), one("SELECT count(*) FROM cleaning_decisions WHERE dataset_id = %s", ds))

    page = send(looker, "GET", path_of(ds)).json()
    check("a viewer starts no job, and is told", not page["success"] and "nobody looked" in page["error"] and one("SELECT count(*) FROM jobs") == 0, page)
    pages = [send(maker, "GET", path_of(ds)).json() for _ in range(3)]
    check("opening the page starts one job", all(p["success"] and p["working"]["status"] == "waiting" for p in pages) and one("SELECT count(*) FROM jobs WHERE kind = 'clean_file'") == 1, pages[-1])
    check("... and says that nothing works on the queue", pages[-1]["working"]["worker"] is False)
    work()
    page = send(maker, "GET", path_of(ds)).json()
    drop = lambda p: {k: v for k, v in p.items() if k not in ("problem",)}
    check("then it is the page of a small file, to the letter", drop(page) == drop(small), [k for k in small if small[k] != page.get(k)])
    check("the viewer sees it too, and somebody else sees nothing", send(looker, "GET", path_of(ds)).json()["success"] and not send(eve, "GET", path_of(ds)).json()["success"])
    from storage import cleaning_work, owner as acting
    other = Space(str(team), dora.user_id.person, "editor")
    try:
        with acting.acting_for(other):
            cleaning_work.start(other, ds, "a" * 64, [])
        said = "taken"
    except Exception as e:
        said = type(e).__name__
    check("the database takes answers only from who decides about this data", said == "InsufficientPrivilege", said)
    check("a second look needs no job", one("SELECT count(*) FROM jobs WHERE kind = 'clean_file'") == 1)

    chosen = {"answers": [answer(c, c["choices"][0]["key"]) for c in items(page)], "agree": True}
    check("a viewer applies nothing", send(looker, "POST", path_of(ds), chosen).status_code == 403)
    wrong = {**chosen, "answers": [{**chosen["answers"][0], "seen": "0" * 64}]}
    got = send(maker, "POST", path_of(ds), wrong).json()
    check("a card that was another one starts nothing", got.get("changed") and one("SELECT count(*) FROM jobs WHERE kind = 'clean_file'") == 1, got)

    print("\n== a job that does not end well leaves nothing ==")
    before = count()

    def applied():
        got = send(maker, "POST", path_of(ds), chosen).json()
        return got["page"]["working"]["job"] if got.get("success") and got["page"].get("working") else got

    def spoilt(label, during, words="", again=True):
        job = applied()
        real = clean_large.run
        def run(order, place, still, **limits):
            return during(job, real, order, place, still)
        clean_large.run = run
        try:
            work()
        finally:
            clean_large.run = real
        page = send(maker, "GET", path_of(ds)).json()
        check(f"{label}: no version, no decision, no file", count() == before and not leftovers(), (count(), before, leftovers()))
        check("... the cards are there again" + (", and why" if words else ""), page.get("waiting") and words in page.get("problem", "") and (words or not page.get("problem")), {k: page.get(k) for k in ("problem", "error", "working")})

    def cancelled(job, real, order, place, still):
        def asked():
            if os.path.exists(f"{place}.table{clean_large.PART}") or time.monotonic() - began > 1:
                send(maker, "POST", "/jobs/cancel", {"jobId": job})
            still()
        began = time.monotonic()
        return real(order, place, asked)
    spoilt("cancelled while it runs", cancelled)
    spoilt("out of memory", lambda job, real, order, place, still: real(order, place, still, memory_mb=80), clean_large.NO_MEMORY)

    def killed(job, real, order, place, still):
        import multiprocessing as mp
        def end():
            until = time.monotonic() + 20
            while not mp.active_children() and time.monotonic() < until:
                time.sleep(0.05)
            for p in mp.active_children():
                p.kill()
        threading.Thread(target=end).start()
        return real(order, place, still)
    spoilt("its process is killed", killed, "nothing was changed")

    def differs(job, real, order, place, still):
        out = real(order, place, still)
        clean_large._remove(place)
        raise clean_large.Stopped("Cleaning was stopped and nothing was changed. It differs.", by_check=True)
    def late(job, real, order, place, still):
        out = real(order, place, still)
        send(maker, "POST", "/jobs/cancel", {"jobId": job})
        return out
    spoilt("cancelled after the table was made, before it is saved", late)
    spoilt("the second computation does not agree", differs, "It differs")
    from data_cleaning import notice as notices
    from storage import datasets
    with contextlib.redirect_stdout(io.StringIO()):
        said = notices.of_id(space, ds)
    check("... which is said beside figures", said.stopped, said)

    print("\n== one press of Apply ==")
    job = applied()
    check("the page says that the choices are being applied", send(maker, "GET", path_of(ds)).json()["working"]["applies"] is True)
    check("a second Apply meanwhile is refused", not send(maker, "POST", path_of(ds), {**chosen, "answers": chosen["answers"][:1]}).json()["success"])
    work()
    now = datasets.get(space, ds)
    check("one version, with its decisions", count() == (before[0] + 1, before[1] + len(chosen["answers"])) and now.version.kind == "cleaning", (count(), before))
    kept = root.execute("SELECT ops, answers, checked FROM cleaning_lists WHERE version_id = %s", (now.version.id,)).fetchone()
    from data_cleaning import clean_engine
    alone = clean_engine.clean(FILE, "stock.csv", {a["question"]: a["choice"] for a in chosen["answers"]}, day=now.created_at)
    check("... and exactly the list and the table of a request", kept[0] == json.loads(json.dumps([o.to_dict() for o in alone.ops])) and versions.load(space, now.version).shape == alone.frame().shape and kept[2] == "verified")
    versions.store_table(folder, now.version.id, alone.frame())
    check("... byte by byte", hashlib.sha256(open(os.path.join(folder, f"{now.version.id}{versions.ENDING}"), "rb").read()).hexdigest() == now.version.sha256)
    check("no unfinished file is left", not leftovers(), leftovers())
    with contextlib.redirect_stdout(io.StringIO()):
        said = notices.of_id(space, ds)
    check("figures say what is still open without doing the work again", not said.unknown, said)
    check("somebody of another workspace cannot stop or see the job", send(eve, "POST", "/jobs/cancel", {"jobId": job}).json().get("success") is False)

    print("\n== what happens meanwhile ==")
    send(maker, "GET", path_of(ds))                                # a new version: opening the page looks once more
    work()
    page = send(maker, "GET", path_of(ds)).json()
    step = next(i for g in page["steps"] for i in g["items"] if not i["fixed"])
    got = send(maker, "POST", path_of(ds), {"answers": [{"question": step["question"], "choice": "off", "seen": step["seen"]}]}).json()
    root.execute("UPDATE datasets SET current_version_id = (SELECT id FROM dataset_versions WHERE dataset_id = %s AND version_no = 1) WHERE id = %s", (ds, ds))
    had = count()
    work()
    check("the dataset went back to an earlier version meanwhile: nothing is saved over it", count() == had and one("SELECT v.version_no FROM datasets d JOIN dataset_versions v ON v.id = d.current_version_id WHERE d.id = %s", ds) == 1, (got.get("success"), had, count()))
    if send(maker, "GET", path_of(ds)).json().get("working"):      # unless this version was looked at before
        work()
    page = send(maker, "GET", path_of(ds)).json()
    step = next(i for g in page["steps"] for i in g["items"] if not i["fixed"])
    got = send(maker, "POST", path_of(ds), {"answers": [{"question": step["question"], "choice": "off", "seen": step["seen"]}], "agree": True}).json()
    real, had, newest = clean_large.run, count(), one("SELECT max(version_no) FROM dataset_versions WHERE dataset_id = %s", ds)

    def overtaken(order, place, still, **limits):
        out = real(order, place, still, **limits)
        root.execute("UPDATE datasets SET current_version_id = (SELECT id FROM dataset_versions WHERE dataset_id = %s ORDER BY version_no DESC LIMIT 1) WHERE id = %s", (ds, ds))
        return out
    clean_large.run = overtaken
    try:
        work()
    finally:
        clean_large.run = real
    check("another version came into use while the process worked: nothing is saved over it, and its file goes",
          got["success"] and count() == had and one("SELECT v.version_no FROM datasets d JOIN dataset_versions v ON v.id = d.current_version_id WHERE d.id = %s", ds) == newest > 1 and not leftovers(), (got.get("error"), had, count(), leftovers()))
    with acting.acting_for(space):
        first, second = cleaning_work.start(space, ds, "b" * 64), cleaning_work.start(space, ds, "c" * 64)
        third = cleaning_work.start(space, ds, "b" * 64)
    check("two pages at the same moment start one job", first[1] and not second[1] and third[1] and first[0].id == second[0].id == third[0].id, (first, second, third))
    root.execute("DELETE FROM jobs WHERE id = %s", (first[0].job,))
    url2, gone = put(maker, FILE + b"42,1,03/04/2026,Pune,1\n", "gone.csv")
    send(maker, "GET", path_of(gone))
    real = clean_large.run

    def deleted(order, place, still, **limits):
        root.execute("DELETE FROM datasets WHERE id = %s", (gone,))
        return real(order, place, still, **limits)
    clean_large.run = deleted
    work()
    clean_large.run = real
    check("the dataset was deleted meanwhile: no file and no row is left", not leftovers() and one("SELECT count(*) FROM cleaning_work WHERE dataset_id = %s", gone) == 0)

    if there := os.environ.get("AST_TEST_LARGE"):
        print("\n== really large ==")
        clean_large.AS_A_JOB = 5 * 1024 * 1024
        for name in ("1.csv", "49.csv"):
            with open(os.path.join(there, name), "rb") as fh:
                compare(name, fh.read(), os.path.join(there, name))
        began = time.monotonic()
        look = in_the_process(os.path.join(there, "195.csv"))
        check(f"195 MB: a look inside {clean_large.MEMORY_MB} MB, in {time.monotonic() - began:.0f} s", look["waits"])
        began, chosen = time.monotonic(), [answer(c, c["choices"][0]["key"]) for c in look["waits"]]
        out, stored = in_the_process(os.path.join(there, "195.csv"), chosen, {c["question"]: c for c in look["waits"]})
        check(f"... and applied, {len(stored)} rows, in {time.monotonic() - began:.0f} s", out["status"] == "verified")
    print("\nPASSED" if not FAIL else f"\n{len(FAIL)} FAILED: {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
