"""
test_model_limits.py - the calls to each model are counted by themselves, and no model gets more than its own limit.

On a throwaway PostgreSQL, with stand-ins for both providers. No real model is called.
  * two processes, 200 questions at the same moment, the start value of 90: exactly 90 are sent
  * the two main models do not share a limit; the backup is counted under its own name
  * a call that was turned down is given back, on the day it was counted, also after midnight
  * nothing left: the backup answers without the main model being asked, or the user is told in plain words and not charged

Run from the "AST 2.0" folder:   python -m tests.api.test_model_limits
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from tests.support.fake_ai import declared
from tests.support import signed

from security import sending  # noqa: E402

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def load():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
        from llm import llm_provider as lp
    for k in list(os.environ):       # api.py loads the developer's settings: nothing from them may reach a provider here
        if k.startswith(("GEMINI_", "FALLBACK_", "GROQ_", "LLM_USER_", "LLM_DAILY_", "LLM_MODEL_", "RATE_LIMIT_")):
            os.environ.pop(k)
    return api, lp


def asker(lp, user):
    from storage import owner
    from storage.space import personal

    def ask(model, i=0):
        with owner.acting_for(personal(user)), sending.rules(sending.Rules()):
            try:
                return lp._call(declared(f"q{i}"), 0.1, model)
            except lp.resilience.UserFacingError as e:
                return str(e)
    return ask


def child(user: str, folder: str):
    _, lp = load()
    os.environ["LLM_USER_DAILY_LIMIT"] = "0"
    made = []
    lp._call_groq = lambda prompt, *a, **k: made.append(1) or "ok"
    ask = asker(lp, user)
    lp.usage_stats()
    open(os.path.join(folder, f"ready-{os.getpid()}"), "w").close()
    until = time.monotonic() + 60
    while not os.path.exists(os.path.join(folder, "go")):
        if time.monotonic() > until:
            raise SystemExit("never told to start")
        time.sleep(0.005)
    with ThreadPoolExecutor(8) as pool:
        said = list(pool.map(lambda i: ask(lp._CHAT_MODEL, i), range(100)))
    print("RESULT " + json.dumps({"made": len(made), "refused": said.count(lp.MODEL_USED_UP)}))


def main():
    db = signed.database()
    api, lp = load()
    from llm import resilience as rs
    asha = signed.client(api)
    ben = asha.another("ben")
    root = db.connect("ast_owner", autocommit=True)
    sent = lambda: dict(root.execute("SELECT model, calls FROM usage_models WHERE calls > 0").fetchall())
    charged = lambda: root.execute("SELECT coalesce(sum(calls), 0) FROM usage_daily").fetchone()[0]

    def clean():
        rs.reset_breakers()
        for table in ("usage_all", "usage_daily", "usage_models"):
            root.execute(f"DELETE FROM {table}")

    print("== two processes at the same moment ==")
    folder = tempfile.mkdtemp(prefix="models_")
    both = [subprocess.Popen([sys.executable, "-m", "tests.api.test_model_limits", "child", who, folder], env={**os.environ, "PYTHONUTF8": "1"},
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8") for who in (asha.user_id, ben.user_id)]
    until = time.monotonic() + 90
    while len(os.listdir(folder)) < 2 and time.monotonic() < until and all(p.poll() is None for p in both):
        time.sleep(0.05)
    open(os.path.join(folder, "go"), "w").close()
    said = [p.communicate(timeout=120)[0] for p in both]
    got = [json.loads(line[7:]) for out in said for line in out.splitlines() if line.startswith("RESULT ")]
    if len(got) != 2:
        check("both processes finished", False, [s[-450:] for s in said])
        raise SystemExit(1)
    check("200 questions for one model: exactly 90 are sent", sum(g["made"] for g in got) == 90 and sent() == {lp._CHAT_MODEL: 90}, (got, sent()))
    check("... and the other 110 get the plain sentence and are not charged", sum(g["refused"] for g in got) == 110 and charged() == 90, (got, charged()))

    print("\n== each model by itself ==")
    main_does, asked = {"now": "ok"}, []

    class Busy(Exception):
        status_code = 429

    def groq(prompt, temperature, model, max_tokens):
        asked.append(model)
        if main_does["now"] == "turned down":
            raise Busy("Rate limit reached: requests per day (RPD). Please try again in 2h")
        if main_does["now"] == "broken":
            raise RuntimeError("500")
        return "main"
    lp._call_groq = groq
    ask = asker(lp, asha.user_id)
    check("the other main model still answers", ask(lp._CODE_MODEL) == "main" and sent()[lp._CODE_MODEL] == 1)
    check("how many are left is known for each", (lp.calls_left("chat"), lp.calls_left("code")) == (0, 89), (lp.calls_left("chat"), lp.calls_left("code")))
    stats = asha.get("/health")
    check("the administrator's figures name each model", lp.usage_stats()["models"] == {lp._CHAT_MODEL: 90, lp._CODE_MODEL: 1} and lp.usage_stats()["modelLimit"] == 90 and stats.status_code == 200, lp.usage_stats())
    os.environ.update(FALLBACK_LLM_BASE_URL="http://backup.invalid/v1", FALLBACK_LLM_API_KEY="k", FALLBACK_CODE_MODEL="b-code", FALLBACK_CHAT_MODEL="b-chat")
    backup_does = {"now": "backup"}

    def backup(*a, **k):
        if backup_does["now"] == "down":
            raise RuntimeError("500")
        return "backup"
    lp._call_fallback = backup
    asked.clear()
    check("nothing left and a backup: it answers, and the main model is not asked", ask(lp._CHAT_MODEL) == "backup" and not asked and sent()["b-chat"] == 1 and sent()[lp._CHAT_MODEL] == 90, (asked, sent()))
    clean()
    main_does["now"] = "turned down"
    check("turned down, the backup answers: it counts for the backup, not for the main model", ask(lp._CHAT_MODEL) == "backup" and sent() == {"b-chat": 1} and charged() == 1, (sent(), charged()))
    clean()
    main_does["now"] = "broken"
    check("a call that was sent and failed did reach the main model, so it stays counted", ask(lp._CHAT_MODEL) == "backup" and sent() == {lp._CHAT_MODEL: 1, "b-chat": 1}, sent())
    clean()
    backup_does["now"] = "down"
    ask(lp._CHAT_MODEL)
    check("both fail: the user is not charged, the models are", charged() == 0 and sent() == {lp._CHAT_MODEL: 1, "b-chat": 1}, (charged(), sent()))
    for k in ("FALLBACK_LLM_BASE_URL", "FALLBACK_LLM_API_KEY", "FALLBACK_CODE_MODEL", "FALLBACK_CHAT_MODEL"):
        os.environ.pop(k)

    print("\n== the limit, a closed circuit, midnight ==")
    clean()
    main_does["now"] = "ok"
    os.environ["LLM_MODEL_DAILY_LIMIT"] = "1"
    check("a limit of 1", [ask(lp._CODE_MODEL), ask(lp._CODE_MODEL)] == ["main", lp.MODEL_USED_UP] and charged() == 1)
    os.environ["LLM_MODEL_DAILY_LIMIT"] = "many"
    check("a setting that cannot be read is the start value", lp.model_cap() == 90)
    os.environ["LLM_MODEL_DAILY_LIMIT"] = "0"
    check("0 is no limit, and it is still counted", ask(lp._CODE_MODEL) == "main" and sent() == {lp._CODE_MODEL: 2} and lp.calls_left("code") is None, sent())
    os.environ["LLM_MODEL_DAILY_LIMIT"] = "2"
    breaker = rs.breaker("primary")
    breaker.record_failure(cooldown=0.01)
    time.sleep(0.05)
    check("nothing left while the provider is on trial: the trial is free for the next call", ask(lp._CODE_MODEL) == lp.MODEL_USED_UP and ask(lp._CHAT_MODEL) == "main", breaker.allow())
    os.environ.pop("LLM_MODEL_DAILY_LIMIT")
    clean()
    real, day = lp._today, {"now": "2030-05-01"}
    lp._today = lambda: day["now"]
    try:
        ask(lp._CODE_MODEL)

        def over_midnight(*a, **k):
            day["now"] = "2030-05-02"
            raise Busy("Rate limit reached: requests per day (RPD). Please try again in 2h")
        lp._call_groq = over_midnight
        ask(lp._CODE_MODEL)
        lp._call_groq = groq
        rs.reset_breakers()
        ask(lp._CODE_MODEL)
        each = {str(d): n for d, n in root.execute("SELECT day, calls FROM usage_models WHERE model = %s", (lp._CODE_MODEL,))}
        check("counted before midnight, turned down after it: yesterday gets it back, today is not touched", each == {"2030-05-01": 1, "2030-05-02": 1}, each)
        day["now"] = "2030-05-03"
        with open(lp._usage_path, "w", encoding="utf-8") as f:
            json.dump({"day": "2030-05-03", "calls": 89, "models": {lp._CODE_MODEL: 89}}, f)
        check("what tools run by hand counted today is taken over", [ask(lp._CODE_MODEL), ask(lp._CODE_MODEL)] == ["main", lp.MODEL_USED_UP])
    finally:
        lp._today = real
        if os.path.exists(lp._usage_path):
            os.remove(lp._usage_path)

    print("\n== tools run by hand ==")
    from jobs import ai_calls
    lp.set_counter(None)
    try:
        os.environ["LLM_MODEL_DAILY_LIMIT"] = "2"
        lp._usage.update(day="", calls=0, models={})
        check("they have the same limit, in the file", [ask(lp._CODE_MODEL) for _ in range(3)] == ["main", "main", lp.MODEL_USED_UP] and lp._read_file()["models"] == {lp._CODE_MODEL: 2}, lp._read_file())
        check("... and the call that was not made is not counted", lp._read_file()["calls"] == 2, lp._read_file())
        main_does["now"] = "turned down"
        os.environ["LLM_MODEL_DAILY_LIMIT"] = "5"
        ask(lp._CODE_MODEL)
        check("... nor one that was turned down", lp._read_file()["models"] == {lp._CODE_MODEL: 2}, lp._read_file())
        lp._usage.update(day="2000-01-01")
        check("... and a new day starts at zero", lp.calls_left("code") == 5)
    finally:
        os.environ.pop("LLM_MODEL_DAILY_LIMIT")
        ai_calls.count_in_the_database()
        main_does["now"] = "ok"
        rs.reset_breakers()

    print("\n== it cannot be counted ==")
    from auth import usage
    from storage import database
    clean()
    asked.clear()
    real = usage.take_model

    def down(*a):
        raise database.DatabaseUnavailable(database.UNAVAILABLE)
    usage.take_model = down
    try:
        check("no call without a count: the plain sentence, and the user gets the place back", ask(lp._CODE_MODEL) == database.UNAVAILABLE and not asked and charged() == 0, charged())
    finally:
        usage.take_model = real
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    child(*sys.argv[2:]) if sys.argv[1:2] == ["child"] else main()
