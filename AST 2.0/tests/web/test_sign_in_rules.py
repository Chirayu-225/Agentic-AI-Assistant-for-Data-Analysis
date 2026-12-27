"""
test_sign_in_rules.py - the sign-in rules that need no running server, checked on the web app's real TypeScript.

  * settings: stand-in providers only on this machine, only with the explicit switch, never next to real client ids
  * the cookie is Secure exactly when the app's address is https
  * both providers ask for PKCE and state by name, Google for a nonce; the real addresses are Google's and GitHub's
  * every refusal of the backend has the same words on the sign-in page
  * a route that calls the backend without a confirmed user does not compile
  * the example settings name every variable the code reads, and the access code is gone from every file

Run from the "AST 2.0" folder:   python -m tests.web.test_sign_in_rules
"""
import json
import os
import re
import shutil
import subprocess

from tests.support.website import WEB, skip_without_web

ROOT = os.path.normpath(os.path.join(WEB, ".."))
FAIL = []

HARNESS = r"""
const fs = require("fs"), path = require("path"), { createRequire } = require("module");
const web = process.argv[2], webRequire = createRequire(path.join(web, "package.json")), ts = webRequire("typescript");
const seen = {};
function load(rel) {
  if (seen[rel]) return seen[rel].exports;
  const mod = (seen[rel] = { exports: {} });
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText;
  new Function("require", "module", "exports", out)((n) => (n.startsWith("@/") ? load(n.slice(2) + ".ts") : webRequire(n)), mod, mod.exports);
  return mod.exports;
}
const logged = []; console.error = (m) => logged.push(m);
const { authSettings } = load("lib/auth/config.ts"), { sessionCookie } = load("lib/auth/cookie.ts"), messages = load("lib/auth/messages.ts");
const { authOptions } = load("lib/auth/options.ts");
const long = (c) => c.repeat(40);
const base = { NEXTAUTH_URL: "http://localhost:3000", NEXTAUTH_SECRET: long("a"), AUTH_ASSERTION_SECRET: long("b") };
const real = { GOOGLE_CLIENT_ID: "gid", GOOGLE_CLIENT_SECRET: "gsecret-value", GITHUB_CLIENT_ID: "hid", GITHUB_CLIENT_SECRET: "hsecret-value" };
const stand = { AUTH_TEST_PROVIDERS: "1", AUTH_TEST_PROVIDER_URL: "http://127.0.0.1:9999" };
const cases = {
  real: { ...base, ...real }, stand: { ...base, ...stand },
  "stand-in next to real ids": { ...base, ...real, ...stand }, "stand-in next to one real id": { ...base, ...stand, GITHUB_CLIENT_ID: "x" },
  "stand-in on another machine": { ...base, ...stand, AUTH_TEST_PROVIDER_URL: "http://10.0.0.5:9999" },
  "stand-in with a look-alike name": { ...base, ...stand, AUTH_TEST_PROVIDER_URL: "http://localhost.evil.example" },
  "stand-in hidden behind a user name": { ...base, ...stand, AUTH_TEST_PROVIDER_URL: "http://localhost@evil.example" },
  "app on another machine": { ...base, ...stand, NEXTAUTH_URL: "https://app.example.com" },
  "address without the switch": { ...base, AUTH_TEST_PROVIDER_URL: stand.AUTH_TEST_PROVIDER_URL }, "the switch set to true": { ...base, ...stand, AUTH_TEST_PROVIDERS: "true" },
  "address without the switch, with real ids": { ...base, ...real, AUTH_TEST_PROVIDER_URL: stand.AUTH_TEST_PROVIDER_URL },
  "the switch without an address": { ...base, AUTH_TEST_PROVIDERS: "1" }, "no client ids": base, "one client id missing": { ...base, ...real, GITHUB_CLIENT_SECRET: "" },
  "no address": { ...base, ...real, NEXTAUTH_URL: "" }, "an address that is not a web address": { ...base, ...real, NEXTAUTH_URL: "file:///x" },
  "a short cookie secret": { ...base, ...real, NEXTAUTH_SECRET: "short" }, "no assertion secret": { ...base, ...real, AUTH_ASSERTION_SECRET: "" },
};
const settings = Object.fromEntries(Object.entries(cases).map(([k, v]) => [k, authSettings(v)]));
const https = authOptions(authSettings({ ...cases.real, NEXTAUTH_URL: "https://app.example.com/" })), http = authOptions(settings.real);
const refusals = JSON.parse(process.argv[3]).map(([code, provider]) => messages.signInMessage(messages.refusalKey(code, provider)).text);
process.stdout.write(JSON.stringify({
  open: Object.fromEntries(Object.entries(settings).map(([k, v]) => [k, v === null ? null : v.testProviderUrl ?? "real"])), logged,
  https: [https.useSecureCookies, https.cookies.sessionToken], http: [http.useSecureCookies, http.cookies.sessionToken], session: http.session,
  providers: http.providers.map((p) => ({ id: p.id, checks: p.checks, where: [p.wellKnown, p.issuer, p.authorization.url, p.token, p.userinfo?.url].filter(Boolean), scope: p.authorization.params.scope })),
  refusals,
}));
"""

COMPILES = r"""
const path = require("path"), { createRequire } = require("module");
const web = process.argv[2], ts = createRequire(path.join(web, "package.json"))("typescript");
const start = `import { callBackendAs } from "@/lib/auth/backend"; import { authSettings } from "@/lib/auth/config"; import { requireUser } from "@/lib/auth/session"; import { NextResponse } from "next/server"; import { getProfile } from "@/lib/pythonClient";
const s = authSettings()!;\n`;
const tries = {
  confirmed: "export async function POST() { const who = await requireUser(); if (who instanceof NextResponse) return who; return callBackendAs(who.user, who.settings, '/x', {}); }",
  forgotten: "export async function POST() { return callBackendAs(s, '/x', {}); }",
  "made up": "export async function POST() { return callBackendAs({ userId: 'a', sessionId: 'b', email: 'c', providers: [] }, s, '/x', {}); }",
  "not looked at": "export async function POST() { const who = await requireUser(); return callBackendAs(who.user, s, '/x', {}); }",
  "confirmed, analysis": "export async function POST() { const who = await requireUser(); if (who instanceof NextResponse) return who; return NextResponse.json(await getProfile(who, { fileUrl: 'a', filename: 'b' })); }",
  "forgotten, analysis": "export async function POST() { return NextResponse.json(await getProfile({ fileUrl: 'a', filename: 'b' })); }",
  "made up, analysis": "export async function POST() { return NextResponse.json(await getProfile({ user: { userId: 'a', sessionId: 'b', email: 'c', providers: [] }, settings: s }, { fileUrl: 'a', filename: 'b' })); }",
  "named in the request": "export async function POST() { const who = await requireUser(); if (who instanceof NextResponse) return who; return NextResponse.json(await getProfile(who, { fileUrl: 'a', filename: 'b', sessionId: 'c' })); }",
};
const file = path.join(web, "app/api/try-route.ts").replace(/\\/g, "/"), out = {};
const options = { ...ts.parseJsonConfigFileContent(ts.readConfigFile(path.join(web, "tsconfig.json"), ts.sys.readFile).config, ts.sys, web).options, baseUrl: web, incremental: false, noEmit: true };
for (const [name, text] of Object.entries(tries)) {
  const host = ts.createCompilerHost(options), read = host.getSourceFile, exists = host.fileExists;
  host.fileExists = (f) => f === file || exists(f);
  host.getSourceFile = (f, ...a) => (f === file ? ts.createSourceFile(f, start + text, ts.ScriptTarget.ES2022, true) : read(f, ...a));
  const program = ts.createProgram([file], options, host);
  out[name] = ts.getPreEmitDiagnostics(program, program.getSourceFile(file)).map((d) => ts.flattenDiagnosticMessageText(d.messageText, " ").slice(0, 160));
}
process.stdout.write(JSON.stringify(out));
"""


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def node(script, *args):
    r = subprocess.run([shutil.which("node"), "-", WEB, *args], input=script, capture_output=True, text=True, encoding="utf-8", timeout=200, cwd=WEB)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])
    return json.loads(r.stdout)


def main():
    skip_without_web()
    from auth import accounts
    codes = [(c, p) for p in ("google", "github") for c in ("no_verified_email", "main_email_not_verified", "two_accounts", "being_deleted", "not_allowed", "no_list")
             if (c, p) != ("main_email_not_verified", "google")]          # Google reports one address: this cannot happen there
    o = node(HARNESS, json.dumps(codes))

    print("== settings ==")
    check("real client ids: open, with the real providers", o["open"].pop("real") == "real")
    check("stand-in providers with the switch, on this machine: open", o["open"].pop("stand") == "http://127.0.0.1:9999")
    for label, got in o["open"].items():
        check(f"closed: {label}", got is None, got)
    check("the log names what is missing and never a value", o["logged"] and not re.search(r"a{20}|b{20}|secret-value|gid|hid", "".join(o["logged"])), o["logged"])

    print("\n== cookie and providers ==")
    secure, cookie = o["https"]
    check("https: Secure, under a name browsers accept only with it", secure and cookie["options"] == {"httpOnly": True, "sameSite": "lax", "path": "/", "secure": True}
          and cookie["name"].startswith("__Secure-"), cookie)
    secure, cookie = o["http"]
    check("http on this machine: the same without Secure", not secure and cookie["options"] == {"httpOnly": True, "sameSite": "lax", "path": "/", "secure": False}, cookie)
    check("the cookie outlives every session the backend allows", o["session"] == {"strategy": "jwt", "maxAge": 30 * 86400}, o["session"])
    google, github = o["providers"]
    check("Google: PKCE, state and nonce, at Google's address", google["checks"] == ["pkce", "state", "nonce"]
          and google["where"] == ["https://accounts.google.com/.well-known/openid-configuration"], google)
    check("GitHub: PKCE and state, at GitHub's addresses, with the emails", github["checks"] == ["pkce", "state"] and github["scope"] == "read:user user:email"
          and github["where"] == ["https://github.com/login/oauth", "https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token",
                                  "https://api.github.com/user"], github)

    print("\n== words ==")
    for (code, provider), text in zip(codes, o["refusals"]):
        check(f"{code} ({provider}) reads the same as in the backend", text == str(accounts._refuse(code, provider)), text)

    print("\n== a confirmed user, or it does not compile ==")
    c = node(COMPILES)
    check("a route that asks who is calling compiles", c["confirmed"] == [] and c["confirmed, analysis"] == [], (c["confirmed"], c["confirmed, analysis"]))
    for name in ("forgotten", "made up", "not looked at", "forgotten, analysis", "made up, analysis", "named in the request"):
        check(f"a route with the user {name} does not", len(c[name]) > 0)

    print("\n== every route asks, and nothing the browser sends can say who it is ==")
    asked, silent = [], []
    for d, _, files in os.walk(os.path.join(WEB, "app")):
        if "route.ts" in files:
            with open(os.path.join(d, "route.ts"), encoding="utf-8") as f:
                text = re.sub(r"//[^\n]*|/\*.*?\*/", "", f.read(), flags=re.S)
            name = os.path.relpath(d, os.path.join(WEB, "app")).replace(os.sep, "/")
            handlers = re.findall(r"export (?:async )?(?:function|const) (?:GET|POST|PUT|PATCH|DELETE)\b.*?(?=\nexport |\Z)", text, flags=re.S)
            ok = handlers and all(re.search(r"const who = await requireUser\(\);\s*if \(who instanceof NextResponse\)", h) for h in handlers)
            (asked if ok else silent).append(name)
    # The two that cannot: signing in is how one becomes a user, and the other only leads 127.0.0.1 to localhost.
    check("all 59 API routes call requireUser() and stop when it refuses", len(asked) == 59, (len(asked), asked))
    check("... and the only ones without it are the two named here", sorted(silent) == ["api/auth/[...nextauth]", "own-address"], silent)
    sent = []
    for folder in ("app", "components", "lib"):
        for d, _, files in os.walk(os.path.join(WEB, folder)):
            for n in files:
                where = os.path.relpath(os.path.join(d, n), WEB).replace(os.sep, "/")
                if n.endswith((".ts", ".tsx")) and not where.startswith("lib/auth/"):
                    with open(os.path.join(d, n), encoding="utf-8") as f:
                        sent += [where] if re.search(r"session_?id|X-User-Assertion|X-Service-Secret", f.read(), re.I) else []
    check("no session id, user token or service secret outside lib/auth", not sent, sent)
    with open(os.path.join(WEB, "lib", "pythonClient.ts"), encoding="utf-8") as f:
        check("the analysis client reaches the backend only through fetchAs()", not re.search(r"(?<![\w.])fetch\(", f.read()))

    print("\n== only this computer can open the web app ==")
    with open(os.path.join(WEB, "package.json"), encoding="utf-8") as f:
        scripts = json.load(f)["scripts"]
    check("npm run dev and npm start listen on localhost, not on the network", all(scripts[s].split()[2:4] == ["-H", "localhost"] for s in ("dev", "start")), scripts)

    print("\n== settings files ==")
    with open(os.path.join(WEB, ".env.example"), encoding="utf-8") as f:
        example = f.read()
    with open(os.path.join(WEB, "lib", "auth", "config.ts"), encoding="utf-8") as f:
        read = set(re.findall(r'"((?:NEXTAUTH|AUTH|GOOGLE|GITHUB)_[A-Z_]+)"|env\.((?:NEXTAUTH|AUTH|GOOGLE|GITHUB)_[A-Z_]+)', f.read()))
    names = {a or b for a, b in read}
    check("the example names every sign-in setting", len(names) >= 8 and not [n for n in names if n not in example], [n for n in names if n not in example])
    check("... with placeholders only", all(v in ("change-me", "http://localhost:3000") or not v for v in
          re.findall(r"^(?:NEXTAUTH|AUTH|GOOGLE|GITHUB)\w+=(.*)$", example, re.M)))
    old = "ACCESS" + "_CODE"
    found = []
    for d, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs if x not in ("node_modules", "astfs", ".git", ".next", "__pycache__", "chroma_data", "logs", "data", "docs")]
        for name in files:
            if name in (".env", ".env.local"):
                continue                                    # never read by a test
            with open(os.path.join(d, name), "rb") as f:
                if old.encode() in f.read():
                    found.append(os.path.relpath(os.path.join(d, name), ROOT))
    check("the access code is gone from every file of the project", not found, found)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
