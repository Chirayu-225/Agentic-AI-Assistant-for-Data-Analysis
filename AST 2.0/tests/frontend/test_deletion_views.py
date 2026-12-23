"""
test_deletion_views.py - the Delete buttons, the confirmation and "Delete my data", rendered from the real TypeScript.

Run from the "AST 2.0" folder:   python -m tests.frontend.test_deletion_views     (needs Node and the web app's packages)
"""
import json
import os
import re
import shutil
import subprocess

from tests.frontend import test_history_views as pages

FAIL = []
SHOW = r"""
const lists = load("components/DatasetList"), dialog = load("components/DeleteDialog"), mine = load("components/DeleteMyData"), words = load("lib/deletion"), messages = load("lib/auth/messages");
const ds = { id: "a", name: "orders.csv", source: "upload", bytes: 10, rows: 1, columns: 1, versions: 1, createdAt: "2025-12-01T10:00:00+00:00", changedAt: "2025-12-01T10:00:00+00:00" };
const none = { opening: null, onOpen() {}, onDelete() {} };
const form = (typed, busy = false, stays = [], teams = [], choices = {}) => out(h(mine.DeleteForm, { goes: ["your account", "2 datasets", "1 document"], stays, teams, choices, typed, busy, onChoose() {}, onType() {}, onDelete() {}, onKeep() {} }));
process.stdout.write(JSON.stringify({
  dataset: out(h(lists.DatasetRows, { datasets: [ds], ...none })), document: out(h(docs.DocumentRows, { documents: [docRow()], ...none })),
  history: out(h(list.HistoryRows, { items: [row()], onDelete() {} })),
  table: out(h(lists.DatasetGroups, { groups: [{ documentId: "g", documentName: "r.pdf", total: 1, open: true, tables: [ds] }], openGroups: {}, onToggle() {}, ...none })),
  asking: out(h(dialog.default, { item: { kind: "datasets", id: "a", name: "<b>orders</b>.csv" }, onClose() {}, onDeleted() {} })),
  text: out(h(dialog.DeletionText, { goes: ["3 versions and 12 saved answers"], stays: ["The uploaded file itself, because copy.csv still uses it."] })),
  nothingStays: out(h(dialog.DeletionText, { goes: ["x"], stays: [] })),
  forAll: out(h(dialog.DeletionText, { goes: ["x"], stays: [], forEverybody: "This is deleted for everybody in the team. ben@example.com added it." })),
  settle: form("DELETE", false, ["What you added stays there."], [{ id: "t", name: "Sales <b>", members: [{ id: "p", email: "ben@example.com", role: "viewer" }] }]),
  settled: form("DELETE", false, [], [{ id: "t", name: "Sales", members: [{ id: "p", email: "ben@example.com", role: "viewer" }] }], { t: "p" }),
  teamForms: ["", "sales", "Sales"].map((typed) => out(h(load("components/DeleteTeam").DeleteTeamForm, { found: { success: true, name: "Sales", goes: ["2 datasets", "1 document"], members: ["3 other members lose it too."] }, typed, busy: false, onType() {}, onDelete() {}, onKeep() {} }))),
  start: out(h(mine.default)), empty: form(""), wrong: form("delete"), right: form("DELETE"), busy: form("DELETE", true),
  reach: words.NOT_REACHED, kinds: ["datasets", "documents", "history", "results", "constructor", "admin"].map(words.isKind),
  done: [messages.signInMessage("account-deleted"), messages.signInMessage("account-deleted-soon")],
}));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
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
    o = json.loads(r.stdout)
    words = lambda html: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    button = lambda html, text: re.search(r"<button[^>]*>" + text + "</button>", html)
    for name, label in {"dataset": "orders.csv", "document": "report.pdf", "history": "total revenue by region", "table": "orders.csv"}.items():
        check(f"a row of the list ({name}) has Open and Delete, and Delete says what it deletes", f'aria-label="Delete {label}"' in o[name] and f'aria-label="Open {label}"' in o[name], o[name])

    print("\n== the confirmation ==")
    check("it names the item, as text and never as page code, and says it cannot be undone", "Delete the dataset “ &lt;b&gt;orders&lt;/b&gt;.csv ”?" in re.sub(r"<!-- -->", " ", o["asking"])
          or "&lt;b&gt;orders&lt;/b&gt;.csv" in o["asking"] and "This cannot be undone." in o["asking"], o["asking"])
    check("nothing can be confirmed before it is known what goes", "disabled" in button(o["asking"], "Delete")[0] and "disabled" not in button(o["asking"], "Keep it")[0].replace("disabled:", ""), o["asking"])
    text = words(o["text"])
    check("it lists what goes and what stays", "THIS ALSO DELETES 3 versions and 12 saved answers THIS STAYS The uploaded file itself, because copy.csv still uses it." in text, text)
    check("... and leaves out an empty part", "THIS STAYS" not in o["nothingStays"])
    check("it says what deleting cannot reach: the AI provider, backups, downloads, the disk", all(any(w in n for n in o["reach"]) and all(n in text for n in o["reach"])
          for w in ("AI provider", "backups", "downloaded", "disk")), text)

    print("\n== delete my data ==")
    check("the page shows one button first", button(o["start"], "Delete my data") and "Type" not in o["start"], o["start"])
    text = words(o["empty"])
    check("the form says what is removed, that it is final, and what is kept", "Removes your account, 2 datasets and 1 document. This cannot be undone." in text.replace("  ", " ") and "Two things are kept" in text, text)
    check("... and what it cannot reach", all(n in text for n in o["reach"]))
    pressable = lambda html, t: "disabled=" not in button(html, t)[0]
    check("the button works only when DELETE was typed", [pressable(o[k], "Delete everything") for k in ("empty", "wrong", "right")] == [False, False, True])
    check("... and only once", not pressable(o["busy"], "Deleting everything..."))
    check("a team without another owner: the choice comes first, by name, and nothing goes before it is made", not pressable(o["settle"], "Delete everything") and pressable(o["settled"], "Delete everything")
          and "ben@example.com becomes its owner" in words(o["settle"]) and "Delete the team for everybody" in o["settle"] and "Sales &lt;b&gt;" in o["settle"] and "What you added stays there." in o["settle"], o["settle"])
    check("deleting a team: its exact name, what goes and who loses it", [pressable(f, "Delete the team") for f in o["teamForms"]] == [False, False, True]
          and "with 2 datasets, 1 document. This cannot be undone. 3 other members lose it too." in words(o["teamForms"][0].replace("<!-- -->", "")), words(o["teamForms"][0]))
    check("in a team the confirmation says that it goes for everybody", "This is deleted for everybody in the team. ben@example.com added it. THIS ALSO DELETES" in words(o["forAll"]), words(o["forAll"]))
    check("the sign-in page says that it is done, as good news", all(m["tone"] == "info" and m["text"].startswith("Your account") for m in o["done"]), o["done"])
    check("only the four kinds of items are known", o["kinds"] == [True] * 4 + [False] * 2, o["kinds"])
    everything = " ".join(words(v) for v in o.values() if isinstance(v, str))
    check("no names from the code", not re.search(r"dataset_|_id|uuid|null|undefined|\[object|erasure|chroma", everything, re.I), everything)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
