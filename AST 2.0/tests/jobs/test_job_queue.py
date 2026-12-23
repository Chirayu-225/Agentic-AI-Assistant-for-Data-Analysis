"""
test_job_queue.py - the queue itself (storage/job_queue.py and the functions of migration 0010), without a worker process.

  * the order: users take turns, one job of a user at a time; the number of jobs that come first is right and says no more
  * a lease that ran out: once the job waits again, the second time it is interrupted; an attempt that is over changes nothing
  * at most five waiting for each user, also when they are added at the same moment
  * another user cannot see, cancel or count a job; an account that is being deleted has no turn
  * a row holds no file name, content or question
  * the update of the app: what was being indexed or was interrupted is in the queue afterwards
  * the AI calls of a job count for its user, and stop at the user's limit

Run from the "AST 2.0" folder:   python -m tests.jobs.test_job_queue
"""
import hashlib
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.support import postgres as pg
from tests.support import signed

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    db = signed.database()
    from storage import database, documents, job_queue
    root = db.connect("ast_owner", autocommit=True)
    sql = lambda q, *p: root.execute(q, p).fetchall() if q.lstrip().upper().startswith("SELECT") else root.execute(q, p)
    asha, ben, cleo = (signed.user_id(n) for n in ("asha", "ben", "cleo"))
    sha = lambda text: hashlib.sha256(text.encode()).hexdigest()
    names = {}

    def add(owner, name, here=False):
        doc, job = documents.claim(owner, sha(name), name, False, here)
        names[doc.id] = name
        return doc.id

    def sql_id(q, *p):
        return root.execute(q, p).fetchone()[0]

    def others() -> None:
        found = sql("SELECT DISTINCT lane, settings::text FROM jobs")
        check("... a document's job has no settings", found == [("short", "{}")], found)
    take = lambda: (lambda j: (j, names[j.document_id]) if j else (None, None))(job_queue.take())
    done = lambda job: documents.finish(job, {"chunk_count": 1}, [], uuid.uuid4())
    late = lambda job: sql("UPDATE jobs SET lease_until = now() - interval '1 second' WHERE id = %s", job.id)
    before = lambda owner, doc: job_queue.of_document(owner, doc).before

    print("== whose turn it is ==")
    a = [add(asha, f"a{i}.txt") for i in (1, 2, 3)]
    b = [add(ben, f"b{i}.txt") for i in (1, 2)]
    c = add(cleo, "c1.txt")
    check("how many come first: everybody's first, then everybody's second", [before(asha, x) for x in a] + [before(ben, x) for x in b] + [before(cleo, c)] == [0, 3, 5, 1, 4, 2],
          [before(asha, x) for x in a] + [before(ben, x) for x in b] + [before(cleo, c)])
    order = []
    for _ in range(6):
        job, name = take()
        order.append(name)
        done(job)
    check("one worker: the user with three documents does not make the others wait", order == ["a1.txt", "b1.txt", "c1.txt", "a2.txt", "b2.txt", "a3.txt"], order)
    a = [add(asha, f"a{i}.txt") for i in (4, 5)]
    b = add(ben, "b4.txt")
    first, name = take()
    second, other = take()
    check("two workers: two users, never two jobs of one", {name, other} == {"a4.txt", "b4.txt"} and take() == (None, None), (name, other))
    check("a running job counts among those that come first", before(asha, a[1]) == 2, before(asha, a[1]))
    done(first), done(second)
    last, name = take()
    check("(then her second one)", name == "a5.txt")
    done(last)

    print("\n== many at once ==")
    people = [signed.user_id(f"p{i}") for i in range(10)]
    for n in range(3):
        for i, who in enumerate(people):
            add(who, f"p{i}-{n}.txt")

    def one_worker(_):
        mine = []
        while (job := job_queue.take()) is not None or sql_open():
            if job is not None:
                mine.append(job.id)
                done(job)
        return mine

    def sql_open():
        with db.connect("ast_owner") as conn:
            return conn.execute("SELECT count(*) FROM jobs WHERE status = 'waiting'").fetchone()[0]
    with ThreadPoolExecutor(3) as pool:
        taken = [x for part in pool.map(one_worker, range(3)) for x in part]
    check("30 jobs, 3 takers at the same time: each once", len(taken) == len(set(taken)) == 30, (len(taken), len(set(taken))))

    print("\n== a lease that ran out ==")
    doc = add(asha, "crash.txt")
    first, _ = take()
    check("a job that runs is not given to anybody else", take() == (None, None) and job_queue.renew(first, "embedding", 5, 9) and job_queue.of_document(asha, doc).total == 9)
    late(first)
    check("its worker is gone: it is shown as waiting", job_queue.of_document(asha, doc).status == "waiting")
    second, _ = take()
    check("it is started again, with a new number", second is not None and second.id == first.id and second.attempt == first.attempt + 1, second)
    check("the late worker cannot renew, save, fail or put it back", not job_queue.renew(first) and done(first) == (None, None) and documents.fail(first, "late") is False and not job_queue.put_back(first)
          and documents.get(asha, doc).status == "indexing" and job_queue.of_document(asha, doc).status == "running")
    check("... while the new one can", job_queue.renew(second))
    late(second)
    check("the second time it is not started again", take() == (None, None) and job_queue.of_document(asha, doc).status == "interrupted")
    found = documents.get(asha, doc)
    check("... and its document says so", (found.status, found.error) == ("interrupted", None) and done(second) == (None, None), found)
    doc = add(asha, "stopped.txt")
    for n in range(4):
        job, _ = take()
        job_queue.put_back(job)
    check("put back by a worker that is told to end: never counted as a crash", job_queue.of_document(asha, doc).status == "waiting" and sql("SELECT crashes FROM jobs WHERE id = %s", job.id) == [(0,)])
    job, _ = take()
    job_queue.put_back(job, 60)
    check("put back for later: not taken before", take() == (None, None))
    documents.cancel(asha, doc)

    print("\n== too many, and cancelling ==")
    with ThreadPoolExecutor(8) as pool:
        def try_one(i):
            try:
                return add(ben, f"many{i}.txt")
            except job_queue.TooMany as e:
                return str(e)
        got = list(pool.map(try_one, range(12)))
    fine = [g for g in got if isinstance(g, uuid.UUID)]
    refused = {g for g in got if isinstance(g, str)}
    check("twelve at the same moment: five wait, the others get a plain sentence and leave no record", len(fine) == 5 and refused == {"You already have 5 documents waiting to be indexed. Try again when one of them is done."}
          and sql("SELECT count(*) FROM documents WHERE workspace_id = %s AND name LIKE 'many%%'", ben) == [(5,)], got)
    check("another user may still add one", add(cleo, "c2.txt") and documents.cancel(cleo, [d for d in names if names[d] == "c2.txt"][0]))
    check("Asha cannot see, count or cancel Ben's job", job_queue.of_document(asha, fine[0]) is None and documents.cancel(asha, fine[0]) is False and job_queue.of_document(ben, fine[0]).status == "waiting")
    with database.transaction(asha) as conn:
        check("... nor ask how many come before it", conn.execute("SELECT ast_jobs_before((SELECT id FROM jobs WHERE document_id = %s))", (fine[0],)).fetchone()[0] is None)
    job, name = take()
    check("a running job is cancelled: its worker can save nothing", documents.cancel(ben, job.document_id) and done(job) == (None, None) and documents.get(ben, job.document_id).status == "interrupted")
    check("... and the document says that it was cancelled", documents.get(ben, job.document_id).error == documents.CANCELLED)
    ready = signed.document("ben", "was ready.txt")
    index = documents.get(ben, ready).index
    documents.claim(ben, documents.get(ben, ready).file_sha256, "was ready.txt", True)
    check("indexed again and cancelled: it is ready with its earlier index", documents.cancel(ben, uuid.UUID(ready)) and (documents.get(ben, ready).status, documents.get(ben, ready).index) == ("ready", index))
    sql("UPDATE users SET erasing = true WHERE id = %s", ben)
    check("an account that is being deleted has no turn", take() == (None, None))
    sql("UPDATE users SET erasing = false WHERE id = %s", ben)

    print("\n== what a row holds ==")
    text = json.dumps(sql("SELECT * FROM jobs"), default=str)
    check("no file name", len(sql("SELECT 1 FROM jobs")) > 40 and not [n for n in names.values() if n in text or n.split(".")[0] + "." in text])
    columns = {r[0]: r[1] for r in sql("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'jobs'")}
    check("the only words in it: its kind, its lane, its state, its stage and its settings", {k for k, t in columns.items() if t not in ("uuid", "integer", "timestamp with time zone")} == {"kind", "lane", "status", "stage", "settings"}, columns)
    others()
    job, _ = take()
    try:
        job_queue.renew(job, "My file.pdf")
        said = "accepted"
    except Exception as e:
        said = type(e).__name__
    check("... and the stage takes no other text", said == "CheckViolation", said)
    documents.fail(job, "Why.")
    sql("UPDATE jobs SET ended_at = now() - interval '2 days' WHERE id = %s", job.id)
    job_queue.take()
    check("a finished job is kept for a day", sql("SELECT count(*) FROM jobs WHERE id = %s", job.id) == [(0,)])

    print("\n== a kind of job nobody has thought of yet ==")
    data = {who: sql_id("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source) VALUES (%s, 'My sales.csv', %s, 1, 'upload') RETURNING id", who, "c" * 64) for who in (asha, ben)}
    job_queue.KINDS["watch_figures"] = job_queue.Kind("night", 2)
    first, new = job_queue.start(asha, "watch_figures", data[asha], {"metric": uuid.uuid4(), "limit": 2.5, "above": True, "every": "day"})
    check("it needs a line in KINDS and nothing else: queued with its settings", new and job_queue.get(asha, first).state.status == "waiting")
    check("... the lanes of the others do not see it", job_queue.take("long") is None)
    job = job_queue.take("night")
    check("... its own lane gets it, with everything it needs", (job.id, job.owner, job.dataset_id, job.settings["limit"], job.settings["every"]) == (first, asha, data[asha], 2.5, "day"), job)
    for n in range(2):
        late(job)
        job = job_queue.take("night")
        check(f"... started again after crash {n + 1}, as its kind says", job is not None and job.id == first)
    late(job)
    check("... and not a third time", job_queue.take("night") is None and job_queue.get(asha, first).state.status == "interrupted")
    alone, _ = job_queue.start(asha, "watch_figures")
    check("one about nothing in particular works too", job_queue.take("night").id == alone)
    del job_queue.KINDS["watch_figures"]
    with database.transaction(ben) as conn:
        conn.execute("INSERT INTO jobs (workspace_id, kind, lane) VALUES (%s, 'from_the_future', 'long')", (ben,))
    check("a kind this worker does not know is left for one that does", job_queue.take("long") is None)
    sql("DELETE FROM jobs WHERE kind = 'from_the_future'")

    print("\n== what settings may hold ==")
    def tries(fn):
        try:
            fn()
            return "accepted"
        except Exception as e:
            return type(e).__name__

    def past_the_app(value):
        with database.transaction(asha) as conn:
            conn.execute("INSERT INTO jobs (workspace_id, kind, settings) VALUES (%s, 'some_work', %s::jsonb)", (asha, json.dumps(value)))
    bad = {"a file name": {"file": "My sales.csv"}, "a question": {"q": "who sold most?"}, "a text in a list": {"x": ["day", "Jane Doe"]}, "a text deep inside": {"x": {"y": [{"z": "a@example.com"}]}},
           "a text as a key": {"Jane Doe": 1}, "a text as a deep key": {"x": [{"Jane Doe": 1}]}}
    for what, value in bad.items():
        check(f"{what} is refused, by the app and by the database", (tries(lambda: job_queue.start(asha, job_queue.REPORT, data[asha], value)), tries(lambda: past_the_app(value))) in (("ValueError", "CheckViolation"),),
              (tries(lambda: job_queue._plain(value)), tries(lambda: past_the_app(value))))

    print("\n== long jobs ==")
    one, new = job_queue.start(asha, job_queue.REPORT, data[asha])
    with ThreadPoolExecutor(6) as pool:
        again = list(pool.map(lambda _: job_queue.start(asha, job_queue.REPORT, data[asha]), range(6)))
    check("asked for seven times, it is one job", new and set(again) == {(one, False)}, again)
    two, _ = job_queue.start(asha, job_queue.AGENT, data[asha])
    three, _ = job_queue.start(ben, job_queue.REPORT, data[ben])
    before_long = [job_queue.get(w, j).state.before for w, j in ((asha, one), (ben, three), (asha, two))]
    check("users take turns here too, and documents do not count", before_long == [0, 1, 2], before_long)
    add(asha, "beside.txt")
    job = job_queue.take("long")
    check("one of them runs, and a document of the same user is still taken", job.id == one and take()[1] == "beside.txt")
    check("... but no second long one of this user", job_queue.take("long").id == three and job_queue.take("long") is None)
    check("Ben cannot see or cancel it", job_queue.get(ben, one) is None and job_queue.cancel_job(ben, one) is False and job_queue.latest(ben, data[asha]) == [])
    check("something that is no id at all is simply not there", job_queue.get(asha, "x; DROP TABLE jobs") is None)
    late(job)
    check("its worker is gone: shown as interrupted at once, because it may have asked the AI", job_queue.get(asha, one).state.status == "interrupted")
    fresh, new = job_queue.start(asha, job_queue.REPORT, data[asha])
    check("... and its user can start another at once, before any worker has looked", new and fresh != one)
    job = job_queue.take("long")
    check("the lost one is not taken again", job.id == two and job_queue.get(asha, one).state.status == "interrupted" and sql("SELECT attempt FROM jobs WHERE id = %s", one) == [(1,)], job)
    job_queue.renew(job, job_queue.FINISHING)
    check("one that is saving its result is not cancelled any more", job_queue.cancel_job(asha, two) is False)
    with database.transaction(asha) as conn:
        check("it ends with its answer", job_queue.end(conn, job, "done", response=b"the answer"))
    with database.transaction(asha) as conn:
        check("... once", job_queue.end(conn, job, "done", response=b"another") is False)
    sql("UPDATE jobs SET ended_at = now() - interval '9 days', created_at = created_at - interval '9 days' WHERE id IN (%s, %s)", two, one)
    job_queue.take("long")
    check("the last answer is kept longer than a day, an interrupted job is not", job_queue.get(asha, two).response == b"the answer" and job_queue.get(asha, one) is None)
    job_queue.cancel_job(asha, fresh)
    third, _ = job_queue.start(asha, job_queue.AGENT, data[asha])
    sql("UPDATE jobs SET status = 'running', attempt = 1, started_at = now(), lease_until = now() + interval '1 minute' WHERE id = %s", third)
    with database.transaction(asha) as conn:
        job_queue.end(conn, job_queue.Job(third, asha, job_queue.AGENT, None, 1, data[asha]), "done", response=b"newer")
    job_queue.take("long")
    check("... until there is a newer one", job_queue.get(asha, two) is None and job_queue.get(asha, third).response == b"newer")
    for n in range(7):
        extra = sql_id("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source) VALUES (%s, 'x', %s, 1, 'upload') RETURNING id", cleo, f"{n}" * 64)
        said = tries(lambda: job_queue.start(cleo, job_queue.REPORT, extra))
    check("five long ones of a user may wait, with a plain sentence for the sixth", said == "TooMany" and str(job_queue.TooMany()) == "You already have 5 jobs waiting. Try again when one of them is done."
          and tries(lambda: add(cleo, "still.txt")) == "accepted", said)

    print("\n== the AI calls of a job ==")
    from jobs import ai_calls, indexing, worker
    from llm import llm_provider
    from storage import local_store
    ai_calls.count_in_the_database()
    os.environ["LLM_USER_DAILY_LIMIT"] = "3"
    said, dora = [], signed.user_id("dora")

    def asks_a_model(content, name, user_id, doc_id=None):
        """In the place of the indexing itself: everything around it is the app's."""
        for _ in range(5):
            try:
                ai_calls._Calls.take(llm_provider._today(), 400, dict)
                said.append("answered")
            except (llm_provider.DailyLimitReached, llm_provider.CannotCount) as e:
                said.append(str(e))
        return {"success": True, "chunk_count": 1}
    sql("UPDATE jobs SET status = 'cancelled', lease_until = NULL, ended_at = now() WHERE status IN ('waiting', 'running')")
    add(dora, "asks.txt")
    indexing.index_document, local_store.load = asks_a_model, lambda url, owner: b"text"
    worker.do(job_queue.take())
    check("they count for its user and stop at the limit of three", said[:3] == ["answered"] * 3 and all("today's 3 AI calls" in s for s in said[3:]) and len(said) == 5, said)
    check("... and for nobody else", sql("SELECT user_id::text, calls FROM usage_daily") == [(dora, 3)], sql("SELECT user_id::text, calls FROM usage_daily"))
    root.close()


def update():
    """A database as the app before this step left it, then the migration."""
    print("\n== the update ==")
    from storage import migrate
    real = migrate.files
    every = real()
    until = next(i for i, f in enumerate(every) if "0010" in str(f))
    migrate.files = lambda *a: every[:until]
    try:
        with pg.database() as db:
            with db.connect("ast_owner") as c:
                user = c.execute("INSERT INTO users (email) VALUES ('old@example.com') RETURNING id").fetchone()[0]
                for i, (status, index) in enumerate((("indexing", None), ("interrupted", None), ("ready", uuid.uuid4()), ("failed", None), ("indexing", uuid.uuid4()))):
                    c.execute("INSERT INTO documents (user_id, name, file_sha256, file_type, status, started_at, index_id) VALUES (%s, %s, %s, 'txt', %s, now(), %s)",
                              (user, f"{i}.txt", f"{i}" * 64, status, index))
            migrate.files = real
            db.migrate()
            with db.connect("ast_owner") as c:
                rows = c.execute("SELECT d.name, d.status, j.status FROM documents d LEFT JOIN jobs j ON j.document_id = d.id ORDER BY d.name").fetchall()
            check("what was being indexed and what was interrupted waits in the queue; the others are as they were",
                  rows == [("0.txt", "indexing", "waiting"), ("1.txt", "indexing", "waiting"), ("2.txt", "ready", None), ("3.txt", "failed", None), ("4.txt", "indexing", "waiting")], rows)
    finally:
        migrate.files = real


if __name__ == "__main__":
    main()
    update()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)
