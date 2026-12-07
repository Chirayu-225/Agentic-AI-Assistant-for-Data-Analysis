"""
test_access_gate.py - the web app's access-code gate is optional: off while ACCESS_CODE is unset or empty (in
development and in production), and enforced once it is set.

The web app has no test runner, so this runs its real TypeScript: Node transpiles the gate, the middleware, the
/api/access route and the /access layout with the app's own "typescript" package and calls them. Offline; skips
when the web app, Node or its node_modules are not there.

Run from the "AST 2.0" folder:   python -m tests.security.test_access_gate
"""
import json
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.normpath(os.path.join(HERE, "..", "..", "..", "AST NextJS"))

HARNESS = r"""
const fs = require("fs");
const path = require("path");
const { createRequire } = require("module");
globalThis.crypto ??= require("crypto").webcrypto;

const web = process.argv[2];
const webRequire = createRequire(path.join(web, "package.json"));
const ts = webRequire("typescript");
const { NextRequest, NextResponse } = webRequire("next/server");

function load(rel, stubs = {}) {
  const out = ts.transpileModule(fs.readFileSync(path.join(web, rel), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const mod = { exports: {} };
  new Function("require", "module", "exports", out)((n) => (n in stubs ? stubs[n] : webRequire(n)), mod, mod.exports);
  return mod.exports;
}

const gate = load("lib/accessGate.ts");
const stubs = { "@/lib/accessGate": gate, "next/server": { NextRequest, NextResponse } };
const { middleware } = load("middleware.ts", stubs);
const route = load("app/api/access/route.ts", stubs);
let redirectedTo = null;
const layout = load("app/access/layout.tsx", { ...stubs, "next/navigation": { redirect: (to) => { redirectedTo = to; } } });

async function visit(url, cookie) {
  const headers = cookie ? { cookie: `${gate.ACCESS_COOKIE}=${cookie}` } : {};
  const res = await middleware(new NextRequest("http://localhost:3000" + url, { headers }));
  return { status: res.status, passed: res.headers.get("x-middleware-next") === "1", location: res.headers.get("location") };
}

async function signIn(code) {
  const res = await route.POST(new NextRequest("http://localhost:3000/api/access", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code }),
  }));
  return { status: res.status, success: (await res.json()).success, cookie: res.headers.get("set-cookie") !== null };
}

async function state(env, code) {
  process.env.NODE_ENV = env;
  if (code === null) delete process.env.ACCESS_CODE; else process.env.ACCESS_CODE = code;
  redirectedTo = null;
  layout.default({ children: null });
  const out = {
    mode: gate.gateMode(),
    page: await visit("/"),
    api: await visit("/api/analyze"),
    upload: await gate.checkAccess(undefined),
    accessPageRedirect: redirectedTo,
  };
  if (out.mode === "off") {
    out.signIn = await signIn("");
  } else {
    const token = await gate.tokenFor(gate.configuredAccessCode());
    out.pageWithCookie = await visit("/", token);
    out.pageWithBadCookie = await visit("/", "0".repeat(64));
    out.uploadWithCookie = await gate.checkAccess(token);
    out.signIn = await signIn(code);
    out.signInWrong = await signIn("not-the-code");
  }
  return out;
}

(async () => {
  const results = {};
  for (const env of ["development", "production"]) {
    for (const [name, code] of [["missing", null], ["empty", ""], ["blank", "   "], ["set", "dummy-test-code"]]) {
      results[`${env}/${name}`] = await state(env, code);
    }
  }
  process.stdout.write(JSON.stringify(results));
})().catch((e) => { console.error(e); process.exit(1); });
"""

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    node = shutil.which("node")
    if not os.path.exists(os.path.join(WEB, "lib", "accessGate.ts")):
        print("SKIP - the web app is not next to the Python service in this checkout")
        return
    if not node or not os.path.isdir(os.path.join(WEB, "node_modules", "typescript")):
        print("SKIP - needs Node and the web app's node_modules (npm install)")
        return
    env = {k: v for k, v in os.environ.items() if k not in ("ACCESS_CODE", "PYTHON_SERVICE_SECRET", "VERCEL")}
    r = subprocess.run([node, "-", WEB], input=HARNESS, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120)
    check("the gate code runs under Node", r.returncode == 0, r.stderr[-2000:])
    if r.returncode != 0:
        raise SystemExit(1)

    for key, got in json.loads(r.stdout).items():
        if key.endswith("/set"):
            check(f"{key}: gate is on", got["mode"] == "on", got["mode"])
            check(f"{key}: page without the cookie is redirected to /access",
                  got["page"]["status"] == 307 and "/access?next=%2F" in (got["page"]["location"] or ""), got["page"])
            check(f"{key}: API and upload without the cookie get 401",
                  got["api"]["status"] == 401 and (got["upload"] or {}).get("status") == 401, (got["api"], got["upload"]))
            check(f"{key}: the /access page stays", got["accessPageRedirect"] is None, got["accessPageRedirect"])
            check(f"{key}: the right cookie passes pages and upload",
                  got["pageWithCookie"]["passed"] and got["uploadWithCookie"] is None)
            check(f"{key}: a wrong cookie is redirected", got["pageWithBadCookie"]["status"] == 307)
            check(f"{key}: only the right code signs in",
                  got["signIn"] == {"status": 200, "success": True, "cookie": True}
                  and got["signInWrong"] == {"status": 401, "success": False, "cookie": False},
                  (got["signIn"], got["signInWrong"]))
        else:
            check(f"{key}: gate is off", got["mode"] == "off", got["mode"])
            check(f"{key}: page and API pass without a cookie, no redirect",
                  got["page"]["passed"] and got["api"]["passed"] and got["page"]["location"] is None,
                  (got["page"], got["api"]))
            check(f"{key}: upload is allowed", got["upload"] is None, got["upload"])
            check(f"{key}: /access redirects to /", got["accessPageRedirect"] == "/", got["accessPageRedirect"])
            check(f"{key}: /api/access still answers",
                  got["signIn"] == {"status": 200, "success": True, "cookie": False}, got["signIn"])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
