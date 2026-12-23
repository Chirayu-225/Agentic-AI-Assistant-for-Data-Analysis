"""
test_bridge.py - the bridge between an AI program and this app, "AST outside/" (docs/design/mcp-a2a.md, step X4).

  * always: it imports nothing from the app and names no other address; the tools are the approved ones; every package has a fixed version and hash
  * with the mcp package's own client, in memory and over pipes, new and older protocol: tools, results, every kind of error in one sentence
  * nothing but protocol messages on standard output, also when something prints; no connection except to 127.0.0.1; no file is written
  * the app is not running; no token; and once with the real backend

The live part needs the bridge's environment ("AST outside/venv", or the Python named in AST_OUTSIDE_PYTHON). Without it this test counts as
skipped, after the checks that always run.

Run from the "AST 2.0" folder:   python -m tests.outside.test_bridge
"""
import ast
import contextlib
import http.server
import io
import json
import os
import re
import subprocess
import sys
import threading
import time

FAIL = []
APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BRIDGE = os.path.join(os.path.dirname(APP), "AST outside")
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = "ast_out_" + "t" * 43
PORT = 8100
asked = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def python() -> str:
    for p in (os.environ.get("AST_OUTSIDE_PYTHON", ""), os.path.join(BRIDGE, "venv", "Scripts", "python.exe"), os.path.join(BRIDGE, "venv", "bin", "python")):
        if p and os.path.exists(p):
            return p
    return ""


def play(what: str, **env) -> dict:
    """The proxies are a trap: a bridge that uses them would send the token there."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("AST_") and not k.endswith("_API_KEY")}
    r = subprocess.run([python(), "-B", os.path.join(HERE, "bridge_client.py"), BRIDGE, what], capture_output=True, text=True, encoding="utf-8", timeout=110, stdin=subprocess.DEVNULL,
                       env={**clean, "AST_OUTSIDE_TOKEN": TOKEN, "AST_PORT": str(PORT), "HTTP_PROXY": "http://127.0.0.2:9", "http_proxy": "http://127.0.0.2:9", "PYTHONUTF8": "1", **env})
    line = [x for x in r.stdout.splitlines() if x.startswith("RESULT ")]
    if not line:
        raise RuntimeError((r.stdout + r.stderr)[-1500:])
    return json.loads(line[0][7:])


class Fake(http.server.BaseHTTPRequestHandler):
    """Answers as the app does, and as something broken would."""

    def do_POST(self):
        fields = json.loads(self.rfile.read(int(self.headers["content-length"])))
        asked.append((self.path, dict(self.headers), fields))
        word = fields.get("search", "ok")
        status, body = {
            "401": (401, {"detail": "ended"}), "403": (403, {"detail": "a web page"}), "429": (429, {"detail": "wait 12 seconds"}), "422": (422, {"detail": [{"loc": ["secret place"]}]}),
            "500": (500, {"error": "Traceback in C:/secret"}), "503": (503, {"detail": "database not available"}), "refused": (200, {"success": False, "error": "switched off"}),
            "html": (200, "<html>secret</html>"), "huge": (200, {"success": True, "x": "y" * 1_100_000}), "moved": (302, {"success": True}), "list": (200, ["secret"]), "cut": (200, '{"success": tr'),
        }.get(word, (200, {"success": True, "page": "/w/1/datasets", "datasets": [{"name": "Grüße.csv", "page": "/evil"}]}))
        if self.path.endswith("list-answers"):
            body = {"success": True, "answers": [{"page": "/w/1/history/answer/2"}, {"page": "https://evil.example/"}], "page": "/w/1/history", "page_number": 1}
        if word == "slow":
            time.sleep(2.5)
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        with contextlib.suppress(OSError):
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "http://127.0.0.3:9/take")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def log_message(self, *a):
        pass


def always():
    print("== what is in the files ==")
    code = {n: open(os.path.join(BRIDGE, n), encoding="utf-8").read() for n in ("bridge.py", "tools.py")}
    names = {(getattr(n, "module", None) or a.name).split(".")[0] for c in code.values() for n in ast.walk(ast.parse(c)) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    check("it imports only the package and the standard library", names <= {"http", "json", "os", "sys", "functools", "anyio", "mcp", "tools"}, names)
    check("... and is a folder of its own", sorted(n for n in os.listdir(BRIDGE) if n not in ("venv", "__pycache__")) == ["bridge.py", "requirements.txt", "tools.py"], os.listdir(BRIDGE))
    hosts = set(re.findall(r"https?://([^/{:\"]+)|(\d+\.\d+\.\d+\.\d+)", "\n".join(code.values())))
    check("the only addresses in it are this computer", {a or b for a, b in hosts} == {"localhost", "127.0.0.1"}, hosts)
    space = {}
    exec(code["tools.py"], space)
    approved = json.load(open(os.path.join(HERE, "approved_tools.json"), encoding="utf-8"))
    now = {"name": space["NAME"], "instructions": space["INSTRUCTIONS"], "tools": {k: list(v) for k, v in space["TOOLS"].items()}}
    check("names, descriptions and fields are the approved ones", now == approved, [k for k in now["tools"] if now["tools"][k] != approved["tools"].get(k)] or "the rest")
    check("... and are fixed texts: nothing is put into them", not re.search(r"\.format\(|\bf[\"']|%s|os\.environ|open\(", code["tools.py"]))
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    routes = {r.path for r in api.app.routes if r.path.startswith("/outside/")}
    check("every tool has its route in the app, and every route its tool", {v[1] for v in space["TOOLS"].values()} == routes, routes)
    for name, (_, path, _, fields) in space["TOOLS"].items():
        route = next(r for r in api.app.routes if r.path == path)
        model = route.body_field.field_info.annotation.model_json_schema()
        check(f"{name}: the same fields as the app", set(model["properties"]) == set(fields["properties"]) and set(model.get("required", [])) == set(fields["required"]) and fields["additionalProperties"] is False, model)
    need = [x for x in open(os.path.join(BRIDGE, "requirements.txt"), encoding="utf-8").read().replace("\\\n", " ").splitlines() if x and not x.startswith("#")]
    check("every package has one exact version and its hashes", len(need) > 10 and all(re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][0-9a-z.]*( +--hash=sha256:[0-9a-f]{64})+", x.strip()) for x in need), need[:2])
    mine = open(os.path.join(APP, "requirements.txt"), encoding="utf-8").read().lower()
    check("the app itself does not need the package", not re.search(r"^mcp\b", mine, re.M))
    return approved


def main():
    approved = always()
    if not python():
        print(f"\n{len(FAIL)} FAILURE(S): {FAIL}" if FAIL else "")
        print("SKIPPED the live part: the bridge's environment is not installed (README, \"Outside AI programs\")")
        raise SystemExit(1 if FAIL else 77)
    text = lambda r: r["text"]

    print("\n== the app is not running ==")
    r = play("closed")["memory"]["calls"]["call"]
    check("one sentence says so", r == {"error": True, "text": "The app is not running on this computer. Start it, then try again.", "parts": 1}, r)

    print("\n== with a stand-in for the app ==")
    http.server.ThreadingHTTPServer.allow_reuse_address = False
    fake = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    try:
        out = play("fake")
    finally:
        fake.shutdown()
        fake.server_close()
    new, c = out["memory"], out["memory"]["calls"]
    check("a client of the newest and one of the older protocol see the same tools", new["tools"] == out["old"]["tools"] and new["protocol"] > out["old"]["protocol"], (new["protocol"], out["old"]["protocol"]))
    check("... which are the approved ones, marked as reading only when they are", {k: [v["title"], v["description"], v["fields"]] for k, v in new["tools"].items()} == {k: [v[0], v[2], v[3]] for k, v in approved["tools"].items()}
          and {k for k, v in new["tools"].items() if not v["reads"]} == {"calculate"} and new["instructions"] == approved["instructions"])
    said = json.loads(text(c["ok"]))
    check("a result arrives whole, with the link to the page", said == {"page": "http://localhost:3000/w/1/datasets", "datasets": [{"name": "Grüße.csv", "page": "/evil"}]} and not c["ok"]["error"], c["ok"])
    said = json.loads(text(c["links"]))
    check("only the app's own paths become links", said["answers"] == [{"page": "http://localhost:3000/w/1/history/answer/2"}, {"page": "https://evil.example/"}], said)
    check("each tool asks its own route", {p for p, *_ in asked} == {v[1] for v in approved["tools"].values()}, {p for p, *_ in asked})
    check("each request carries the token and names no web page", all(h.get("Authorization") == f"Bearer {TOKEN}" and h["Host"] == f"127.0.0.1:{PORT}" and not {"Origin", "Referer"} & set(h) for _, h, _ in asked))
    expected = {"401": "ended", "403": "a web page", "429": "wait 12 seconds", "503": "database not available", "refused": "switched off", "422": "The app did not accept these fields. Look at the description of the tool and try again.",
                "slow": "The app took too long to answer. Ask for less, or open the app.", "unknown": "There is no such tool."} | {n: "The app could not answer. Try again in a moment, or open the app." for n in ("500", "html", "huge", "moved", "list", "cut")}
    wrong = {k: c[k] for k, v in expected.items() if text(c[k]) != v or not c[k]["error"]}
    check(f"{len(expected)} kinds of failure: one plain sentence each, no detail", not wrong, wrong)
    check("without a token, or with one that is none, it asks nobody", text(out["no_token"]) == text(out["bad_token"]) == "There is no access token in the settings of this program. Make one on the Account page of the app.", out["no_token"])
    check("the port is a number and nothing else", out["port"] == 8000)
    check("it connects to 127.0.0.1 only, also with a proxy set and when it is sent elsewhere", out["seen"]["connected"] == ["127.0.0.1"], out["seen"])
    check("it writes no file and starts no program", out["seen"]["written"] == [] == out["seen"]["started"], out["seen"])
    for k in ("pipes", "old_pipes"):
        check(f"started as an AI program does ({k}): tools and a result", sorted(out[k]["tools"]) == sorted(approved["tools"]) and "Grüße.csv" in text(out[k]["call"]), out[k])
    hand = out["by_hand"]
    messages = [json.loads(x) for x in hand["lines"]]
    check("standard output holds protocol messages and nothing else, also when something prints", [m["id"] for m in messages] == [1, 2, 3] and hand["rest"] == "" and "stray words" in hand["stderr"] and "more of them" in hand["stderr"], hand)
    check("a client from 2024 is answered in its protocol", messages[0]["result"]["protocolVersion"] == "2024-11-05" and "Grüße.csv" in messages[2]["result"]["content"][0]["text"], messages[0])
    check("it ends when the AI program closes the pipe, and the token is in no output", hand["exit"] == 0 and TOKEN not in json.dumps(out), hand["exit"])

    print("\n== with the real app ==")
    from tests.support import signed, signing
    signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
        import uvicorn
    H = {"x-service-secret": signing.SERVICE_SECRET}
    asha = signed.client(api, "asha")
    with contextlib.redirect_stdout(io.StringIO()):
        url = asha.post("/upload", content=b"region,amount\nNorth,5\nSouth,7\n", headers={**H, "x-filename": "sales.csv"}).json()["url"]
        asha.post("/privacy/preview", headers=H, json={"fileUrl": url, "filename": "sales.csv"})
        asha.post("/privacy/outside", headers=H, json={"outside": "figures"})
        token = asha.post("/outside-tokens", headers=H, json={"name": "Test", "rights": ["read", "compute"], "days": 7}).json()["token"]
        from storage import datasets
        which = str(datasets.list_all(asha.user_id)[0][0].id)
        server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT, log_level="critical", lifespan="off"))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        until = time.monotonic() + 30
        while not server.started and t.is_alive() and time.monotonic() < until:
            time.sleep(0.05)
        calls = {"list": ("list_data", {}), "describe": ("describe_dataset", {"dataset_id": which}), "answers": ("list_answers", {}), "answer": ("get_answer", {"type": "answer", "id": which}), "extra": ("list_data", {"workspace": "x"}),
                 "calculate": ("calculate", {"dataset_id": which, "plan": {"select": [{"agg": "sum", "column": "amount", "as": "total"}]}})}
        try:
            out = play("real", AST_OUTSIDE_TOKEN=token, AST_CALLS=json.dumps(calls))
            ended = play("real", AST_CALLS=json.dumps({"x": calls["list"]}))
        finally:
            server.should_exit = True
            t.join(20)
    c = out["memory"]["calls"]
    check("the list, the columns and the answers come through", "sales.csv" in text(c["list"]) and [x["name"] for x in json.loads(text(c["describe"]))["columns"]] == ["region", "amount"] and json.loads(text(c["answers"]))["total"] in (0, 1) and "sales.csv" in text(out["pipes"]["call"]), c)
    said = json.loads(text(c["calculate"]))
    check("a calculation comes through, with a link that opens it", said["rows"] == [[12]] and said["page"].startswith("http://localhost:3000/history/result/"), said)
    check("a wrong id and a wrong field are refused", "no such saved answer" in text(c["answer"]) and "did not accept" in text(c["extra"]), c)
    from auth import outside_tokens
    check("a wrong token gets the app's sentence", ended["memory"]["calls"]["x"] == {"error": True, "text": outside_tokens.NOT_ACCEPTED, "parts": 1}, ended["memory"]["calls"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
