"""
website.py - the whole app for browser-level tests: the built web app on port 3200 and the backend on port 8200.

The web app is built from a copy in a temporary folder, without .env.local and .next, so neither the developer's settings
nor a running app on port 3000 is touched. The copy links to the installed packages instead of copying them.

    with website(db, stand) as site:      db: tests/support/postgres.py, stand: tests/support/providers.py
        b = site.browser(); b.sign_in("google")
"""
from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urljoin, urlsplit

import requests

from tests import ROOT
from tests.support import signing
from tests.support.postgres import SKIPPED

WEB = os.path.normpath(os.path.join(ROOT, "..", "AST NextJS"))
APP, BACKEND = "http://localhost:3200", "http://127.0.0.1:8200"
COOKIE_SECRET = "cookie-key-used-only-by-the-tests-0123456789"
COOKIE = "next-auth.session-token"
_LEFT_OUT = {"node_modules", ".next", ".env.local", ".env", "tsconfig.tsbuildinfo", ".vercel"}


def skip_without_web() -> None:
    if not shutil.which("node") or not os.path.isdir(os.path.join(WEB, "node_modules", "next-auth")):
        print("SKIPPED - needs Node and the web app's packages (npm install in AST NextJS); nothing below was tested")
        sys.exit(SKIPPED)


def _link(target: str, link: str) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link, target_is_directory=True)


def _unlink(link: str) -> None:
    """Removes the link and never what it points to."""
    if os.path.lexists(link):
        os.rmdir(link) if os.name == "nt" else os.unlink(link)


def _web_env(stand_url: str) -> dict:
    private = ("NEXTAUTH", "AUTH_", "GOOGLE_", "GITHUB_", "PYTHON_SERVICE", "VERCEL")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(private)}
    return {**env, "NEXT_TELEMETRY_DISABLED": "1", "NODE_ENV": "production", "NEXTAUTH_URL": APP, "NEXTAUTH_SECRET": COOKIE_SECRET,
            "AUTH_ASSERTION_SECRET": signing.KEY, "PYTHON_SERVICE_URL": BACKEND, "PYTHON_SERVICE_SECRET": signing.SERVICE_SECRET,
            "AUTH_TEST_PROVIDERS": "1", "AUTH_TEST_PROVIDER_URL": stand_url}


def build(folder: str) -> None:
    shutil.copytree(WEB, folder, ignore=lambda d, names: _LEFT_OUT & set(names), dirs_exist_ok=True)
    _link(os.path.join(WEB, "node_modules"), os.path.join(folder, "node_modules"))
    r = subprocess.run([shutil.which("node"), _next(folder), "build"], cwd=folder, env=_web_env("http://127.0.0.1:1"), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=280)
    if r.returncode:
        raise RuntimeError("the web app did not build:\n" + (r.stdout + r.stderr)[-3000:])


def _next(folder: str) -> str:
    return os.path.join(folder, "node_modules", "next", "dist", "bin", "next")


class Server:
    def __init__(self, name: str, args: list, cwd: str, env: dict, port: int, ready: str, log: str):
        if self._answers(port):
            raise RuntimeError(f"port {port} is in use; the {name} cannot be tested while something else runs there")
        self.log, self.port = log, port
        self._out = open(log, "w", encoding="utf-8")
        self.process = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=self._out, stderr=subprocess.STDOUT)
        end = time.time() + 90
        while time.time() < end:
            if self.process.poll() is not None:
                break
            with contextlib.suppress(requests.RequestException):
                requests.get(ready, timeout=5, allow_redirects=False)
                return
            time.sleep(0.2)
        self.stop()
        raise RuntimeError(f"the {name} did not start:\n{self.text()[-2000:]}")

    @staticmethod
    def _answers(port: int) -> bool:
        with socket.socket() as s:
            s.settimeout(0.5)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def stop(self) -> None:
        """Ends this process and the ones it started, nothing else. On a busy computer the last of them lets go of the port a little later."""
        if self.process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True)
            else:
                self.process.kill()
            self.process.wait(20)
            end = time.time() + 20
            while self._answers(self.port) and time.time() < end:
                time.sleep(0.2)
        self._out.close()

    def text(self) -> str:
        with open(self.log, encoding="utf-8", errors="replace") as f:
            return f.read()


class Browser:
    """One visitor: keeps cookies, sends Origin with a POST as a browser does, follows redirects one by one."""

    def __init__(self, stand):
        self.stand = stand
        self.http = requests.Session()
        self.trail: list[str] = []                 # every address a redirect led to
        self.set_cookies: list[str] = []           # every Set-Cookie line of the app, as sent

    @property
    def cookie(self):
        return self.http.cookies.get(COOKIE)

    @cookie.setter
    def cookie(self, value):
        for c in [c for c in self.http.cookies if c.name == COOKIE]:
            self.http.cookies.clear(c.domain, c.path, c.name)
        if value is not None:
            self.http.cookies.set(COOKIE, value, domain="localhost.local", path="/")

    def send(self, method, path, origin=APP, **kw):
        headers = {**({"Origin": origin} if origin and method != "GET" else {}), **kw.pop("headers", {})}
        r = self.http.request(method, urljoin(APP, path), headers=headers, allow_redirects=False, timeout=60, **kw)
        self.set_cookies += r.raw.headers.getlist("Set-Cookie")
        return r

    def get(self, path, **kw):
        return self.send("GET", path, **kw)

    def post(self, path, **kw):
        return self.send("POST", path, **kw)

    def follow(self, r):
        for _ in range(12):
            if r.status_code not in (301, 302, 303, 307, 308):
                return r
            where = urljoin(r.url, r.headers["Location"])
            self.trail.append(where)
            if urlsplit(where).netloc not in (urlsplit(APP).netloc, urlsplit(self.stand.url).netloc):
                return r                            # it would leave for another site: the test looks at the trail
            r = self.get(where)
        raise RuntimeError("too many redirects: " + " -> ".join(self.trail[-4:]))

    def start(self, provider, next_path="/"):
        """Presses "Continue with ..."; returns the provider's address the app sends the browser to."""
        token = self.get("/api/auth/csrf").json()["csrfToken"]
        r = self.post(f"/api/auth/signin/{provider}", data={"csrfToken": token, "callbackUrl": next_path, "json": "true"})
        return r.json().get("url", "")

    def sign_in(self, provider, next_path="/"):
        """The whole way through the provider and back. Returns the page it ends on."""
        self.trail.clear()
        where = self.start(provider, next_path)
        return self.follow(self.get(where))

    @property
    def signed_in(self) -> bool:
        return self.get("/account").status_code == 200


class Site:
    def __init__(self, stand, start):
        self.stand, self._start = stand, start
        self.stopped: list[Server] = []
        self.backend, self.web = start("backend"), start("web")

    def stop(self) -> None:
        for s in (self.web, self.backend):
            s.stop()

    def restart(self) -> None:
        """Both servers again, as after a reboot: the same database and data folder, nothing in memory."""
        self.stop()
        self.stopped += [self.web, self.backend]
        self.backend, self.web = self._start("backend"), self._start("web")

    def output(self) -> str:
        """Everything both servers have printed, before and after a restart."""
        return "".join(s.text() for s in (*self.stopped, self.web, self.backend))

    def browser(self) -> Browser:
        return Browser(self.stand)


@contextlib.contextmanager
def website(db, stand):
    folder = tempfile.mkdtemp(prefix="ast_test_web_")
    web_dir, site, count = os.path.join(folder, "web"), None, iter(range(100))
    try:
        build(web_dir)
        env = {**os.environ, "PYTHON_SERVICE_SECRET": signing.SERVICE_SECRET, "AUTH_ASSERTION_SECRET": signing.KEY, "RATE_LIMIT_ENABLED": "0",
               "AST_DATABASE_URL": db.url("ast_app"), "PYTHONIOENCODING": "utf-8"}

        def start(which: str) -> Server:
            log = os.path.join(folder, f"{which}{next(count)}.log")
            if which == "backend":
                return Server("backend", [sys.executable, "-m", "tests.support.backend_server"], ROOT, env, 8200, BACKEND + "/health", log)
            try:
                return Server("web app", [shutil.which("node"), _next(web_dir), "start", "-p", "3200"], web_dir, _web_env(stand.url), 3200, APP + "/signin", log)
            except BaseException:
                running[-1].stop()
                raise

        running: list[Server] = []
        site = Site(stand, lambda which: running.append(start(which)) or running[-1])
        yield site
    finally:
        if site:
            site.stop()
        _unlink(os.path.join(web_dir, "node_modules"))       # before the folder goes: the packages themselves must stay
        shutil.rmtree(folder, ignore_errors=True)
