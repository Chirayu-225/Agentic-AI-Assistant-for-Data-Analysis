"""
test_outside_views.py - the owner's switch and the access tokens on the pages, from the real TypeScript.

  * only an owner can change the switch; it says where results go, and that allowing more asks again for files with much personal data
  * a token is asked for only where it is allowed; the warnings are there before it is made; it is shown as text, once
  * the list shows what a program may do, until when, and when it was last used

Run from the "AST 2.0" folder:   python -m tests.frontend.test_outside_views     (needs Node and the web app's packages)
"""
import json
import os
import shutil
import subprocess

from tests.frontend import test_history_views as pages

FAIL = []
SHOW = r"""
const panel = load("components/OutsideProgramsPanel"), sw = load("components/OutsideSwitchForm");
const change = (more) => out(h(sw.default, { saved: "off", mayChange: true, noAi: false, busy: false, onSave() {}, ...more }));
const settings = load("lib/outsideSettings");
const bridge = { python: "C:\\Users\\O'Neil\\AST outside\\venv\\Scripts\\python.exe", script: "C:\\Users\\O'Neil\\AST outside\\bridge.py", installed: true, port: 8000 };
const found = { success: true, items: [], outside: "figures", level: "standard", mayCompute: true, mostDays: 90 };
const form = (more) => out(h(panel.NewProgramForm, { found: { ...found, ...more }, workspace: "the team “Sales <b>”", busy: false, onMake() {} }));
const items = [{ id: "1", name: "Helper <i>", team: "Sales", rights: ["read", "compute"], expiresAt: "2027-01-22T10:00:00+00:00", lastUsedAt: null },
  { id: "2", name: "Other", team: null, rights: ["documents"], expiresAt: "2027-01-22T10:00:00+00:00", lastUsedAt: "2026-12-24T10:00:00+00:00" }];
process.stdout.write(JSON.stringify({
  owner: change({}), member: change({ mayChange: false }), noAi: change({ noAi: true }),
  form: form({}), text: form({ outside: "figures_and_text" }), viewer: form({ mayCompute: false }), strict: form({ level: "strict", outside: "figures_and_text" }), off: form({ outside: "off" }), none: form({ level: "no_ai" }),
  token: out(h(panel.TokenShown, { token: "ast_out_<b>x", bridge, onDone() {} })), missing: out(h(panel.ConnectSteps, { token: "t", bridge: { ...bridge, installed: false } })),
  json: settings.settingsText("ast_out_x", bridge), json2: settings.settingsText("ast_out_x", { ...bridge, port: 8100 }, "3100"), command: settings.addCommand("ast_out_x", bridge, "3000"), list: out(h(panel.ProgramList, { items, busy: false, onEnd() {} })), empty: out(h(panel.ProgramList, { items: [], busy: false, onEnd() {} })),
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(pages.WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    script = pages.HARNESS[:pages.HARNESS.index("process.stdout.write")] + SHOW
    r = subprocess.run([node, "-", pages.WEB], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the views render under Node", r.returncode == 0, r.stderr[-1500:])
    if r.returncode:
        raise SystemExit(1)
    page = {name: html.replace("<!-- -->", "") for name, html in json.loads(r.stdout).items()}
    print("== how to connect ==")
    python, script = (f"C:\\Users\\O'Neil\\AST outside\\{p}" for p in ("venv\\Scripts\\python.exe", "bridge.py"))
    now, other = json.loads(page["json"]), json.loads(page["json2"])
    check("the settings start this folder's bridge with the token", now == {"mcpServers": {"ai-data-assistant": {"command": python, "args": [script], "env": {"AST_OUTSIDE_TOKEN": "ast_out_x"}}}}, now)
    check("... and name the ports only when they are not the usual ones", other["mcpServers"]["ai-data-assistant"]["env"] == {"AST_OUTSIDE_TOKEN": "ast_out_x", "AST_PORT": "8100", "AST_WEB_PORT": "3100"}, other)
    shell = shutil.which("powershell")
    if shell:                           # what PowerShell makes of the command: a function in the place of the program shows its parts
        told = subprocess.run([shell, "-NoProfile", "-Command", "function claude { ConvertTo-Json -Compress @($args) }\n" + page["command"]], capture_output=True, text=True, encoding="utf-8", timeout=60)
        check("PowerShell passes the command on whole", json.loads(told.stdout or "[]") == ["mcp", "add", "--scope", "user", "--env", "AST_OUTSIDE_TOKEN=ast_out_x", "--transport", "stdio", "ai-data-assistant", "--", python, script], told.stdout + told.stderr)
    check("the full command is on the page, for both programs", all(w in page["token"] for w in ("CLAUDE DESKTOP", "CLAUDE CODE", "bridge.py", "claude mcp add", "history")))
    check("it says when the bridge is not installed", "not installed yet" in page["missing"] and "not installed yet" not in page["token"])

    print("== the owner's switch ==")
    check("three choices, and where results go", all(w in page["owner"] for w in ("Nothing", "Figures and text", "Results go to the AI program and to its provider", "cannot call them back")))
    check("an owner can save, the others see it locked", ">Save this choice</button>" in page["owner"] and ">Save this choice</button>" not in page["member"] and "<fieldset disabled" in page["member"])
    check("at No AI it says that nothing leaves now", "it gets nothing now" in page["noAi"] and "it gets nothing now" not in page["owner"])

    print("\n== asking for a token ==")
    check("where results go, that the token is readable, and strangers' files, before it is made", all(w in page["form"] for w in ("go to the AI program you choose and to its provider", "readable text", "give the AI orders")))
    check("a team's name is text", "Sales &lt;b&gt;" in page["form"] and "Sales <b>" not in page["form"])
    boxes = {k: page[k].count('type="checkbox"') for k in ("form", "text", "viewer", "strict")}
    check("only what would work is offered", boxes == {"form": 2, "text": 3, "viewer": 1, "strict": 1}, boxes)
    check("searching documents is not ticked by itself", page["text"].count('checked=""') == 2, page["text"].count('checked=""'))
    check("switched off, or No AI: no form, and where it is changed", all("<form" not in page[k] and 'href="/privacy"' in page[k] for k in ("off", "none")) and "No AI" in page["none"])
    check("the token is text, and it says that it is shown only now", "ast_out_&lt;b&gt;x" in page["token"] and "shown only now" in page["token"])

    print("\n== the list ==")
    check("name, workspace, rights, end and last use", all(w in page["list"] for w in ("Helper &lt;i&gt;", "Team “Sales”", "may look, calculate", "until 22 Jan 2027", "not used yet", "Personal workspace", "search documents", "last used 24 Dec 2026")), page["list"])
    check("each can be ended", page["list"].count("End access</button>") == 2 and "No program has access." in page["empty"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
