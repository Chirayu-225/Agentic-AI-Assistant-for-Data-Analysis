"""
test_old_index_stopped.py - bringing the old Chroma indexes over may be stopped at any point.

Other processes play the backend: each ends itself at another of seven points, as if it was killed, and one more plays the next start.
  * the next start finishes, every document gives the same answers, nothing is embedded
  * files that a stopped copy left are removed an hour later, and no others

Run from the "AST 2.0" folder:   python -m tests.api.test_old_index_stopped
"""
import os
import time
from concurrent.futures import ThreadPoolExecutor

from tests.api import test_old_index as old
from tests.support import signed

FAIL, STAGES, STOPPED = old.FAIL, old.STAGES, old.STOPPED
check, answers, process = old.check, old.answers, old.process


def main():
    db = signed.database()
    api = old.one.start()
    from rag import index_files, old_chroma
    from storage import documents
    asha = signed.client(api)

    print("== stopped halfway ==")
    people = {s: old.new_person(db, asha, n) for n, s in enumerate(STAGES)}
    with ThreadPoolExecutor(4) as pool:
        ends = dict(zip(STAGES, pool.map(lambda s: process("--stopped", {"user": people[s][0].user_id, "stage": s}), STAGES)))
    for s, (code, error) in ends.items():
        check(f"({s}: the process was stopped there)", code == STOPPED, (code, error))
    switched = {s: sum(d.index_id is not None for d in documents.list_all(people[s][0].user_id)[0]) for s in STAGES}
    check("(each is as far as its stage)", list(switched.values()) == [0, 0, 0, 1, 2, 2, 2] and [old_chroma.there(people[s][0].user_id) for s in STAGES] == [True] * 6 + [False], switched)
    after = old.start_again({s: p for s, (_, p) in people.items()})
    for s in STAGES:
        check(f"{s}: the next start finishes it, with the same answers", after[s]["answers"] == people[s][1]["answers"] and not after[s]["old"], (after[s]["answers"], after["log"]))
    check("nothing was embedded", after["embedded"] == after["embedded by asking"] == 0)
    count = lambda u: sum(len(f) for _, _, f in os.walk(index_files.index_dir(u)))
    left = {s: count(people[s][0].user_id) - 4 for s in STAGES}
    check("(files of a stopped copy are still there)", any(left.values()), left)
    for s in STAGES:
        for at, _, fs in os.walk(index_files.index_dir(people[s][0].user_id)):
            for f in fs:
                os.utime(os.path.join(at, f), (time.time() - 7200,) * 2)
    young = index_files.new_name(next(iter(people[STAGES[0]][1]["docs"].values())).replace("-", ""))
    index_files.write(young, ["being written"], [[1.0]], people[STAGES[0]][0].user_id)
    index_files.sweep(lambda u: False)
    check("a user this database does not know loses nothing", {s: count(people[s][0].user_id) - 4 for s in STAGES if s != STAGES[0]} == {s: n for s, n in left.items() if s != STAGES[0]})
    index_files.sweep(api.auth_service.is_user)
    check("an hour later they are removed, the recorded ones and one just being written are not", {s: count(people[s][0].user_id) - 4 for s in STAGES} == {s: 2 if s == STAGES[0] else 0 for s in STAGES}
          and all(answers(w, p["docs"]) == p["answers"] for w, p in people.values()), {s: count(people[s][0].user_id) for s in STAGES})
    index_files.remove(young, people[STAGES[0]][0].user_id)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
