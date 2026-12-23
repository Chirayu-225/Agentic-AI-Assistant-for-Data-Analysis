"""
views.py - renders components of the web app from their real TypeScript, for the tests in tests/frontend.

    seen = views.render('process.stdout.write(JSON.stringify({ a: out(h(load("components/BiParts").Note, {}, "x")) }))')
    views.words(html)        the visible text

In the script: load(path), h = React.createElement, out(element) = its HTML, within(props, element) = the same in a workspace.
Without Node or the web app's packages the test is skipped.
"""
import html as _html
import json
import os
import re
import shutil
import subprocess
import sys

WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))
_START = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
const known = {};
function load(rel) {
  if (known[rel]) return known[rel].exports;
  const file = [rel, rel + ".tsx", rel + ".ts"].map((f) => path.join(web, f)).find((f) => fs.existsSync(f));
  const code = ts.transpileModule(fs.readFileSync(file, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const mod = (known[rel] = { exports: {} });
  const stand = { "next/navigation": { useRouter: () => ({}), usePathname: () => "/" }, "next/link": { __esModule: true, default: ({ href, children, ...rest }) => React.createElement("a", { href, ...rest }, children) } };
  new Function("require", "module", "exports", code)((n) => stand[n] ?? (n.startsWith("@/") ? load(n.slice(2)) : webRequire(n)), mod, mod.exports);
  return mod.exports;
}
const h = React.createElement, out = (e) => renderToStaticMarkup(e);
const within = (props, e) => out(h(load("components/OpenWorkspace").OpenWorkspaceProvider, { value: { id: "", team: false, name: "Personal", mayChange: true, all: [], invitations: [], ...props } }, e));
"""


def render(script: str) -> dict:
    node = shutil.which("node")
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        sys.exit(0)
    r = subprocess.run([node, "-", WEB], input=_START + script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    if r.returncode:
        print("[FAIL] the views render under Node - " + r.stderr[-1500:])
        sys.exit(1)
    return json.loads(r.stdout)


def words(html: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", html)).split())
