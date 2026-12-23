"""
test_sign_in_page.py - the signed-out page, rendered from the web app's real TypeScript (no server, no browser).

Checked:
  * both provider buttons, the light/dark toggle, the "Sign in" link that leads to the card, and the card's own sentence
  * every notice message sign-in can show appears in full, in a box: an alert for trouble, a status for good news
  * an unknown message key shows the general sentence and nothing it was given
  * the page's claims are the product's own: BETA on Documents and Join, "not cross-checked" for both, no outside
    images, scripts or links, no customers, ratings, prices or security badges
  * the page leaves colours to the theme: no fixed colours outside the Google logo

Run from the "AST 2.0" folder:   python -m tests.web.test_sign_in_page
"""
import html
import json
import os
import re
import shutil
import subprocess

from tests.support.website import WEB, skip_without_web

FAIL = []

HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript"), React = webRequire("react"), { renderToStaticMarkup } = webRequire("react-dom/server");
const seen = {};
const stubs = { "next-auth/react": { signIn: async () => {} } };
function load(rel) {
  if (seen[rel]) return seen[rel].exports;
  const mod = (seen[rel] = { exports: {} });
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText;
  const find = (n) => ["", ".ts", ".tsx"].map((e) => n.slice(2) + e).find((f) => fs.existsSync(path.join(web, f)) && fs.statSync(path.join(web, f)).isFile());
  new Function("require", "module", "exports", out)((n) => (n.startsWith("@/") ? load(find(n)) : stubs[n] ?? webRequire(n)), mod, mod.exports);
  return mod.exports;
}
const Landing = load("components/landing/Landing.tsx").default, Panel = load("components/SignInPanel.tsx").default;
const { signInMessage } = load("lib/auth/messages.ts");
const render = (key, next = "/") => renderToStaticMarkup(React.createElement(Landing, null, React.createElement(Panel, { next, message: signInMessage(key) })));
const keys = JSON.parse(process.argv[3]);
const out = { plain: render(undefined), notices: {} };
for (const k of keys) out.notices[k] = { page: render(k), tone: signInMessage(k).tone };
out.unknown = render("<b>Call this number</b>");
process.stdout.write(JSON.stringify(out));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:300]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def text_of(markup):
    body = re.sub(r"<(script|style).*?</\1>", " ", markup, flags=re.S)
    body = re.sub(r"</(p|li|h1|h2|h3|button|a|section|td|th|tr|code|div)>", " ", body)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", body)).split())


def main():
    skip_without_web()
    messages = open(os.path.join(WEB, "lib", "auth", "messages.ts"), encoding="utf-8").read()
    block = messages[messages.index("const PLAIN"):messages.index("};", messages.index("const PLAIN"))]
    keys = [a or b for a, b in re.findall(r'^  (?:"([a-z-]+)"|([a-z]+)):', block, re.M)]
    r = subprocess.run([shutil.which("node"), "-", WEB, json.dumps(keys)], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=200, cwd=WEB)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])
    out = json.loads(r.stdout)
    page, words = out["plain"], text_of(out["plain"])

    print("== the controls ==")
    check("a button for Google and one for GitHub, each with its logo inside",
          all(re.search(r'<button type="button"[^>]*>(?:(?!</button>).)*<svg[^>]*aria-hidden(?:(?!</button>).)*Continue with ' + p, page) for p in ("Google", "GitHub")))
    check("the Google logo keeps its four colours", all(c in page for c in ("#EA4335", "#4285F4", "#FBBC05", "#34A853")))
    check("the GitHub mark takes the text colour", 'fill="currentColor"' in page)
    check("the light/dark toggle", 'aria-label="Switch to dark mode"' in page or 'aria-label="Switch to light mode"' in page)
    check("a Sign in link leads to the card", 'href="#sign-in"' in page and 'id="sign-in"' in page)
    check("the card's sentence", "Your files and answers are saved to your account. Only you see them. What you add to a team is seen by its members too." in words)
    check("the old words are still there", all(t in words for t in ("// SIGN IN", "ANALYST_ASSISTANT", "// FOR FINANCE & OPERATIONS ANALYSTS")))
    check("the three claims of the main page", all(t in words for t in ("SPREADSHEET NUMBERS COMPUTED", "SPREADSHEET CODE SHOWN", "PERSONAL COLUMNS WITHHELD FROM THE AI")))
    check("no notice box when there is nothing to say", 'role="alert"' not in page and 'role="status"' not in page)
    check("the example is labelled, with a table and a cross-checked tag", "EXAMPLE" in words and "<table" in page and "CROSS-CHECKED" in words
          and "invented sample values" in words)
    check("the three steps", all(t in words for t in ("Ask in plain English", "The code or SQL that ran is shown", "The result is cross-checked")) and "How a number is checked" in words)
    check("one h1", page.count("<h1") == 1)

    print("\n== notices ==")
    check("every message of the sign-in page is covered", len(keys) >= 10, keys)
    for key in keys:
        got = out["notices"][key]
        sentence = re.search(r'^  (?:"%s"|%s):\s*\n?\s*(?:"((?:[^"\\]|\\.)*)"|([A-Z_]+))' % (key, key), block, re.M)
        want = sentence.group(1) if sentence.group(1) is not None else re.search(r'const %s = "((?:[^"\\]|\\.)*)"' % sentence.group(2), messages).group(1)
        want = json.loads(f'"{want}"')
        box = re.search(r'<div role="(alert|status)"[^>]*>(.*?)</div>', got["page"], re.S)
        check(f"{key}: in a box, in full, with an icon", bool(box) and text_of(box.group(2)) == want and "<svg" in box.group(2), box and text_of(box.group(2)))
        check(f"{key}: {'status' if got['tone'] == 'info' else 'alert'}", bool(box) and box.group(1) == ("status" if got["tone"] == "info" else "alert"))
        check(f"{key}: above the buttons", bool(box) and got["page"].index(box.group(0)) < got["page"].index("Continue with Google"))
    unknown = text_of(out["unknown"])
    check("an unknown key: the general sentence, and none of its own words", "Sign-in did not work. Nothing was changed. Please try again." in unknown and "Call this number" not in unknown)

    print("\n== honest and self-contained ==")
    cards = re.findall(r"<li[^>]*>(?:(?!</li>).)*<h3[^>]*>(.*?)</h3><p[^>]*>(.*?)</p>", page, re.S)
    named = {text_of(t): text_of(p) for t, p in cards}
    check("three feature cards", [n.replace(" BETA", "") for n in named if "Spreadsheet analysis" in n or "Documents" in n or "Join datasets" in n].__len__() == 3, list(named))
    for name in ("Documents", "Join datasets"):
        title = next((n for n in named if n.startswith(name)), "")
        check(f"{name}: BETA, and not cross-checked", title.endswith("BETA") and "not cross-checked" in named.get(title, ""), named.get(title))
    check("Spreadsheet analysis is the one that claims computed numbers", "computed by code run on your file" in named.get("Spreadsheet analysis", ""))
    outside_example = re.sub(r"// SEE AN ANSWER.*?// WHAT IT DOES", "", words, flags=re.S)
    loose = [outside_example[max(0, m.start() - 20):m.end()] for m in re.finditer("cross-checked", outside_example)
             if not outside_example[:m.start()].endswith(("not ", "result is "))]
    check("outside the example, 'cross-checked' is always 'not cross-checked' or the step's own title", not loose, loose)
    check("nothing from outside: no images, scripts, frames, web addresses",
          not re.search(r"<(img|script|iframe|link|video|audio)\b|https?://(?!www\.w3\.org)|src=|url\(", page), re.findall(r"<(?:img|script|iframe|link)\b|https?://[^\"' ]+", page))
    check("no customers, counts, ratings, prices or badges", not re.search(
        r"testimonial|trusted by|customers|users worldwide|\d+\s*\+?\s*(?:teams|companies|users)|★|stars|rated|pricing|per month|free trial|SOC ?2|ISO ?27001|GDPR|HIPAA|certified|encrypted at rest",
        words, re.I), re.findall(r"testimonial|trusted by|customers|pricing|SOC ?2|GDPR|certified", words, re.I))
    check("no code names or variable names", not re.search(r"\b[A-Z]+_[A-Z_]{3,}\b(?<!ANALYST_ASSISTANT)|\bundefined\b|\[object|NaN", words.replace("ANALYST_ASSISTANT", "")), re.findall(r"\b[A-Z]+_[A-Z_]{3,}\b", words))
    check("the footer", "v1.0" in words and "Runs locally on your own computer." in words)

    print("\n== the theme decides the colours ==")
    own = [os.path.join(WEB, "components", "SignInPanel.tsx"), os.path.join(WEB, "components", "Badge.tsx")]
    for d in ("landing",):
        own += [os.path.join(WEB, "components", d, f) for f in os.listdir(os.path.join(WEB, "components", d)) if f != "ProviderLogos.tsx"]
    bad = []
    for path in own:
        for n, line in enumerate(open(path, encoding="utf-8").read().splitlines(), 1):
            if re.search(r"#[0-9A-Fa-f]{3,8}\b|\b(?:bg|text|border|from|to|via|ring|fill|stroke)-(?:white|black|slate|gray|zinc|neutral|stone|red|green|blue|teal|emerald|indigo)\b|rgb\((?!var)|\bdark:", line):
                bad.append(f"{os.path.basename(path)}:{n}")
    check("no fixed colours and no per-theme classes outside the Google logo", not bad, bad)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
