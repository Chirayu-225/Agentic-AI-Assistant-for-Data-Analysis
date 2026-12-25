"""
test_late_answers.py - an answer that comes after another file was opened is not shown under that file.

The page's own code (lib/useStillOpen.ts) in Node with a React of three lines, and a look at every place that shows an answer.
Run from the "AST 2.0" folder:   python -m tests.frontend.test_late_answers
"""
import json
import os
import re
import shutil
import subprocess

FAIL = []
WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))
HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], ts = createRequire(path.join(web, "package.json"))("typescript");
const out = ts.transpileModule(fs.readFileSync(path.join(web, "lib/useStillOpen.ts"), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
const kept = {}, react = { useRef: (v) => (kept.ref ??= { current: v }), useCallback: (f) => (kept.call ??= f) };
const mod = { exports: {} };
new Function("require", "module", "exports", out)(() => react, mod, mod.exports);
const draw = (what) => mod.exports.useStillOpen(what);
const alpha = { url: "a" }, beta = { url: "b" }, alphaAgain = { url: "a" };
const first = draw(alpha)(); draw(alpha);
const same = first();
const second = draw(beta)();
const answers = { same, other: first(), newest: second() };
draw(alphaAgain); answers.openedAgain = first();
process.stdout.write(JSON.stringify(answers));
"""


def check(label, ok, detail=""):
    print(f"[{'OK' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail and not ok else ""))
    if not ok:
        FAIL.append(label)


def after_the_answer(source: str, name: str) -> str:
    """What a function of a page does once the answer is there."""
    body = source[source.index(f"async function {name}("):]
    body = body[:body.index("\n  }\n")]
    return body[body.index("await ask("):]


def main():
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules")):
        print("SKIPPED - needs Node and the packages of the web app.")
        return
    done = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=60)
    check("the code of the page runs", done.returncode == 0, done.stderr[-500:])
    got = json.loads(done.stdout or "{}")
    check("an answer about the file that is open is shown", got.get("same") is True and got.get("newest") is True, str(got))
    check("an answer about the file from before is not", got.get("other") is False, str(got))
    check("nor when that file was opened again meanwhile: its page asks anew", got.get("openedAgain") is False, str(got))

    for file, names in (("CsvAnalysisTab", ("handleQuery", "handleConfirmClean", "reloadProfile")), ("DocumentIntelligenceTab", ("handleAsk", "handleGetInsights")), ("MultiTableTab", ("handleRunQuery",))):
        with open(os.path.join(WEB, "components", file + ".tsx"), encoding="utf-8") as f:
            source = f.read().replace("\r\n", "\n")
        for name in names:
            after = after_the_answer(source, name)
            stop = re.search(r"if \(!still\(\)\) return;", after)
            loose = [line.strip() for m in re.finditer(r"(?m)^.*\bset[A-Z]\w*\(.*$", after) for line in [m.group()]
                     if "still()" not in line and not (stop and stop.start() < m.start())]
            check(f"{file}, {name}: looks whether the page still shows the same before it shows anything", "set" in after and not loose, str(loose))

    print("\n" + "=" * 70)
    if FAIL:
        print(f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
        raise SystemExit(1)
    print("DONE - all checks passed.")


if __name__ == "__main__":
    main()
