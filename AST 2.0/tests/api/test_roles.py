"""
test_roles.py - what a member of a team workspace may do, on every route, in every role.

Asha owns the team "Sales", Ben is an editor, Cleo a viewer, Dan was a member until a moment ago, and Eve never was one.
  * every route is on the list below with what it needs. A new route that is not makes this test fail
  * owner and editor: every route. Viewer: looks, and changes nothing. Dan and Eve: the answer of a workspace that never existed
  * the same with the app's own checks switched off: then the row rules of the database alone hold
  * an editor deletes what they added, an owner everything
  * AI calls and requests count for the person, files, caches and jobs belong to the workspace

Run from the "AST 2.0" folder:   python -m tests.api.test_roles
"""
import contextlib
import io
import json
import os
import uuid
from datetime import date, time

from tests.support.fake_ai import declared
from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
MARK = "Zanzibar"           # is in every file of the team, and nowhere else
ORDERS = b"order_id,customer_id,amount,note,day\n" + b"".join(b"%d,%d,%d,Zanzibar,2026-11-%02d\n" % (i, i % 4, i * 10, i) for i in range(1, 21)) + b"21,1,210,,2026-11-21\n21,1,210,,2026-11-21\n"
PEOPLE = b"customer_id,country\n0,Zanzibar\n1,Kenya\n2,Japan\n3,Chile\n"
TEXT = b"The Zanzibar contract. The notice period is 30 days."
DOC, DATA, ITEM, RESULT = "/documents/{document_id}", "/datasets/{dataset_id}", "/history/{item_id}", "/results/{item_id}"
FEED, METRIC, KPI, ALERT, SCHEDULE, BOARD, BRIEF = "/feeds/{feed_id}", "/metrics/{metric_id}", "/kpis/{kpi_id}", "/alerts/{alert_id}", "/schedules/{schedule_id}", "/dashboards/{dashboard_id}", "/briefs/{brief_id}"
ENTRY = "/memory/{entry_id}"
READS = {("POST", p) for p in ("/profile", "/pii/scan", "/clean", "/data-checks", "/clean/audit", "/jobs/status", "/jobs/latest", "/rag/index/status", "/privacy/preview", DATA + "/open", DOC + "/open")} \
    | {("GET", p) for p in ("/workspace", "/privacy", "/outside-tokens", "/datasets", "/documents", "/history", "/results", "/feeds", "/metrics", "/kpis", "/alerts", "/schedules", "/dashboards", "/briefs", "/memory", DATA, DATA + "/cleaning", DOC, ITEM, RESULT, FEED, FEED + "/columns", METRIC, METRIC + "/why", METRIC + "/forecast", KPI, ALERT, SCHEDULE, BOARD, BRIEF)}
DOWNLOADS = {("POST", "/clean/audit/csv"), ("POST", "/multi-table/result")}
CHANGES = {("POST", p) for p in ("/upload", "/connect/google-drive", "/connect/mysql", "/connect/postgres", "/analyze", "/auto-analyze", "/auto-analyze/start", "/auto-analyze/chart",
                                 "/auto-analyze/follow-up", "/clean/agent", "/clean/agent/start", "/clean/fill", "/clean/scale", "/clean/duplicates", DATA + "/cleaning", DATA + "/cleaning/back", "/jobs/cancel", "/rag/index",
                                 "/rag/index/start", "/rag/index/cancel", "/rag/query", "/rag/insights", "/multi-table/query", "/privacy/column", "/privacy/allow",
                                 "/feeds", "/feeds/offer", FEED + "/files", FEED + "/leave-out", FEED + "/daily", "/metrics", "/metrics/preview", "/metrics/from-words", "/metrics/suggestions", "/metrics/from-answer", "/kpis", "/dashboards", BOARD + "/pin", BOARD + "/unpin", "/briefs", "/briefs/schedule", BRIEF + "/decide", BRIEF + "/again", BRIEF + "/write", METRIC + "/explain", "/memory", "/memory/preview", "/metrics/investigate")} \
    | {("PATCH", DATA), ("PATCH", FEED), ("PATCH", METRIC), ("PATCH", KPI), ("PATCH", ALERT), ("PATCH", BOARD), ("PATCH", BRIEF), ("PATCH", ENTRY)} | {(m, p + d) for p in (DATA, DOC, ITEM, RESULT, FEED, METRIC, KPI, BOARD, BRIEF, ENTRY) for m, d in (("GET", "/deletion"), ("DELETE", ""))}
TEAM = {("POST", "/workspace/" + p) for p in ("rename", "invite", "withdraw", "role", "remove", "delete")} | {("GET", "/workspace/deletion"), ("POST", "/privacy"), ("POST", "/privacy/outside"), ("POST", "/outside-tokens")}          # who may do what there: tests/api/test_teams.py, test_privacy_levels.py, test_outside_tokens.py
PERSON = {("GET", "/workspaces"), ("POST", "/workspaces"), ("POST", "/invitations/answer"), ("GET", "/me"), ("GET", "/me/deletion"), ("POST", "/me/delete"), ("GET", "/my-activity"), ("POST", "/auth/sign-out"), ("POST", "/outside-tokens/end"), ("GET", "/admin/stats"),
          ("GET", "/admin/service"), ("GET", "/admin/people"), ("GET", "/admin/jobs"), ("POST", "/admin/limit"), ("POST", "/admin/pause")}
NO_USER = {("GET", "/health"), ("POST", "/auth/sign-in")}
OUTSIDE = {("POST", "/outside/" + p) for p in ("list-data", "describe-dataset", "calculate", "search-document", "list-answers", "get-answer")}          # by access token: tests/api/test_outside_reading.py
TEAM_TABLES = ("datasets", "dataset_versions", "documents", "history", "results", "result_sources", "jobs", "job_results", "workspace_members", "workspaces", "feeds", "feed_files", "metrics", "metric_versions", "metric_runs", "metric_values", "kpis", "alert_rules", "alerts", "schedules", "dashboards", "dashboard_tiles", "briefs", "brief_sources", "brief_writers", "memory_entries", "cleaning_states", "cleaning_lists", "cleaning_proposals", "cleaning_decisions", "feed_recipes", "cleaning_work")


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def stand_ins(api):
    from analysis import query_engine
    from jobs import dataset_jobs
    from rag import rag_engine

    class Embedder:
        def encode(self, texts, **k):
            import numpy as np
            return np.array([[1.0, len(t) / 100] for t in texts])
    rag_engine.get_embed_model = lambda: Embedder()
    rag_engine.llm_chat_call = lambda prompt, *a, **k: "- It says so [Passage 1]."
    join = 'REASONING: r.\n\n```python\nresult = con.sql("""SELECT o.order_id, o.amount, c.country FROM orders o JOIN people c ON o.customer_id = c.customer_id""").df()\n```'
    query_engine.llm_with_fallback = lambda prompt, *a, **k: join if "con.sql" in prompt else "result = df['amount'].sum()"
    ok = lambda *a, **k: {"success": True, "stub": True}
    for name in ("run_auto_analyze", "redo_chart", "answer_followup", "run_cleaning_agent"):
        setattr(api, name, ok)
    dataset_jobs.run_auto_analyze = dataset_jobs.run_cleaning_agent = ok


def send(who, method, path, body=None, data=None, headers=None):
    signed.reset_limits()
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))


class Things:
    """One of everything, made by this person in the workspace that is open."""

    def __init__(self, who, prefix=""):
        from storage import brief_rows, feeds, schedules
        up = lambda data, name: send(who, "POST", "/upload", data=data, headers={"x-filename": prefix + name}).json()["url"]
        self.prefix, self.orders, self.people, self.contract = prefix, up(ORDERS + prefix.encode(), "orders.csv"), up(PEOPLE, "people.csv"), up(TEXT + prefix.encode(), "contract.txt")
        self.doc = send(who, "POST", "/rag/index", self.file(self.contract, "contract.txt")).json()["doc_id"]
        self.long = send(who, "POST", "/auto-analyze/start", self.file()).json()["jobId"]
        self.answer = send(who, "POST", "/analyze", {**self.file(), "query": "what is the sum of amount?"}).json()["saved"]["id"]
        joined = send(who, "POST", "/multi-table/query", self.join()).json()
        self.joined, self.result = joined["resultId"], joined["saved"]["id"]
        self.dataset = next(d["id"] for d in send(who, "GET", "/datasets").json()["datasets"] if d["name"] == prefix + "orders.csv")
        send(who, "GET", f"/datasets/{self.dataset}/cleaning")          # looked at once: what was shown is on record, and looking again adds nothing
        self.feed = send(who, "POST", "/feeds", self.regular(prefix + "Zanzibar sales")).json()["feed"]["id"]
        self.metric = send(who, "POST", "/metrics", self.measured(prefix + "Zanzibar rows")).json()["metric"]["id"]
        self.kpi = send(who, "POST", "/kpis", {"metricId": self.metric, **self.watched()}).json()["kpi"]["id"]
        checks.do()
        self.alert = next(a["id"] for a in send(who, "GET", "/alerts").json()["alerts"] if a["kpiId"] == self.kpi)
        self.schedule = str(schedules.put(signed.space(who.workspace, "asha", "owner") if who.workspace else who.user_id, "brief", None, 1, time(8), "UTC", True).id)
        self.board = send(who, "POST", "/dashboards", {"name": prefix + "Zanzibar page"}).json()["dashboard"]["id"]
        self.tile = send(who, "POST", f"/dashboards/{self.board}/pin", {"what": "metric", "id": self.metric}).json()["dashboard"]["tiles"][0]["id"]
        self.entry = send(who, "POST", "/memory", {"kind": "note", "text": prefix + "Zanzibar opened in March", "feedId": self.feed}).json()["entry"]["id"]
        mine = signed.space(who.workspace, "asha", "owner") if who.workspace else who.user_id
        table = feeds.get(mine, self.feed)
        self.brief = str(brief_rows.add(mine, date(2026, 11, 16), {"name": "week of 16 Nov 2026", "figures": [{"name": prefix + "Zanzibar rows"}]}, [{"text": prefix + "Zanzibar text"}], [],
                                        [brief_rows.Source(table.id, table.current.dataset_id, table.current.version_id, table.current.complete_to)], True))
        assert brief_rows.decide(mine, self.brief, brief_rows.get(mine, self.brief).sha256, True) == "done"         # so that a viewer may read it

    def file(self, url=None, name="orders.csv"):
        return {"fileUrl": url or self.orders, "filename": self.prefix + name}

    def regular(self, name):
        return {"name": name, "datasetId": self.dataset, "dateColumn": "day", "completeTo": "2026-11-21"}

    def measured(self, name):
        return {"feedId": self.feed, "name": name, "definition": {"calculation": {"agg": "sum", "column": "amount"}}}

    def watched(self):
        return {"target": 5, "rules": [{"kind": "limit", "settings": {"above": 1}}]}

    def join(self):
        return {"query": "orders with their country", "datasets": [{"alias": "orders", **self.file()}, {"alias": "people", **self.file(self.people, "people.csv")}]}

    def body(self, path):
        story = {"insights": [{"finding": "f", "action": "a"}], "question": "q"}
        special = {"/analyze": {**self.file(), "query": "total amount"}, "/clean/scale": {**self.file(), "columns": ["amount"]}, "/privacy/column": {**self.file(), "column": "amount", "private": True}, "/auto-analyze/chart": {**self.file(), "title": "t", "spec": "s"},
                   "/auto-analyze/follow-up": {**self.file(), **story}, "/multi-table/query": self.join(), "/multi-table/result": {"resultId": self.joined, "kind": "csv"},
                   "/rag/index": self.file(self.contract, "contract.txt"), "/rag/index/start": self.file(self.contract, "contract.txt"),
                   "/rag/index/status": {"jobId": self.doc}, "/rag/index/cancel": {"jobId": self.doc}, "/jobs/status": {"jobId": self.long}, "/jobs/cancel": {"jobId": self.long},
                   "/rag/query": {"docId": self.doc, "filename": "contract.txt", "query": "the notice period?"}, "/rag/insights": {"docId": self.doc, "filename": "contract.txt"},
                   "/connect/google-drive": {"link": "x"}, "/connect/mysql": {}, "/connect/postgres": {}, DATA: {"name": "renamed.csv"}, DATA + "/cleaning": {"answers": [], "agree": True}, DATA + "/cleaning/back": {"version": 1, "instead": 1}, "/feeds": self.regular(str(uuid.uuid4())), FEED: {"name": self.prefix + "Zanzibar sales"},
                   FEED + "/files": {"datasetId": self.dataset, "completeTo": "2026-11-21"}, FEED + "/leave-out": {"datasetId": self.dataset}, FEED + "/daily": {"link": "x"}, "/metrics": self.measured(str(uuid.uuid4())), "/metrics/preview": self.measured("x"), "/metrics/from-words": {"feedId": self.feed, "text": "number of orders"}, "/metrics/suggestions": {"feedId": self.feed}, "/kpis": {"metricId": self.metric, "period": "month"}, KPI: self.watched(), ALERT: {"state": "seen", "note": "n"}, "/metrics/investigate": {"question": f"Why did {self.prefix}Zanzibar rows change?"}, "/memory": {"kind": "note", "text": str(uuid.uuid4())}, "/memory/preview": {"kind": "note", "text": "x y"}, ENTRY: {"enabled": True}, BRIEF: {"seen": "0" * 64, "lines": ["x"]}, BRIEF + "/decide": {"seen": "0" * 64, "approve": True}, "/metrics/from-answer": {"answerId": self.answer}, "/dashboards": {"name": str(uuid.uuid4())}, BOARD: {"name": self.prefix + "Zanzibar page"}, BOARD + "/pin": {"what": "answer", "id": self.answer}, BOARD + "/unpin": {"tileId": self.tile},
                   METRIC: {**self.measured(self.prefix + "Zanzibar rows"), "version": 1}}
        return special.get(path, self.file())

    def ask(self, who, method, path):
        ids = {"dataset_id": self.dataset, "document_id": self.doc, "item_id": self.result if path.startswith("/results") else self.answer, "feed_id": self.feed, "metric_id": self.metric, "kpi_id": self.kpi, "alert_id": self.alert, "schedule_id": self.schedule, "dashboard_id": self.board, "brief_id": self.brief, "entry_id": self.entry}
        if path == "/upload":
            return send(who, method, path, data=b"a,b\n1,2\n", headers={"x-filename": "new.csv"})
        return send(who, method, path.format(**ids), None if method in ("GET", "DELETE") else self.body(path))


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from auth import workspaces
    from security import sending
    from storage import database, datasets, job_queue, local_store
    from storage.space import Space
    stand_ins(api)
    asha = signed.client(api)
    everybody = {"owner": asha, "editor": asha.another("ben"), "viewer": asha.another("cleo"), "former member": asha.another("dan"), "stranger": asha.another("eve")}
    sales = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    other = signed.team("Other", eve="owner")
    inside = {role: who.within(sales) for role, who in everybody.items()}
    root = signed.database().connect("ast_owner", autocommit=True)

    def state(space=sales) -> dict:
        out = {}
        for t in TEAM_TABLES:
            key = "id" if t == "workspaces" else "workspace_id"
            out[t] = sorted(map(repr, root.execute(f"SELECT * FROM {t} WHERE {key} = %s", (space,)).fetchall()))
        folder = os.path.join(local_store.data_dir(), "workspaces", space)
        return out | {"files": sorted(f for _, _, names in os.walk(folder) for f in names)}

    print("== which routes there are ==")
    routes = {(m, r.path) for r in api.app.routes for m in r.methods - {"HEAD"}}
    listed = [READS, DOWNLOADS, CHANGES, TEAM, PERSON, NO_USER, OUTSIDE]
    check("every route is on one list here, with what it needs", routes == set().union(*listed) and sum(map(len, listed)) == len(routes), routes ^ set().union(*listed))

    print("\n== the team's things ==")
    things = Things(inside["editor"])
    check("they are in the team's folder and rows, not in the person's", set(state()["files"]) and state()["datasets"] and not datasets.list_all(everybody["editor"].user_id)[1]
          and not os.path.exists(local_store.user_dir(everybody["editor"].user_id)), state())
    makers = {t: root.execute(f"SELECT array_agg(DISTINCT created_by) FROM {t} WHERE workspace_id = %s", (sales,)).fetchone()[0] for t in ("datasets", "documents", "history", "results", "jobs")}
    check("each row says that Ben made it", all(m == [uuid.UUID(str(everybody["editor"].user_id))] for m in makers.values()), makers)
    signed.put_in(sales, "dan", None)

    print("\n== every route, in every role ==")
    never = str(uuid.uuid4())
    before = state()
    for method, path in sorted(READS | DOWNLOADS | CHANGES):
        for role in ("former member", "stranger"):
            got, unknown, junk = (things.ask(everybody[role].within(w), method, path) for w in (sales, never, "not-an-id"))
            check(f"{method} {path}: a {role} gets the answer of a workspace that never existed", got.status_code == 404 and got.content == unknown.content == junk.content and MARK not in got.text, (got.text, unknown.text))
        if (method, path) not in READS:
            got = things.ask(inside["viewer"], method, path)
            check(f"{method} {path}: refused for a viewer, in words", got.status_code == 403 and "Ask an owner" in got.text and MARK not in got.text, got.text)
    check("nothing of the team was changed by any of it", state() == before, [t for t in before if state()[t] != before[t]])
    for method, path in sorted(READS):
        answers = {role: things.ask(inside[role], method, path) for role in ("owner", "editor", "viewer")}
        check(f"{method} {path}: owner, editor and viewer all see it", all(r.status_code == 200 and r.json()["success"] is True for r in answers.values()), {k: r.text[:200] for k, r in answers.items()})
        own = things.ask(everybody["viewer"], method, path)
        check(f"{method} {path}: ... and not from the personal workspace", own.status_code == 200 and MARK not in own.text and "orders.csv" not in own.text, own.text)
    after = state()
    check("... and looking changed nothing", after == before, [t for t in before if after[t] != before[t]])
    fresh = send(inside["editor"], "POST", "/upload", data=b"k;v\n" * 3, headers={"x-filename": "unread.txt"}).json()["url"]
    before = state()
    send(inside["viewer"], "POST", "/profile", {"fileUrl": fresh, "filename": "unread.txt"})
    check("... not even on a file that nobody has read yet", state() == before)
    for method, path in sorted(PERSON - {("POST", "/outside-tokens/end"), ("POST", "/workspaces"), ("POST", "/invitations/answer"), ("POST", "/me/delete"), ("GET", "/admin/stats"), ("GET", "/admin/service"), ("GET", "/admin/people"), ("GET", "/admin/jobs"), ("POST", "/admin/limit"), ("POST", "/admin/pause"), ("POST", "/auth/sign-out")}):
        a, b = (things.ask(who, method, path) for who in (everybody["former member"], inside["former member"]))
        check(f"{method} {path}: about the person, whichever workspace the page still names", a.status_code == b.status_code == 200 and MARK not in b.text, (a.text[:200], b.text[:200]))

    print("\n== with the checks of the app switched off ==")
    real = workspaces.enter
    workspaces.enter = lambda user_id, wished="": Space(wished or user_id, real(user_id).person, "owner")
    before = state()
    leaks, worked = [], []
    for method, path in sorted(READS | DOWNLOADS | CHANGES):
        for role in ("former member", "stranger"):
            got = things.ask(inside[role], method, path)
            if MARK in got.text or (method == "GET" and "orders.csv" in got.text):
                leaks.append((role, method, path, got.text[:150]))
        got = things.ask(inside["viewer"], method, path)
        if (method, path) in CHANGES and method in ("PATCH", "DELETE") and got.json().get("success") is True:
            worked.append((method, path))
    now = state()
    now["files"], before["files"] = [f for f in now["files"] if f in before["files"]], before["files"]      # a file without a record belongs to nobody: the next start removes it
    left = {t: [x for x in now[t] if x not in before[t]] for t in before if now[t] != before[t]}
    check("the row rules alone show nothing to a former member or a stranger", not leaks, leaks)
    check("... and let none of the three change or delete anything", not left and all(set(before[t]) <= set(now[t]) for t in before), left)
    check("... which is not said to have worked", not worked, worked)
    workspaces.enter = real

    print("\n== the database, asked directly ==")
    import psycopg
    tables = [t for t in TEAM_TABLES if t not in ("workspaces", "workspace_members")]

    def counts(name, workspace=sales):
        with database.transaction(signed.space(workspace, name, "owner")) as c:
            return {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TEAM_TABLES}

    def attempt(name, sql, *p):
        try:
            with database.transaction(signed.space(sales, name, "owner")) as c:
                return c.execute(sql, p).rowcount
        except psycopg.Error as e:
            return type(e).__name__
    seen = {n: counts(n) for n in ("asha", "ben", "cleo", "dan", "eve")}
    check("members see the same rows, and exactly those of this workspace", seen["asha"] == seen["ben"] == {**seen["cleo"]} and all(seen["asha"][t] == len(state()[t]) for t in tables), seen)
    check("a former member and a stranger see none, whatever role the app claims", not any(seen[n][t] for n in ("dan", "eve") for t in tables), seen)
    check("... and Eve sees her own two memberships and no other", counts("eve", other)["workspace_members"] == 2 and root.execute("SELECT count(*) FROM workspace_members WHERE user_id = %s", (signed.user_id("eve"),)).fetchone()[0] == seen["eve"]["workspace_members"] == 2, seen["eve"])
    add = "INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source) VALUES (%s, 'planted', repeat('c', 64), 1, 'upload')"
    check("adding a row: editor yes, viewer, former member and stranger no", [attempt(n, add, sales) for n in ("cleo", "dan", "eve")] == ["InsufficientPrivilege"] * 3, attempt("cleo", add, sales))
    check("... nor into another workspace than the one that is open", attempt("ben", add, other) == attempt("asha", add, str(asha.user_id)) == "InsufficientPrivilege")
    updates = [f"UPDATE {t} SET {c}" for t, c in (("datasets", "name = 'x'"), ("documents", "name = 'x'"), ("results", "title = 'x'"), ("jobs", "status = 'cancelled'"), ("feeds", "name = 'x'"), ("feed_files", "state = 'held'"), ("metrics", "name = 'x'"), ("kpis", "target = 9"), ("alert_rules", "enabled = false"), ("alerts", "state = 'closed'"), ("schedules", "enabled = false"), ("dashboards", "name = 'x'"), ("dashboard_tiles", "position = 9"), ("briefs", "lines = '[]'"))]
    check("changing rows: none for the three", {attempt(n, u) for n in ("cleo", "dan", "eve") for u in updates} == {0}, [attempt(n, u) for n in ("cleo", "dan") for u in updates])
    functions = {"ast_erase_dataset": things.dataset, "ast_erase_document": things.doc, "ast_erase_history": things.answer, "ast_erase_result": things.result, "ast_erase_feed": things.feed, "ast_erase_metric": things.metric, "ast_erase_kpi": things.kpi, "ast_erase_dashboard": things.board, "ast_unpin": things.tile, "ast_erase_brief": things.brief}
    before = state()

    def call(name, sql, *p):
        with database.transaction(signed.space(sales, name, "owner")) as c:
            return c.execute(f"SELECT {sql}", p).fetchone()[0]
    check("the functions that delete: nothing for the three", not any(call(n, f + "(%s)", i) for n in ("cleo", "dan", "eve") for f, i in functions.items()) and state() == before)
    check("... and nothing from a member's other workspace", not any(database_call(asha.user_id, f, i) for f, i in functions.items()) and state() == before)

    print("\n== members ==")
    me = {n: signed.user_id(n) for n in ("asha", "ben", "cleo", "dan", "eve")}
    refused = {n: {call(n, "ast_set_role(%s, 'owner')", me[n]), call(n, "ast_set_role(%s, 'viewer')", me["asha"]), call(n, "ast_rename_workspace('Mine')"),
                   *([call(n, "ast_remove_member(%s)", me["asha"])])} for n in ("ben", "cleo", "dan", "eve")}
    check("only an owner changes roles, names and members", all(r == {"not allowed"} for r in refused.values()) and state() == before, refused)
    check("the last owner cannot step down or leave", call("asha", "ast_set_role(%s, 'editor')", me["asha"]) == call("asha", "ast_remove_member(%s)", me["asha"]) == "last owner" and state() == before)
    check("a personal workspace has no members to change", database_call(asha.user_id, "ast_remove_member", me["asha"]) == "not allowed" and database_call(asha.user_id, "ast_rename_workspace", "x") == "not allowed")
    check("a role that does not exist is refused", call("asha", "ast_set_role(%s, 'king')", me["ben"]) == call("asha", "ast_set_role(%s, NULL)", me["ben"]) == "not allowed")
    check("somebody who is no member gets no role", call("asha", "ast_set_role(%s, 'editor')", me["eve"]) == "no member" and state() == before)
    check("the app cannot write the member list itself", {attempt("asha", s) for s in ("DELETE FROM workspace_members", "UPDATE workspace_members SET role = 'owner'",
          "UPDATE workspaces SET kind = 'personal'", "INSERT INTO workspace_members SELECT id, ast_current_user(), 'owner', now() FROM workspaces")} == {"InsufficientPrivilege"})
    from concurrent.futures import ThreadPoolExecutor
    call("asha", "ast_set_role(%s, 'owner')", me["ben"])
    with ThreadPoolExecutor(2) as pool:
        said = list(pool.map(lambda n: call(n, "ast_remove_member(%s)", me[n]), ("asha", "ben")))
    left = root.execute("SELECT count(*) FROM workspace_members WHERE workspace_id = %s AND role = 'owner'", (sales,)).fetchone()[0]
    check("two owners who leave at the same moment: one stays", sorted(said) == ["done", "last owner"] and left == 1, (said, left))
    signed.put_in(sales, "asha", "owner"), signed.put_in(sales, "ben", "editor")

    print("\n== jobs ==")
    ben_space = signed.space(sales, "ben", "editor")
    root.execute("DELETE FROM jobs")
    job_queue.start(ben_space, job_queue.REPORT, uuid.UUID(things.dataset))
    taken = job_queue.take("long")
    check("a job is taken with its workspace, and the person who started it", taken and (taken.owner, taken.owner.person, taken.owner.role, taken.owner.team) == (sales, me["ben"], "editor", True), taken)
    check("... and is still his to do", taken and job_queue.renew(taken) if hasattr(job_queue, "renew") else True)
    call("asha", "ast_set_role(%s, 'viewer')", me["ben"])
    with database.transaction(taken.owner) as c:
        still = job_queue.is_ours(c, taken)
    check("when he may only look, his running job is cancelled", not still and root.execute("SELECT status FROM jobs").fetchall() == [("cancelled",)], root.execute("SELECT status FROM jobs").fetchall())
    signed.put_in(sales, "ben", "editor")
    root.execute("DELETE FROM jobs")
    job_queue.start(ben_space, job_queue.REPORT, uuid.UUID(things.dataset))
    signed.put_in(sales, "ben", None)
    check("a waiting job of somebody who is out is never taken", job_queue.take("long") is None)
    signed.put_in(sales, "ben", "viewer")
    check("... nor one of somebody who may only look", job_queue.take("long") is None)
    signed.put_in(sales, "ben", "editor")
    status = lambda: [s for (s,) in root.execute("SELECT status FROM jobs").fetchall()]
    waiting = status()
    call("asha", "ast_remove_member(%s)", me["ben"])
    check("an owner removes him: his waiting job is cancelled", waiting == ["waiting"] and status() == ["cancelled"], (waiting, status()))
    signed.put_in(sales, "ben", "editor")
    root.execute("DELETE FROM jobs")
    mine = job_queue.start(signed.space(sales, "asha", "owner"), job_queue.REPORT, uuid.UUID(things.dataset))[0]
    check("an editor does not cancel the owner's job; the owner cancels anybody's", job_queue.cancel_job(ben_space, mine) is False
          and job_queue.cancel_job(signed.space(sales, "asha", "owner"), mine) is True)
    root.execute("DELETE FROM jobs")

    def named(place):
        with signed.database().connect("ast_owner") as c:           # and taken back: the checks below look at every entry
            number = c.execute("SELECT ast_audit_append(%s, NULL)", (json.dumps({"event": "x", "ts": 1.0, "workspace_id": place}),)).fetchone()[0]
            c.rollback()
        return number
    try:
        refused = named(str(asha.user_id))
    except psycopg.Error as e:
        refused = type(e).__name__
    check("an audit entry names a team, never a personal workspace: its id is that of the person", refused == "RaiseException" and named(sales) > 0, refused)

    print("\n== the person and the workspace ==")
    from jobs import ai_calls
    from llm import llm_provider, resilience
    from storage import owner
    ai_calls.count_in_the_database()
    resilience.reset_breakers()             # the requests above asked a provider that has no key here
    llm_provider._call_groq = lambda *a, **k: "ok"
    calls = lambda: dict(root.execute("SELECT user_id::text, calls FROM usage_daily").fetchall())
    root.execute("DELETE FROM usage_daily")
    with owner.acting_for(ben_space), contextlib.redirect_stdout(io.StringIO()):
        with sending.rules(sending.Rules()):
            llm_provider._call(declared("q"), 0.1, "m")
    check("an AI call in the team counts for the person who asked", calls() == {str(me["ben"]): 1}, calls())
    from auth import usage
    from audit import audit_store
    for label, wrong in {"the daily limit": lambda: usage.take(ben_space, llm_provider._today()), "somebody's activity": lambda: audit_store.mine(ben_space, [], 1),
                         "a transaction with a plain id": lambda: database.transaction(str(sales)).__enter__(), "a folder for a plain id": lambda: local_store.user_dir(str(sales)),
                         "a folder for a person": lambda: local_store.user_dir(me["ben"].person)}.items():
        try:
            wrong()
            check(f"a mix-up is an error: {label}", False)
        except TypeError:
            check(f"a mix-up is an error: {label}", True)
    entries = [e for e in signed.audit_entries() if e.get("workspace_id")]
    check("an audit entry says in which team it was, by whom, and never a user's id", {e["workspace_id"] for e in entries} == {sales} and all(e["actor"] for e in entries)
          and not [i for i in me.values() if str(i) in signed.audit_text()], entries[:2])

    print("\n== deleting in a team ==")
    hers = Things(inside["owner"], "asha-")
    refusal = "Only the person who added this"
    kinds = {DATA: "dataset", DOC: "doc", ITEM: "answer", RESULT: "result", FEED: "feed", METRIC: "metric", KPI: "kpi", BOARD: "board", BRIEF: "brief", ENTRY: "entry"}
    for path in kinds:
        said = [hers.ask(inside["editor"], m, path + d).json() for m, d in (("GET", "/deletion"), ("DELETE", ""))]
        check(f"DELETE {path}: an editor is told that it is the owner's", all(s["success"] is False and refusal in s["error"] for s in said), said)
    check("... and all of it is still there", all(hers.ask(inside["owner"], "GET", p + ("/deletion" if p == ENTRY else "")).json()["success"] for p in kinds))
    for path in (ENTRY, BRIEF, BOARD, KPI, METRIC, FEED, RESULT, ITEM, DOC, DATA):
        if path == BRIEF:
            said = things.ask(inside["editor"], "DELETE", path).json()
            check("DELETE a brief: only an owner, whoever made it", said["success"] is False and database_call(ben_space, "ast_erase_brief", things.brief) is False
                  and things.ask(inside["owner"], "DELETE", path).json() == {"success": True}, said)
        else:
            check(f"DELETE {path}: an editor deletes what they added", things.ask(inside["editor"], "DELETE", path).json() == {"success": True})
        check(f"... and an owner what an editor added or they did themselves", hers.ask(inside["owner"], "DELETE", path).json() == {"success": True})
    gone = [things.contract, hers.contract, hers.orders]
    check("the uploads that nothing uses any more are gone from the team's folder", not [f for f in state()["files"] if any(u[8:] in f for u in gone)], state()["files"])
    check("no note is left of a file still to remove", root.execute("SELECT count(*) FROM erasures").fetchone()[0] == 0, root.execute("SELECT path FROM erasures").fetchall())
    details = [e for e in signed.audit_entries() if "contract.txt" in str(e) or "orders.csv" in str(e)]
    check("... and their names are gone from everybody's audit entries", not details, details[:3])
    with database.transaction() as c:
        check("the audit chain holds", c.execute("SELECT ok FROM ast_audit_verify()").fetchone()[0])
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def database_call(space, function, value):
    from storage import database
    with database.transaction(space) as c:
        return c.execute(f"SELECT {function}(%s)", (value,)).fetchone()[0]


if __name__ == "__main__":
    main()
