"""
test_team_views.py - the workspace in the address, the switch, the team page and the invitation, from the real TypeScript.

The most important check needs no page: every request the pages make goes through lib/ask.ts, which names the open workspace. One that
does not would quietly work in the personal workspace, for instance put a team's upload there.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_team_views     (needs Node and the web app's packages)
"""
import glob
import json
import os
import re
import shutil
import subprocess

from tests.frontend import test_history_views as pages

FAIL = []
ID = "0a1b2c3d-0000-4000-8000-00000000000f"
SHOW = r"""
const ID = "0a1b2c3d-0000-4000-8000-00000000000f";
STUBS["next/navigation"].usePathname = () => "/w/" + ID + "/history";
const address = load("lib/workspaceAddress"), { ask } = load("lib/ask"), space = load("components/OpenWorkspace"), panel = load("components/TeamPanel");
const Switch = load("components/WorkspaceSwitch").default, Notice = load("components/InvitationNotice").default, lists = load("components/DatasetList"), menu = load("components/AccountMenu");
const all = [{ id: "me", name: "Personal", kind: "personal", role: "owner" }, { id: ID, name: "Sales <b>", kind: "team", role: "editor" }];
const invitation = { id: "i", team: "Finance <i>", role: "viewer", invitedBy: "asha@example.com", expiresAt: "2026-01-06T10:00:00+00:00" };
const within = (e, more = {}) => out(h(space.OpenWorkspaceProvider, { value: { id: ID, team: true, name: "Sales <b>", mayChange: true, all, invitations: [], ...more } }, e));
const member = (o) => ({ id: "a", email: "asha@example.com", role: "owner", since: "2025-12-20T10:00:00+00:00", you: false, ...o });
const team = (role) => out(h(panel.TeamView, { busy: false, onChange() {}, team: { success: true, name: "Sales", kind: "team", role,
  members: [member({ you: role === "owner" }), member({ id: "b", email: "ben@example.com", role: "editor", you: role !== "owner" })], invitations: role === "owner" ? [{ id: "i", email: "cleo@example.com", role: "viewer", expiresAt: "2026-01-06T10:00:00+00:00" }] : [] } }));
const ds = { id: "a", name: "orders.csv", source: "upload", bytes: 10, rows: 1, columns: 1, versions: 1, createdAt: "2025-12-01T10:00:00+00:00", changedAt: "2025-12-01T10:00:00+00:00" };
const data = (more) => out(h(lists.DatasetRows, { datasets: [{ ...ds, ...more }], opening: null, onOpen() {} }));
const Sidebar = load("components/Sidebar").default, Join = load("components/MultiTableTab").default, adds = { onCsvUploaded() {}, onDocUploaded() {} };
const seen = [];
global.fetch = async (p, init) => (seen.push([p, init?.method ?? "GET", Object.fromEntries(new Headers(init?.headers).entries())]), {});
const from = (pathname, p, init) => { global.window = { location: { pathname } }; return ask(p, init); };
from("/w/" + ID + "/datasets", "/api/a", { method: "POST", headers: { "Content-Type": "x/y" } });
from("/w/" + ID, "/api/b"); from("/datasets", "/api/c"); from("/w/junk/datasets", "/api/d");
process.stdout.write(JSON.stringify({
  split: ["/", "/datasets", "/w/" + ID, "/w/" + ID.toUpperCase() + "/history/answer/1", "/w/junk/history", "/w/" + ID + "x/history", "/x/" + ID + "/history"].map(address.splitWorkspace),
  joined: [["", "/"], ["", "/history"], [ID, "/"], [ID, "/history"]].map(([w, p]) => address.inWorkspace(w, p)), asked: seen,
  link: within(h(space.WorkspaceLink, { href: "/history" }, "x")), plainLink: out(h(space.WorkspaceLink, { href: "/history" }, "x")),
  button: within(h(Switch)), none: out(h(Switch)), viewer: within(h(space.ViewerNotice), { mayChange: false }), editor: within(h(space.ViewerNotice)),
  sidebarViewer: within(h(Sidebar, adds), { mayChange: false }), sidebarEditor: within(h(Sidebar, adds)),
  joinViewer: within(h(Join, {}), { mayChange: false }), joinEditor: within(h(Join, {})),
  notice: within(h(Notice), { invitations: [invitation] }), noNotice: within(h(Notice)), owner: team("owner"), member: team("editor"),
  named: data({ addedBy: "ben@example.com" }), unnamed: data({}), answer: out(h(list.HistoryRows, { items: [row({ addedBy: "a former member" })] })),
  document: out(h(docs.DocumentRows, { documents: [docRow({ addedBy: "ben@example.com" })], opening: null, onOpen() {} })), page: within(h(list.default, { firstTab: "all", firstSearch: "" })),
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
    print("== no request forgets the workspace ==")
    bare = []
    for path in glob.glob(os.path.join(pages.WEB, "components", "**", "*.tsx"), recursive=True) + glob.glob(os.path.join(pages.WEB, "lib", "*.ts")):
        with open(path, encoding="utf-8") as f:
            text = re.sub(r"/\*.*?\*/|//[^\n]*", "", f.read(), flags=re.S)
        name = os.path.basename(path)
        if re.search(r"(?<![\w.])fetch\(|window\.fetch|sendBeacon|EventSource|WebSocket", text) and name not in ("ask.ts", "signOut.ts", "pythonClient.ts"):
            bare.append(name)
        if "XMLHttpRequest" in text and not re.search(r"splitWorkspace\(window\.location\.pathname\);\s*if \(workspace\) xhr\.setRequestHeader\(WORKSPACE_HEADER, workspace\)", text):
            bare.append(name)
        if re.search(r'<Link\b|router\.push\("|(?<!r\.)replaceState\(null, "", [`"]/', text) and name != "OpenWorkspace.tsx" and "landing" not in path:
            bare.append(name + " (a link)")
    check("every request goes through ask(), and every link through WorkspaceLink", not bare, bare)

    script = pages.HARNESS[:pages.HARNESS.index("process.stdout.write")] + SHOW
    r = subprocess.run([node, "-", pages.WEB], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the views render under Node", r.returncode == 0, r.stderr[-1500:])
    if r.returncode:
        raise SystemExit(1)
    o = json.loads(r.stdout)
    words = lambda html: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.replace("<!-- -->", ""))).strip()

    print("\n== the address ==")
    check("a workspace is taken from /w/<id>/ and from nothing else", [(s["workspace"], s["path"]) for s in o["split"]] == [("", "/"), ("", "/datasets"), (ID, "/"), (ID, "/history/answer/1"),
          ("", "/w/junk/history"), ("", f"/w/{ID}x/history"), ("", f"/x/{ID}/history")], o["split"])
    check("... and put back the same way", o["joined"] == ["/", "/history", f"/w/{ID}", f"/w/{ID}/history"], o["joined"])
    check("a request says which workspace the page shows, keeps its own headers, and says nothing on a personal page",
          o["asked"] == [["/api/a", "POST", {"content-type": "x/y", "x-workspace": ID}], ["/api/b", "GET", {"x-workspace": ID}], ["/api/c", "GET", {}], ["/api/d", "GET", {}]], o["asked"])
    check("a link stays in the workspace", f'href="/w/{ID}/history"' in o["link"] and 'href="/history"' in o["plainLink"])
    check("... and so do those of the lists", f'href="/w/{ID}/' in o["page"] or "Loading your history" in o["page"])

    print("\n== the pages ==")
    check("the switch names the open workspace, as text", "Sales &lt;b&gt;" in o["button"] and 'aria-haspopup="menu"' in o["button"] and o["none"] == "", o["button"])
    check("a viewer is told so, an editor sees nothing", "You are a viewer in Sales" in words(o["viewer"]) and o["editor"] == "")
    offered = lambda shown: [x for x in ("DATA INGEST", "ADD DATASET", "DOCUMENT", "Google Drive", "type=\"file\"") if x in shown]
    check("a viewer is offered nothing to add a file with, in the sidebar or on Join Datasets", offered(o["sidebarViewer"]) == [] == offered(o["joinViewer"]) and "BACKEND" in o["sidebarViewer"],
          (offered(o["sidebarViewer"]), offered(o["joinViewer"])))
    check("... an editor is", len(offered(o["sidebarEditor"])) >= 3 and "ADD DATASET" in o["joinEditor"], (offered(o["sidebarEditor"]), offered(o["joinEditor"])))
    check("an invitation says who, which team, which role and until when, with two buttons", "asha@example.com invites you to the team “Finance &lt;i&gt;” as viewer." in words(o["notice"]) and "ends on 6 Jan" in words(o["notice"])
          and len(re.findall(r">(Join|Decline)</button>", o["notice"])) == 2 and o["noNotice"] == "", words(o["notice"]))
    check("an owner can change roles, remove, invite, withdraw and rename", all(x in o["owner"] for x in ('aria-label="Role of ben@example.com"', 'aria-label="Remove ben@example.com"', 'aria-label="Leave this team"',
          'aria-label="Withdraw the invitation to cleo@example.com"', ">Invite</button>", ">Rename</button>")) and "No email is sent" in o["owner"])
    check("another member can only leave", ">Leave</button>" in o["member"] and not re.search(r"<select|<form|Remove ben|Remove asha|Withdraw", o["member"]), o["member"])
    check("who added it", "added by ben@example.com" in words(o["named"]) and "added by" not in o["unnamed"] and "added by ben@example.com" in words(o["document"]) and "asked by a former member" in words(o["answer"]))
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
