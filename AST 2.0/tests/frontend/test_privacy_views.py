"""
test_privacy_views.py - the Privacy page and the line that says what goes to the AI, from the real TypeScript.

  * every level says what is sent and what is off; only an owner can change anything
  * the line shows the sentence and the text of the backend, as text and not as markup
  * the button for a file with a lot of personal data is there only when a yes would help; marking is offered to editors, unmarking to owners

Run from the "AST 2.0" folder:   python -m tests.frontend.test_privacy_views     (needs Node and the web app's packages)
"""
import json
import os
import shutil
import subprocess

from tests.frontend import test_history_views as pages

FAIL = []
SHOW = r"""
const panel = load("components/PrivacyPanel"), line = load("components/SentToAi");
const saved = { success: true, level: "standard", backup: "not_high", highRisk: "ask", viewersDownload: false, mayChange: true, team: false, backupConfigured: true };
const form = (more) => out(h(panel.PrivacyForm, { saved: { ...saved, ...more }, workspace: "Sales <b>", busy: false, onSave() {} }));
const columns = [{ name: "region", private: false, marked: false, cleared: false }, { name: "email", private: true, marked: false, cleared: false },
  { name: "project", private: true, marked: true, cleared: false }, { name: "phone", private: false, marked: false, cleared: true }];
const sent = { success: true, level: "standard", allowed: true, why: "", canAllow: false, sentence: "Goes to the AI with a question: your question.", text: "- region (text): exactly one of '<b>x'", columns };
const sentLine = (more) => out(h(line.SentLine, { sent: { ...sent, ...more }, busy: false, onAllow() {}, onMark() {} }));
process.stdout.write(JSON.stringify({
  owner: form({}), member: form({ mayChange: false }), strict: form({ level: "strict" }), none: form({ level: "no_ai" }), team: form({ team: true }), noBackup: form({ backupConfigured: false }),
  plain: sentLine({}), editor: sentLine({ mayMark: true, mayClear: false }), top: sentLine({ mayMark: true, mayClear: true }),
  high: sentLine({ allowed: false, why: "Too much personal data.", canAllow: true }), refused: sentLine({ allowed: false, why: "Never sent.", canAllow: false }),
  noAi: sentLine({ level: "no_ai", allowed: false, why: "The privacy level of this workspace is No AI.", sentence: "Nothing goes to the AI from this workspace.", text: "", columns: [] }),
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
    print("== the Privacy page ==")
    check("all three levels, with what is off", all(w in page["owner"] for w in ("Standard", "Strict", "No AI", "Auto-Analyze, follow-ups and everything about documents are off", "Nothing goes to the AI.")))
    check("it says that a change cannot take back what was sent", "cannot take back what was sent before" in page["owner"])
    check("an owner has a button to save", ">Save</button>" in page["owner"])
    check("everybody else sees the settings, locked, and who can change them", ">Save</button>" not in page["member"] and "Only an owner of Sales &lt;b&gt;" in page["member"] and page["member"].count("<fieldset disabled") == 3, page["member"][:400])
    check("Strict says that the backup provider is never used, and offers no choice about it", "never used at this level" in page["strict"] and 'name="backup"' not in page["strict"])
    check("No AI has no further choices", 'name="backup"' not in page["none"] and 'name="highRisk"' not in page["none"])
    check("downloads of viewers are a question only in a team", "Viewers may download" in page["team"] and "Viewers may download" not in page["owner"])
    check("no backup provider is set up: it says so", "No backup provider is set up" in page["noBackup"] and "No backup provider is set up" not in page["owner"])

    print("\n== the line before the first AI step ==")
    check("the sentence, the text as text, and a way to the settings", "Goes to the AI with a question" in page["plain"] and "&lt;b&gt;x" in page["plain"] and "<b>x" not in page["plain"] and 'href="/privacy"' in page["plain"])
    check("each column says whether it is private and why", all(w in page["plain"] for w in ("private: recognised by its name", "private: marked by a person", "not private, says an owner")))
    check("nobody is offered what they may not do", "Mark as private" not in page["plain"] and "Not private</button>" not in page["plain"])
    check("an editor can mark, not unmark", page["editor"].count("Mark as private</button>") == 2 and "Not private</button>" not in page["editor"])
    check("an owner can do both", page["top"].count("Mark as private</button>") == 2 and page["top"].count("Not private</button>") == 2)
    check("a file with a lot of personal data: why, and the button", "Too much personal data." in page["high"] and "Allow the AI for this file</button>" in page["high"])
    check("... no button when a yes would not help", "Never sent." in page["refused"] and "Allow the AI" not in page["refused"])
    check("No AI: one sentence, said once", "Nothing goes to the AI from this workspace." in page["noAi"] and "The privacy level" not in page["noAi"] and "<details" not in page["noAi"])
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
