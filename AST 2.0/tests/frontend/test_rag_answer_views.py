"""
test_rag_answer_views.py - how a document answer is displayed, rendered from the web app's real TypeScript.

Checked:
  * the structured format: a lead line, a real list with bold labels, citations as chips that point at the passage
    with that number below the answer; no markdown symbols left
  * a narrow answer: short text with chips, no list
  * a plain paragraph, or any other shape: shown as text, never an error
  * HTML or script in the model's text is escaped text, never markup
  * insights use the same list style

Offline; skips when the web app, Node or its node_modules are not there.
Run from the "AST 2.0" folder:   python -m tests.frontend.test_rag_answer_views
"""
import json
import os
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))

HARNESS = r"""
const fs = require("fs");
const path = require("path");
const { createRequire } = require("module");
const web = process.argv[2];
const webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript");
const React = webRequire("react");
const { renderToStaticMarkup } = webRequire("react-dom/server");

function load(rel) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const mod = { exports: {} };
  const req = (n) => {
    if (n.startsWith("@/lib/")) return load(n.replace("@/", "") + ".ts");
    if (n.startsWith("@/components/")) return load(n.replace("@/", "") + ".tsx");
    return webRequire(n);
  };
  new Function("require", "module", "exports", out)(req, mod, mod.exports);
  return mod.exports;
}

const Display = load("components/RagResultDisplay.tsx").default;
const { parseRagAnswer } = load("lib/ragAnswer.ts");
const sources = [1, 2, 3].map((n) => ({ passage: n, text: "SOURCE-TEXT-" + n }));
const show = (text, extra = {}) =>
  renderToStaticMarkup(React.createElement(Display, { kind: "answer", text, sources, ...extra }));

const structured = [
  "This is the annual report of Alder Works [Passage 1].",
  "",
  "- **Main topics:** operations and costs [Passage 1] [Passage 2]",
  "- **Dates and numbers**: revenue rose 12% in FY2025 (Passage 2, Passage 3).",
  "* **Risks or concerns:** one supplier 【Passage 3】",
].join("\n");
const evil = '<script>window.pwned=1</script> <img src=x onerror="alert(1)">';

process.stdout.write(JSON.stringify({
  structured: show(structured),
  parsed: parseRagAnswer(structured),
  narrow: show("The deadline is 31 March 2026 [Passage 2]."),
  plain: show("This document is a report about operations. It covers costs and suppliers."),
  odd: show("## Heading\n\n1. first\n2. second\n\n| a | b |"),
  missing: show("- **Key details:** something [Passage 9]"),
  evilList: show("Lead " + evil + "\n- **" + evil + ":** " + evil + " [Passage 1]"),
  evilPlain: show(evil),
  figuresOk: show("Costs were 412 [Passage 1]", { figureCheck: { status: "found", missing: [] } }),
  figuresBad: show("Costs were $61.3 M and 9 [Passage 1]", { figureCheck: { status: "missing", missing: ["$61.3 M", "9"] } }),
  masked: show("Write to [REDACTED_EMAIL] [Passage 1]") + show("# Contact\n\ncall [REDACTED_INDIAN_MOBILE]"),
  insights: show("- **Cost risk:** one supplier, so renegotiate [Passage 2]", { kind: "insights" }),
}));
"""

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def chip_targets(html):
    """For each chip: (passage number on the chip, text of the passage its link points at)."""
    blocks = {i: body for i, body in re.findall(r'<details id="([^"]+)"[^>]*>(.*?)</details>', html, re.S)}
    out = []
    for href, number in re.findall(r'<a href="#([^"]+)" data-passage="(\d+)"', html):
        body = blocks.get(href, "")
        found = re.search(r"whitespace-pre-wrap\">(SOURCE-TEXT-\d)", body)
        out.append((int(number), found.group(1) if found else None))
    return out


def answer_part(html):
    return html.split("SOURCE PASSAGES")[0]


def main():
    node = shutil.which("node")
    if not os.path.exists(os.path.join(WEB, "components", "RagResultDisplay.tsx")):
        print("SKIP - the web app is not next to the Python service in this checkout")
        return
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the answer view renders under Node", r.returncode == 0, r.stderr[-2000:])
    if r.returncode != 0:
        raise SystemExit(1)
    o = json.loads(r.stdout)

    s = answer_part(o["structured"])
    check("structured: a lead line and a real list of 3 bullets",
          "annual report of Alder Works" in s and s.count("<li>") == 3 and "<ul" in s, s[:400])
    check("structured: bold labels", all(f">{x}: </strong>" in s for x in
          ("Main topics", "Dates and numbers", "Risks or concerns")), s[:600])
    check("structured: no markdown or citation symbols left in the text",
          "**" not in s and "(Passage" not in s and "[Passage" not in s and "【" not in s, s)
    check("structured: numbers and dates are unchanged", "revenue rose 12% in FY2025." in s, s)
    got = [b["passages"] for b in o["parsed"]["bullets"]]
    check("structured: each bullet keeps its own passages", got == [[1, 2], [2, 3], [3]], str(got))
    targets = chip_targets(o["structured"])
    check("chips: each links to the passage with its number",
          len(targets) == 6 and all(t == f"SOURCE-TEXT-{n}" for n, t in targets), str(targets))

    n = answer_part(o["narrow"])
    check("narrow: short text with its chip and no list",
          "The deadline is 31 March 2026." in n and "<li>" not in n and chip_targets(o["narrow"]) == [(2, "SOURCE-TEXT-2")], n)

    pl = answer_part(o["plain"])
    check("plain paragraph: displayed as it is, with no error",
          "This document is a report about operations. It covers costs and suppliers." in pl and "ERROR" not in pl, pl)
    odd = answer_part(o["odd"])
    check("another shape: still shown, with no error", all(x in odd for x in ("Heading", "first", "second")) and "ERROR" not in odd)
    check("a citation with no such passage is not a link", chip_targets(o["missing"]) == [] and "Passage 9" in o["missing"])

    for name in ("evilList", "evilPlain"):
        h = o[name]
        check(f"{name}: HTML and script are shown as text, not markup",
              "<script" not in h and "<img" not in h and "&lt;script&gt;" in h and "&lt;img" in h, h[:300])

    check("figures found: a small line, and no claim beyond that", "Figures found in the cited passages" in o["figuresOk"]
          and "not found" not in o["figuresOk"] and not re.search(r"verified|cross-checked", o["figuresOk"], re.I), o["figuresOk"][-900:])
    check("figures not found: named in a notice, and the answer is still shown",
          "These figures were not found in the cited passages: $61.3 M, 9" in o["figuresBad"] and "Costs were $61.3 M and 9" in o["figuresBad"]
          and not re.search(r"verified|cross-checked", o["figuresBad"], re.I), o["figuresBad"][-900:])
    check("no figure check: no line at all", "cited passages" not in o["narrow"])
    check("masked personal data is shown in words, not as a code", "[email hidden]" in o["masked"]
          and "[mobile number hidden]" in o["masked"] and "REDACTED" not in o["masked"], o["masked"][:400])

    i = answer_part(o["insights"])
    check("insights: the same bullet list and chips", "KEY INSIGHTS" in i and "<ul" in i and ">Cost risk: </strong>" in i
          and chip_targets(o["insights"]) == [(2, "SOURCE-TEXT-2")], i)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
