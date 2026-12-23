"""
test_readme_commands.py - every command the README and the manual checklist show exists, with the options they give it.

Nothing is run except "--help". It also checks the README's count of test modules.

Run from the "AST 2.0" folder:   python -m tests.architecture.test_readme_commands
"""
import json
import os
import re
import subprocess
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(BACKEND)
PAGES = [os.path.join(ROOT, "README.md"), os.path.join(ROOT, "docs", "manual-checklist.md")]
BRIDGE = os.path.join(ROOT, "AST outside")
INSTALLED = {"pip", "venv", "uvicorn"}          # not modules of this project

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def commands(text):
    """Each line of a ```powershell block, and each `module --options` in the table of evaluations."""
    out = [line.strip() for block in re.findall(r"^```powershell\n(.*?)^```", text, re.M | re.S) for line in block.splitlines() if line.strip()]
    return out + [f"python -m {m}" for m in re.findall(r"^\| `((?:evaluation)\.[^`]+)` \|", text, re.M)]


_help = {}


def help_of(module):
    if module not in _help:
        r = subprocess.run([sys.executable, "-m", module, "--help"], cwd=BACKEND, capture_output=True, text=True, timeout=300,
                           encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        _help[module] = r.stdout if r.returncode == 0 else ""
    return _help[module]


def check_command(line, scripts):
    words = line.split()
    if words[0] in ("cd", "Copy-Item", "&"):
        if words[0] == "cd":
            check(line, os.path.isdir(os.path.join(ROOT, line[3:].strip().strip('"'))))
        elif words[0] == "Copy-Item":
            folders = [f for f in ("AST 2.0", "AST NextJS") if os.path.isfile(os.path.join(ROOT, f, words[1]))]
            check(line, bool(folders), "no such file to copy")
        return
    if words[0] == "npm.cmd":
        check(line, words[1] == "install" or (words[1] == "run" and words[2] in scripts), "no such npm script")
        return
    if words[0] == "npx.cmd":
        check(line, words[1:] == ["tsc", "--noEmit"])
        return
    if words[0] == "claude":                        # the user's own program: that the entry has the name the page gives it
        name = re.search(r'^NAME = "(.+)"', read(os.path.join(BRIDGE, "tools.py")), re.M).group(1)
        check(line, words[1:] in (["mcp", "remove", "--scope", "user", name], ["mcp", "list"]))
        return
    if words[0] == ".\\venv\\Scripts\\python.exe":        # the connection's own environment (AST outside)
        check(line, words[1:4] == ["-m", "pip", "install"] and "--require-hashes" in words and os.path.isfile(os.path.join(BRIDGE, words[words.index("-r") + 1])))
        return
    check(line + " : starts with a Python", words[0] in ("python", ".\\astfs\\Scripts\\python.exe"), words[0])
    if words[1] == "-c":
        return
    if words[1] != "-m":
        check(line, os.path.isfile(os.path.join(BACKEND, words[1])), "no such script")
        return
    module, rest = words[2], words[3:]
    if module in INSTALLED:
        if module == "uvicorn":
            check(line, rest[0] == "api:app" and re.search(r"^app = FastAPI\(", read(os.path.join(BACKEND, "api.py")), re.M) is not None)
        return
    path = os.path.join(BACKEND, *module.split(".")) + ".py"
    if not os.path.isfile(path):
        check(line, False, "no such module")
        return
    options = [w for w in rest if w.startswith("--")]
    if "argparse" not in read(path):
        check(line, not options, "this command takes no options")
        return
    text = help_of(module)
    missing = [o for o in options if not re.search(re.escape(o) + r"(?![\w-])", text)]
    check(line, bool(text) and not missing, f"not in --help: {missing}" if text else "--help failed")


def main():
    with open(os.path.join(ROOT, "AST NextJS", "package.json"), encoding="utf-8") as f:
        scripts = json.load(f)["scripts"]
    seen = []
    for page in PAGES:
        print(f"== {os.path.basename(page)} ==")
        found = commands(read(page))
        check("it shows commands", len(found) >= 3, found)
        for line in found:
            check_command(line, scripts)
        seen += found
    for needed in ("storage.migrate", "auth.make_admin", "auth.set_limit", "audit.verify", "storage.clean_old_data"):
        check(f"the README shows the owner command {needed}", any(needed in line for line in commands(read(PAGES[0]))))

    print("== the options described in words ==")
    readme = read(PAGES[0])
    for module, option in (("auth.make_admin", "--remove"), ("audit.verify", "--expect"), ("storage.clean_old_data", "--old-user"),
                           ("storage.clean_old_data", "--include-audit-logs"), ("storage.clean_old_data", "--delete")):
        check(f"{module} {option}", option in readme and option in help_of(module))

    sys.path.insert(0, BACKEND)
    from run_tests import discover
    count = len(discover([]))
    said = sorted(set(re.findall(r"all (\d+) test modules", readme) + re.findall(r"test modules \| \*\*(\d+)\*\*", readme)))
    check("the README's count of test modules is right", said == [str(count)], f"says {said}, there are {count}")
    print(f"\n{'PASSED' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
