"""
test_daily_limits.py - the AI calls each user may make a day: counting, the two messages, midnight, the backup, the command.

Through the real API with two users on a throwaway PostgreSQL. The main model is a stub and the backup a fake server on
127.0.0.1: no real model is called. Run from the "AST 2.0" folder:   python -m tests.auth.test_daily_limits
"""
import argparse
import contextlib
import io
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from tests.support import signed, signing

os.environ.update(RATE_LIMIT_ENABLED="0", CACHE_ENABLED="0", LLM_USAGE_PATH=os.path.join(tempfile.mkdtemp(prefix="limits_"), "llm_usage.json"))
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
SHARED = "The daily AI usage limit for this demo has been reached. It resets at 00:00 UTC (05:30 IST)."
OWN = "You have used today's {} AI calls. They reset at 00:00 UTC (05:30 IST)."
DAILY_429 = "Error code: 429 - Rate limit reached on tokens per day (TPD). Please try again in 14m22.5s."


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    db = signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    for k in list(os.environ):       # api.py loads the developer's settings: nothing from them may reach a provider here
        if k.startswith(("GEMINI_", "FALLBACK_", "GROQ_", "LLM_USER_", "LLM_DAILY_")):
            os.environ.pop(k)
    from auth import set_limit, usage
    from llm import llm_provider as lp
    from llm import resilience
    from rag import rag_engine
    from storage import database
    from tests.llm import fake_provider

    asha = signed.client(api)
    ben = asha.another("ben")
    docs = {who.user_id: signed.document(name) for who, name in ((asha, "asha"), (ben, "ben"))}
    during = {"look": lambda: None}
    rag_engine.open_collection = lambda doc_id, owner: contextlib.nullcontext(type("C", (), {"count": lambda self: 1, "get": lambda self, **k: {"documents": ["x"], "metadatas": [{}], "ids": ["1"]}})())

    def retrieve(*a, **k):
        during["look"]()
        return [("The notice period is 30 days.", 0.1)]
    rag_engine.retrieve_with_scores = retrieve
    model = {"calls": 0, "say": lambda: "The notice period is 30 days [1]."}
    count_lock = threading.Lock()

    def groq(prompt, temperature, name, max_tokens):
        with count_lock:
            model["calls"] += 1
        return model["say"]()
    lp._call_groq = groq
    owner = db.connect("ast_owner", autocommit=True)
    real_today, real_day = lp._today, usage.utc_day

    def reset(user=None, shared=None, used=0, **limits):
        """Nobody called anything yet; the settings and the accounts' own limits as given."""
        for k, v in (("LLM_USER_DAILY_LIMIT", user), ("LLM_DAILY_CALL_LIMIT", shared)):
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = str(v)
        owner.execute("DELETE FROM usage_daily")
        owner.execute("UPDATE users SET daily_call_limit = NULL")
        for name, n in limits.items():
            set_limit.set_limit(owner, f"{name}@example.com", n)
        lp._usage.update(day=lp._today(), calls=used, fallbackCalls=0, fallbackFailures=0)
        resilience.reset_breakers()
        model["calls"] = 0

    def ask(who):
        return who.post("/rag/query", json={"docId": docs[who.user_id], "filename": "n.txt", "query": "What is the notice period?"}, headers=H).json()

    def counted(who, day=None):
        r = owner.execute("SELECT calls FROM usage_daily WHERE user_id = %s AND day = %s", (who.user_id, day or real_day())).fetchone()
        return r[0] if r else 0

    def shown(who):
        return who.get("/me", headers=H).json()["aiCalls"]

    print("== counting, and the counter on the Account page ==")
    reset()
    check("nothing used yet: 0 of 100", shown(asha) == {"used": 0, "limit": 100}, shown(asha))
    r = ask(asha)
    check("one question, one call to the model, one counted", r["success"] and model["calls"] == 1 and counted(asha) == 1 and shown(asha) == {"used": 1, "limit": 100}, (r, model["calls"], shown(asha)))
    ask(asha), ask(asha)
    check("three: 3 of 100, and Ben still has 0", shown(asha)["used"] == 3 and shown(ben) == {"used": 0, "limit": 100})
    check("the cap for everybody counts them too", lp.usage_stats()["calls"] == 3)

    print("\n== the limit ==")
    reset(user=2)
    ask(asha), ask(asha)
    r = ask(asha)
    check("the third of 2 is refused, with the real number in the sentence", r["success"] is False and r["error"] == OWN.format(2), r)
    check("... no model was called for it and it is not counted", model["calls"] == 2 and counted(asha) == 2 and lp.usage_stats()["calls"] == 2, (model["calls"], counted(asha)))
    check("Ben is not held up by it", ask(ben)["success"] and counted(ben) == 1)
    reset(shared=1)
    ask(ben)
    r = ask(asha)
    check("the cap for everybody has another sentence", r["success"] is False and r["error"] == SHARED != OWN.format(100), r)
    check("... and does not cost the user a call", counted(asha) == 0 and model["calls"] == 1, counted(asha))
    reset(user=1, shared=1)
    ask(asha)
    r = ask(asha)
    check("both reached: the user's own comes first", r["error"] == "You have used today's 1 AI call. It resets at 00:00 UTC (05:30 IST).", r)
    reset(user=0)
    check("0 in the settings means no limit per user, and it still counts", all(ask(asha)["success"] for _ in range(3)) and shown(asha) == {"used": 3, "limit": None}, shown(asha))
    for bad in ("many", "-5", " "):
        os.environ["LLM_USER_DAILY_LIMIT"] = bad
        check(f"a setting of {bad!r} is the usual 100, not 'no limit'", usage.default_limit() == 100)

    print("\n== many at once ==")
    def together(n, fn):
        gate = threading.Barrier(n)

        def one(i):
            gate.wait()
            return fn(i)
        with ThreadPoolExecutor(n) as pool:
            return list(pool.map(one, range(n)))
    for run in range(3):
        reset(user=5)
        got = together(30, lambda i: usage.take(asha.user_id, real_day()))
        check(f"30 counts at the same moment against 5, run {run + 1}: exactly 5 pass", got.count(None) == 5 and counted(asha) == 5 and set(got) == {None, OWN.format(5)}, (got.count(None), counted(asha)))
    reset(user=5)
    model["say"] = lambda: (time.sleep(0.2), "The notice period is 30 days [1].")[1]
    got = together(24, lambda i: ask(asha if i % 6 else ben))
    model["say"] = lambda: "The notice period is 30 days [1]."
    fine = sum(r["success"] for r in got)
    check("24 questions at the same moment, 20 of them hers: 5 answered for her, all 4 for Ben", fine == 9 and model["calls"] == 9 and counted(asha) == 5 and counted(ben) == 4, (fine, model["calls"], counted(asha), counted(ben)))
    check("... and the others got the plain sentence", {r["error"] for r in got if not r["success"]} == {OWN.format(5)})

    print("\n== midnight ==")
    check("the day is the UTC day", real_day() == date.fromisoformat(real_today()) and "timezone.utc" in open(usage.__file__, encoding="utf-8").read())
    from datetime import datetime, timezone
    moment = {"now": None}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment["now"].astimezone(tz) if tz else moment["now"].replace(tzinfo=None)
    saved = lp.datetime, usage.datetime
    lp.datetime = usage.datetime = Clock
    try:
        moment["now"] = datetime(2030, 5, 1, 23, 59, 59, tzinfo=timezone.utc)
        reset(user=2)
        ask(asha), ask(asha)
        check("one second before 00:00 UTC: refused", ask(asha).get("error") == OWN.format(2) and shown(asha)["used"] == 2)
        moment["now"] = datetime(2030, 5, 2, 0, 0, 0, tzinfo=timezone.utc)
        check("00:00 UTC: the count starts again", shown(asha)["used"] == 0 and ask(asha)["success"] and shown(asha)["used"] == 1)
        check("... and yesterday's stays as it was", counted(asha, date(2030, 5, 1)) == 2)
        moment["now"] = datetime(2030, 5, 2, 23, 59, 59, tzinfo=timezone.utc)
        reset()
        ask(asha)

        def over_midnight():
            moment["now"] = datetime(2030, 5, 3, 0, 0, 1, tzinfo=timezone.utc)
            ask_other()
            raise Exception(DAILY_429)

        def ask_other():        # another question of hers, already on the new day
            model["say"] = lambda: "ok [1]."
            ask(asha)
        model["say"] = over_midnight
        ask(asha)
        check("a call given back after midnight comes off the day it was counted on, not the new one", counted(asha, date(2030, 5, 2)) == 1 and counted(asha, date(2030, 5, 3)) == 1
              and lp.usage_stats()["calls"] == 1, (counted(asha, date(2030, 5, 2)), counted(asha, date(2030, 5, 3)), lp.usage_stats()))
    finally:
        lp.datetime, usage.datetime = saved
        model["say"] = lambda: "The notice period is 30 days [1]."

    print("\n== two providers ==")
    def refused():
        raise Exception(DAILY_429)

    def broken():
        raise RuntimeError("no answer")
    reset()
    model["say"] = refused
    r = ask(asha)
    check("the main model turns it down and there is no backup: not counted", r["success"] is False and counted(asha) == 0 and lp.usage_stats()["calls"] == 0, (r, counted(asha)))
    srv = fake_provider.ScriptedServer()
    srv.responder = lambda prompt: fake_provider.ok("The notice period is 30 days [1].")
    os.environ.update(GEMINI_API_KEY="test-key", GEMINI_BASE_URL=srv.url, GEMINI_MODEL="gemini-test")
    for name, how in (("turns it down", refused), ("fails", broken)):
        reset(user=1)
        before, model["say"] = srv.count, how
        r = ask(asha)
        check(f"the main model {name} and the backup answers: one call, even as the last one of the day", r["success"] and r.get("llmFallbackUsed") and model["calls"] == 1 and srv.count == before + 1
              and counted(asha) == 1 and lp.usage_stats()["calls"] == 1, (r, counted(asha), lp.usage_stats()))
        check("... and the backup's call counts: the next one is refused", "today's 1 AI call" in ask(asha).get("error", "") and srv.count == before + 1)
    reset()
    srv.responder = lambda prompt: fake_provider.error(503, "busy")
    model["say"] = refused
    r = ask(asha)
    check("both fail: nothing was answered, nothing is counted", r["success"] is False and counted(asha) == 0 and lp.usage_stats()["calls"] == 0, counted(asha))
    srv.stop()
    os.environ.pop("GEMINI_API_KEY")
    model["say"] = lambda: "The notice period is 30 days [1]."

    print("\n== a limit for one account ==")
    reset(asha=1)
    ask(asha)
    check("hers is 1, Ben's is the usual", "today's 1 AI call" in ask(asha)["error"] and shown(asha) == {"used": 1, "limit": 1} and ask(ben)["success"] and shown(ben)["limit"] == 100)
    reset(user=1, asha=3)
    check("it can also be higher than the setting", [ask(asha)["success"] for _ in range(4)] == [True, True, True, False])
    reset(user=0, asha=2)
    check("... and holds when the others have none", [ask(asha)["success"] for _ in range(3)] == [True, True, False])
    reset(asha=0)
    r = ask(asha)
    check("0: switched off for this account", r["error"] == "AI calls are switched off for your account." and model["calls"] == 0, r)

    real_pass, out = set_limit.getpass.getpass, io.StringIO()
    import psycopg
    opened, real_connect = [], psycopg.connect
    set_limit.getpass.getpass = lambda prompt: "typed-password"
    psycopg.connect = lambda **kw: (opened.append(kw), real_connect(db.url("ast_owner")))[1]
    try:
        with contextlib.redirect_stdout(out):
            codes = [set_limit.main(a) for a in (["Asha@Example.com", "3"], ["nobody@example.com", "3"])]
            three = shown(asha)["limit"]
            codes.append(set_limit.main(["asha@example.com", "default"]))
    finally:
        set_limit.getpass.getpass, psycopg.connect = real_pass, real_connect
    said = out.getvalue()
    check("the command: sets it, says when there is no such account, puts it back", codes == [0, 1, 0] and three == 3 and shown(asha)["limit"] == 100 and "3 AI calls a day" in said
          and "No account has that email address" in said and "usual daily limit" in said, (codes, three, said))
    check("... signs in as the owner of the tables and does not show the password", {o["user"] for o in opened} == {"ast_owner"} and "typed-password" not in said)
    for bad in ("-1", "3.5", "many", "", "9999999999"):
        try:
            set_limit.number(bad)
            check(f"{bad!r} is not a number of calls", False)
        except argparse.ArgumentTypeError:
            check(f"{bad!r} is not a number of calls", True)
    def as_app():
        with database.transaction(asha.user_id) as c:
            c.execute("UPDATE users SET daily_call_limit = 9999")
    try:
        as_app()
        check("the app itself cannot change a limit", False)
    except psycopg.errors.InsufficientPrivilege:
        check("the app itself cannot change a limit", True)

    print("\n== the database stops in the middle of a question ==")
    reset()
    url = os.environ["AST_DATABASE_URL"]

    def stop():
        database.close()
        os.environ["AST_DATABASE_URL"] = "postgresql://ast_app@127.0.0.1:1/none"
    during["look"] = stop
    r = ask(asha)
    check("the plain sentence about the database, and no model is called", r["success"] is False and r["error"] == database.UNAVAILABLE and model["calls"] == 0, (r, model["calls"]))
    during["look"] = lambda: None
    r = asha.post("/rag/query", json={"docId": docs[asha.user_id], "filename": "n.txt", "query": "q"}, headers=H)
    check("the next question: the same sentence", r.status_code == 503 and r.json()["detail"] == database.UNAVAILABLE and model["calls"] == 0, r.text)
    database.close()
    os.environ["AST_DATABASE_URL"] = url
    check("when it is back, it goes on", ask(asha)["success"] and counted(asha) == 1 and lp.usage_stats()["calls"] == 1, counted(asha))
    try:
        lp.llm_chat_call("p")
        check("a call for nobody is refused, not made without counting", False)
    except lp.CannotCount as e:
        check("a call for nobody is refused, not made without counting", model["calls"] == 1 and "not clear who asked" in str(e), (model["calls"], str(e)))
    owner.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
