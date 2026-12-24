"""
test_plain_wording.py - text a user can read never contains developer language.

Reads the source of both halves of the app and collects the strings that can reach the screen:
  backend    values of error / message / summary / reason / basis / ... keys, the text of exceptions whose message is
             shown as it is, notes and log lines of the cleaning report, and constants named like messages
  frontend   every text node and string in app/, components/ and lib/, parsed with the web app's own TypeScript
and fails on an UPPER_SNAKE_CASE name, an "=1" or "=0" flag, a file path or file name of ours, "Traceback", or (backend)
an exception pasted into a message. It lists each offender with its file and line.

Not checked, on purpose: code panels the user opens (ShowWork shows code and errorDetail), prompts, server log lines,
comments, and the user's own column names, which are data and not in the source.

Run from the "AST 2.0" folder:   python -m tests.architecture.test_plain_wording
"""
import ast
import json
import os
import re
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB = os.path.normpath(os.path.join(ROOT, "..", "AST NextJS"))
PACKAGES = ["agents", "analysis", "auth", "briefs", "data_cleaning", "execution", "ingestion", "jobs", "llm", "metrics", "monitoring", "outside", "rag", "security", "storage"]

RULES = [
    ("UPPER_SNAKE_CASE name", re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]\b")),
    ("=1 / =0 flag", re.compile(r"\w=[01]\b")),
    ("file path", re.compile(r"[A-Za-z]:[\\/]\w|(?<![\w/:.<])/(?:\w[\w.-]*/)+[\w.-]+|(?<!\w)\.env\b"
                             r"|\b[\w-]+\.(?:py|tsx?|jsonl?|toml|log)\b")),
    ("Traceback", re.compile(r"Traceback")),
]

FAIL = []


# Modules whose strings look like messages but never reach the screen.
INTERNAL = {
    os.path.join("data_cleaning", "clean_schema.py"): "codes exchanged between cleaning steps",
    os.path.join("data_cleaning", "clean_read.py"): "the file reader's own report; stage0_bridge.py words it for the user",
    os.path.join("rag", "warmup.py"): "server log lines",
}
MASK = re.compile(r"\[REDACTED_[A-Z_]+\]")      # the web app shows these as "[email hidden]" (lib/hiddenValues.ts)


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f"\n{detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def problems(text):
    text = MASK.sub("", text)
    return [name for name, rx in RULES if rx.search(text)]


# ── backend ───────────────────────────────────────────────────────────────
KEYS = {"error", "message", "summary", "note", "notes", "basis", "reason", "description", "label", "text", "evidence",
        "meaning", "change", "chartsError", "detail", "removed_reason", "default_rule", "title", "warning", "takeaway"}
LISTS = {"notes", "log", "parts", "reasons", "bits", "warnings"}
NAMES = re.compile(r"^(summary|message|msg|charts_error|basis|note|reason|date_note|suffix|warning|text)$")
CONSTANTS = re.compile(r"(ERROR|MESSAGE|NOTE|PHRASE|LABELS|WORDS|WARNING|NOT_FOUND|NOT_SHARED|SQLSTATE|LABEL_TEXT)")
FUNCTIONS = re.compile(r"(message|note|warning|meaning|words|phrase|sentence|plain_)", re.I)
# Exceptions whose own text is shown to the user. (PlanError and the like go back to the model, not to the screen.)
SHOWN = {"ConnectorError", "UploadTooLarge", "HTTPException", "UserFacingError", "DeadlineExceeded", "ProviderUnavailable",
         "DailyLimitReached", "NotGiven", "Refused", "ProviderRateLimited", "ProvidersFailed", "SignInRefused"}
SHOWN_VALUE_ERRORS = ("rag", "storage" + os.sep + "local_store.py")


def strings(node):
    """Every piece of text in an expression, and whether an exception variable is pasted into it."""
    # Dict keys and strings that are only compared with something are codes, not words on the screen.
    keys = {id(k) for d in ast.walk(node) if isinstance(d, ast.Dict) for k in d.keys}
    keys |= {id(c) for cmp in ast.walk(node) if isinstance(cmp, ast.Compare) for c in ast.walk(cmp)}
    for n in ast.walk(node):
        if id(n) in keys:
            continue
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.lineno, n.value, False
        elif isinstance(n, ast.FormattedValue):
            v = n.value
            if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "str" and v.args:
                v = v.args[0]
            if isinstance(v, ast.Name) and v.id in ("e", "exc", "err"):
                yield n.lineno, "{" + v.id + "}", True


def called(node):
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def user_facing(tree, rel):
    """The expressions in one module whose text can reach the screen."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value in KEYS:
                    yield v
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(n.value, ast.Call) and called(n.value) in ("compile", "frozenset"):
                    continue                    # a pattern or a set of codes
                if isinstance(t, ast.Name) and (NAMES.match(t.id) or (t.id.isupper() and CONSTANTS.search(t.id))):
                    yield n.value
                elif isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value in KEYS:
                    yield n.value
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and NAMES.match(n.target.id):
            yield n.value
        elif isinstance(n, ast.Call):
            yield from (k.value for k in n.keywords if k.arg in KEYS)
            if called(n) == "append" and isinstance(n.func.value, ast.Name) and n.func.value.id in LISTS:
                yield from n.args
        elif isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call):
            if called(n.exc) in SHOWN or (called(n.exc) == "ValueError" and rel.startswith(SHOWN_VALUE_ERRORS)):
                yield from n.exc.args
        elif isinstance(n, ast.FunctionDef) and FUNCTIONS.search(n.name):
            for r in ast.walk(n):
                if isinstance(r, ast.Return) and r.value is not None:
                    yield r.value


def scan_python(source, rel):
    out = set()
    for expr in user_facing(ast.parse(source), rel):
        for line, text, is_exception in strings(expr):
            found = ["exception text pasted into a message"] if is_exception else problems(text)
            out.update((rel, line, name, text.strip()[:110]) for name in found)
    return sorted(out)


def backend_offenders():
    out, files = [], ["api.py", "bi_routes.py"]
    for pkg in PACKAGES:
        for d, dirs, names in os.walk(os.path.join(ROOT, pkg)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            files += [os.path.relpath(os.path.join(d, f), ROOT) for f in names if f.endswith(".py")]
    for rel in sorted(set(files) - set(INTERNAL)):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            out += scan_python(f.read(), rel)
    return out, len(files)


# ── frontend ──────────────────────────────────────────────────────────────
WALKER = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], extra = process.argv[3];
const ts = createRequire(path.join(web, "package.json"))("typescript"), K = ts.SyntaxKind;
const NOT_TEXT = /^(className|href|src|type|id|key|role|accept|style|method|language|htmlFor|name|rel|target|data-.*|on[A-Z].*)$/;
function hidden(node) {                       // is this string something other than words on the screen?
  for (let n = node, p = node.parent; p; n = p, p = p.parent) {
    if (p.kind === K.ImportDeclaration || p.kind === K.ExportDeclaration || p.kind === K.LiteralType) return true;
    if (p.kind === K.PropertyAssignment && p.name === n) return true;
    if (p.kind === K.ElementAccessExpression && p.argumentExpression === n) return true;
    if (p.kind === K.CaseClause && p.expression === n) return true;
    if (p.kind === K.JsxAttribute && NOT_TEXT.test(p.name.getText())) return true;
    if (p.kind === K.BinaryExpression && /^[!=]==?$/.test(p.operatorToken.getText())) return true;
    if (p.kind === K.CallExpression && p.expression !== n && /^(console\.\w+|require|import|fetch)$/.test(p.expression.getText())) return true;
  }
  return false;
}
function walk(file, text, out) {
  const src = ts.createSourceFile(file, text, ts.ScriptTarget.ES2022, true, file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  (function visit(n) {
    const isText = n.kind === K.JsxText || n.kind === K.StringLiteral || n.kind === K.NoSubstitutionTemplateLiteral
      || n.kind === K.TemplateHead || n.kind === K.TemplateMiddle || n.kind === K.TemplateTail;
    if (isText && n.text.trim() && !hidden(n)) out.push([file, src.getLineAndCharacterOfPosition(n.getStart()).line + 1, n.text]);
    ts.forEachChild(n, visit);
  })(src);
}
const out = [];
if (extra) walk("sample.tsx", extra, out);
else walk("middleware.ts", fs.readFileSync(path.join(web, "middleware.ts"), "utf8"), out), ["app", "components", "lib"].forEach(function dir(d) {
  for (const e of fs.readdirSync(path.join(web, d), { withFileTypes: true })) {
    const rel = d + "/" + e.name;
    if (e.isDirectory()) dir(rel);
    else if (/\.tsx?$/.test(e.name)) walk(rel, fs.readFileSync(path.join(web, rel), "utf8"), out);
  }
});
process.stdout.write(JSON.stringify(out));
"""
ADDRESS = re.compile(r"^\s*(?:https?://\S*|[\w:.-]*/[^\s]*)\s*$")      # a route or URL on its own, not a sentence with one in it


def frontend_strings(node, sample=""):
    path = os.path.join(tempfile.mkdtemp(prefix="wording_"), "walk.cjs")
    with open(path, "w", encoding="utf-8") as f:
        f.write(WALKER)
    r = subprocess.run([node, path, WEB, sample], capture_output=True, text=True, encoding="utf-8", timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr[-800:])
    return json.loads(r.stdout)


# Names settings in the server log; what the visitor reads comes from lib/auth/messages.ts.
# lib/bridgePlace.ts has no text for the screen, only the place of a program that the copied settings have to name.
FRONTEND_INTERNAL = {"lib/auth/config.ts", "lib/bridgePlace.ts"}


def frontend_offenders(found):
    out = []
    for rel, line, text in found:
        if rel in FRONTEND_INTERNAL:
            continue
        for name in problems(text):
            if not (name == "file path" and ADDRESS.match(text)):
                out.append((rel, line, name, " ".join(text.split())[:110]))
    return out


def listing(offenders):
    return "\n".join(f"     {rel}:{line}  {name}: {text!r}" for rel, line, name, text in offenders)


def main():
    print("== the scanner finds what it should ==")
    planted = '''
def f(e):
    """A docstring may say PII_USE_NER=1 and api.py."""
    print("GROQ_API_KEY is missing")
    notes.append("see C:/Users/x/a.csv")
    raise ConnectorError("set GOOGLE_API_KEY")
    return {"error": f"It failed: {e}", "message": "turn on X_Y=1", "code": "SOME_NAME", "errorDetail": "Traceback"}
SAFE_ERROR = "Traceback (most recent call last)"
'''
    got = {name for _, _, name, _ in scan_python(planted, "sample.py")}
    check("backend: a name, a flag, a path, a Traceback and a pasted exception are all caught",
          got == {n for n, _ in RULES} | {"exception text pasted into a message"}, str(got))
    texts = [t for _, _, _, t in scan_python(planted, "sample.py")]
    half = scan_python('msg = "see A_B" if kind == "C_D" else "fine"', "sample.py")
    check("backend: a code that is only compared is not text, the message beside it is", [t for *_, t in half] == ["see A_B"], str(half))
    check("backend: docstrings, log lines, code and errorDetail are left alone",
          not any("GROQ" in t or "PII_USE" in t or "SOME_NAME" in t for t in texts), str(texts))
    for fine in ("SQL RUN IN SANDBOX", "Use a PDF, DOCX, TXT or MD file.", "Yes/No", "rows and/or columns", "24/7", "a = b", "T1 2024"):
        check(f"ordinary text is fine: {fine!r}", not problems(fine), str(problems(fine)))

    print("\n== the app ==")
    offenders, n = backend_offenders()
    check(f"backend: no developer language in user-facing text ({n} files)", not offenders, listing(offenders))

    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "typescript")):
        print("SKIP frontend - needs Node and the web app's node_modules (npm install)")
    else:
        sample = ('const a = <p className="A_B" title="see X_Y">set PII_USE_NER=1 in .env</p>; fetch("/api/x"); '
                  'console.log("C_D"); const t = `open lib/a/b.py now ${a}`;')
        got = frontend_offenders(frontend_strings(node, sample))
        check("frontend: text, titles and templates are scanned; class names, routes and console lines are not",
              {t for *_, t in got} == {"see X_Y", "set PII_USE_NER=1 in .env", "open lib/a/b.py now"}, str(got))
        found = frontend_strings(node)
        offenders = frontend_offenders(found)
        check(f"frontend: no developer language in user-facing text ({len(found)} strings)",
              len(found) > 500 and not offenders, listing(offenders))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
