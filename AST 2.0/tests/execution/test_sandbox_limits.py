"""
Functional proof for sandbox_limits.py.

Confirms:
  1. A slow-but-not-literally-"while True" query gets killed by the
     wall-clock timeout instead of hanging forever.
  2. A memory-hungry query gets stopped by the memory cap, where the
     system has one (HAS_MEMORY_CAP: Linux, macOS and Windows).
  3. Normal fast queries still work and give the right values.
  4. A matplotlib chart result survives the process boundary (the one
     documented risk in sandbox_limits.py).

Exit code: 0 every check passed, 1 a check failed, 77 a part could not run
(a package is missing, or this system has no memory cap).

Run: python -m tests.execution.test_sandbox_limits
"""

import importlib.util
import os
import sys
import time

SKIPPED = 77                    # run_tests.py shows it as skipped, never as passed
NEEDS = ("numpy", "pandas", "matplotlib", "plotly")
FAIL, SKIP = [], []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def part(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def main():
    absent = [p for p in NEEDS if importlib.util.find_spec(p) is None]
    if absent:
        print("SKIPPED - not installed: " + ", ".join(absent) + "; nothing was tested")
        return SKIPPED
    os.environ.pop("SANDBOX_LOCAL_FAST_MODE", None)         # it turns off what is tested here
    import pandas as pd
    from execution.sandbox_limits import HAS_MEMORY_CAP, run_sandboxed

    df = pd.DataFrame({
        "name": ["Alice", "Bob", "Charlie", "Dave"],
        "sales": [1200, 2500, 500, 1800],
        "category": ["Electronics", "Clothing", "Electronics", "Clothing"],
    })

    part("PART 1 — wall-clock timeout")
    # Deliberately not "while True" / "while 1" — a finite-but-huge loop,
    # exactly the kind of thing the string-pattern guard can't catch.
    slow_code = (
        "i = 0\n"
        "total = 0\n"
        "while i < 100000:\n"
        "    total = total + np.sum(np.arange(1_000_000))\n"
        "    i = i + 1\n"
        "result = 1"
    )
    t0 = time.time()
    r = run_sandboxed(slow_code, df.copy(), timeout_seconds=2)
    elapsed = time.time() - t0
    # The reason counts: a query that failed for another one was not stopped by the timeout.
    check("a slow loop is stopped by the 2s timeout", not r.success and "2s execution limit" in (r.error or ""), (r.success, r.error))
    check("... and soon after it", elapsed < 15, f"{elapsed:.1f}s")

    part("PART 2 — memory cap")
    if HAS_MEMORY_CAP:
        mem_bomb_code = "result = [0] * (300_000_000)"  # ~2.4GB of references — far over a 256MB cap
        r = run_sandboxed(mem_bomb_code, df.copy(), timeout_seconds=30, memory_mb=256)
        check("a large list is stopped by a 256MB cap", not r.success and "memory" in (r.error or "").lower(), (r.success, r.error))
    else:
        SKIP.append("part 2: this system has no memory cap for a process")
        print(f"[SKIPPED] {SKIP[-1]}")

    part("PART 3 — normal queries still work")
    r = run_sandboxed("result = df.groupby('category')['sales'].mean()", df.copy())
    check("groupby aggregation", r.success and r.produced and dict(r.value) == {"Clothing": 2150.0, "Electronics": 850.0}, (r.error, r.value))
    r = run_sandboxed("result = df.sort_values('sales', ascending=False).head(2)", df.copy())
    check("sort + head", r.success and r.produced and list(r.value["name"]) == ["Bob", "Dave"], (r.error, r.value))

    part("PART 4 — matplotlib figure across the process boundary")
    r = run_sandboxed("plt.figure()\nplt.bar(df['name'], df['sales'])\nresult = plt.gcf()", df.copy())
    check("the figure arrives", r.success and r.produced and r.value is not None, (r.error, type(r.value).__name__))

    print()
    if FAIL:
        print(f"DONE - {len(FAIL)} FAILURE(S): {FAIL}")
        return 1
    if SKIP:
        print("SKIPPED - " + "; ".join(SKIP))
        return SKIPPED
    print("DONE - all checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
