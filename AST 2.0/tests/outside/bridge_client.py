"""
bridge_client.py - plays the AI program for test_bridge.py, with the client of the mcp package. It runs in the bridge's own environment, not
in the app's.

    python bridge_client.py <the bridge's folder> <what: closed | fake | real>       prints one line of JSON
"""
import json
import os
import subprocess
import sys

import anyio

folder, what = sys.argv[1:3]
sys.path.insert(0, folder)
seen = {"connected": [], "written": [], "started": []}


def watch(event, args):
    if event == "socket.connect":
        seen["connected"].append(str(args[1][0]))
    elif event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+") and "__pycache__" not in str(args[0]):
        seen["written"].append(str(args[0]))
    elif event == "subprocess.Popen":
        seen["started"].append(str(args[0]))


import bridge  # noqa: E402
from mcp import Client, StdioServerParameters  # noqa: E402

INIT = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "old", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_data", "arguments": {}}}]


async def ask(client, name, **fields):
    r = await client.call_tool(name, fields)
    return {"error": bool(r.is_error), "text": r.content[0].text, "parts": len(r.content)}


async def in_memory(mode, calls):
    async with Client(bridge.server, mode=mode) as c:
        tools = (await c.list_tools()).tools
        return {"protocol": c.protocol_version, "instructions": c.instructions, "tools": {t.name: {"title": t.title, "description": t.description, "fields": t.input_schema,
                "reads": bool(t.annotations and t.annotations.read_only_hint)} for t in tools}, "calls": {k: await ask(c, *v[:1], **v[1]) for k, v in calls.items()}}


async def over_pipes(mode):
    how = StdioServerParameters(command=sys.executable, args=[os.path.join(folder, "bridge.py")], env={k: v for k, v in os.environ.items() if k.startswith("AST_") or k in ("SYSTEMROOT", "PATH")})
    async with Client(how, mode=mode) as c:
        return {"protocol": c.protocol_version, "tools": [t.name for t in (await c.list_tools()).tools], "call": await ask(c, "list_data")}


def by_hand():
    """An old client that knows nothing of the package, and a bridge in which something prints: what is on standard output?"""
    noisy = f"import sys; sys.path.insert(0, {folder!r}); import bridge, anyio, os\nold = bridge.ask\ndef ask(*a):\n    print('stray words'); os.write(1, b'more of them\\n'); return old(*a)\nbridge.ask = ask\nanyio.run(bridge.main)"
    p = subprocess.Popen([sys.executable, "-c", noisy], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    for m in INIT:
        p.stdin.write(json.dumps(m) + "\n")
        p.stdin.flush()
    lines = [p.stdout.readline() for _ in range(3)]
    p.stdin.close()
    rest = p.stdout.read()
    err = p.stderr.read()
    return {"lines": lines, "rest": rest, "stderr": err, "exit": p.wait(20)}


async def main():
    out = {}
    if what == "closed":
        out["memory"] = await in_memory("auto", {"call": ("list_data", {})})
    if what == "fake":
        bridge.WAIT_S = 1.5
        names = ("ok", "401", "403", "429", "422", "500", "503", "refused", "html", "huge", "slow", "moved", "list", "cut")
        calls = {n: ("list_data", {"search": n}) for n in names} | {"unknown": ("delete_everything", {}), "links": ("list_answers", {}), "answer": ("get_answer", {"type": "answer", "id": "1"}),
                                                                 "describe": ("describe_dataset", {"dataset_id": "1"}), "calculate": ("calculate", {"dataset_id": "1", "plan": {}}), "search": ("search_document", {"document_id": "1", "question": "x"})}
        sys.addaudithook(watch)
        out["memory"] = await in_memory("auto", calls)
        out["old"] = await in_memory("legacy", {"ok": calls["ok"]})
        token = os.environ.pop("AST_OUTSIDE_TOKEN")
        out["no_token"] = (await in_memory("auto", {"call": ("list_data", {})}))["calls"]["call"]
        os.environ["AST_OUTSIDE_TOKEN"] = "x\r\nHost: evil"
        out["bad_token"] = (await in_memory("auto", {"call": ("list_data", {})}))["calls"]["call"]
        os.environ["AST_OUTSIDE_TOKEN"], real = token, os.environ["AST_PORT"]
        os.environ["AST_PORT"] = "evil.example:80"
        out["port"] = bridge._port("AST_PORT", 8000)
        os.environ["AST_PORT"] = real
        out["seen"] = {k: sorted(set(v)) for k, v in seen.items()}
        out["pipes"], out["old_pipes"] = await over_pipes("auto"), await over_pipes("legacy")
        out["by_hand"] = by_hand()
    if what == "real":
        wanted = json.loads(os.environ["AST_CALLS"])
        out["memory"] = await in_memory("auto", wanted)
        out["pipes"] = await over_pipes("legacy")
    print("RESULT " + json.dumps(out), flush=True)


anyio.run(main)
