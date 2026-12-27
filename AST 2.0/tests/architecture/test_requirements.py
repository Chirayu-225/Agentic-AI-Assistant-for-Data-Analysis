"""
test_requirements.py - a new installation does not get a version of a package that is known to break the app.

pip takes the newest version that requirements.txt allows. DuckDB 2.0.1 breaks the join checks, so 2.x must not be allowed.
Run from the "AST 2.0" folder:   python -m tests.architecture.test_requirements
"""
import os

from packaging.requirements import Requirement

import tests

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with open(os.path.join(tests.ROOT, "requirements.txt"), encoding="utf-8") as f:
        lines = [line.split("#")[0].strip() for line in f]
    wanted = [r for r in (Requirement(line) for line in lines if line.lower().startswith("duckdb")) if r.name == "duckdb"]
    check("DuckDB is named once", len(wanted) == 1, wanted)
    if len(wanted) == 1:
        allowed = wanted[0].specifier
        check("the version that works is allowed", allowed.contains("1.5.5"), allowed)
        check("no version 2 is allowed", not any(allowed.contains(v) for v in ("2.0.0", "2.0.1", "2.1.0")), allowed)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
