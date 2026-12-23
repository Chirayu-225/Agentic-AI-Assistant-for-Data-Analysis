"""
test_outlook.py - what is unusual, and the forecast. Made-up series only, no database, no AI.

  * the band: false alarms are rare, a planted jump is found, a few odd weeks do not widen it, too little data gives no answer
  * the forecast: no method ever sees a later value, the one that is chosen beats "last value", the range holds 75 to 90 of 100 values
  * yearly pattern: found with 3 years of months, not offered with less

Run from the "AST 2.0" folder:   python -m tests.metrics.test_outlook
"""
import math

import numpy as np

from metrics import forecast, unusual

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def says(fn, kind):
    try:
        fn()
    except kind as e:
        return str(e)
    return None


def test_band():
    print("== unusual ==")
    rng = np.random.default_rng(3)
    base = rng.normal(1000, 50, (4000, 13))
    out = lambda y, v: (lambda b: not b[0] <= v <= b[1])(unusual.band(y))
    false = np.mean([out(list(r[:12]), r[12]) for r in base])
    found = np.mean([out(list(r[:12]), r[12] + 8 * 50) for r in base])
    print(f"      false alarms {false:.2%}, planted jumps found {found:.2%}")
    check("less than 3 in 100 false alarms", false < 0.03, false)
    check("more than 9 in 10 planted jumps are found", found > 0.9, found)
    calm = [100, 102, 98, 101, 99, 100, 103, 97, 100, 101, 99, 100]
    check("two odd weeks do not widen the band", (lambda a, b: b[1] - b[0] < 2 * (a[1] - a[0]))(unusual.band(calm), unusual.band([*calm[:10], 900, 5])))
    check("only the last 12 count", unusual.band([1e9] * 5 + calm) == unusual.band(calm))
    check("11 values are too few", "fewer than 12" in (says(lambda: unusual.band(calm[1:]), unusual.TooLittle) or ""))
    check("... and so are 12 with a blank one", says(lambda: unusual.band([*calm[1:], None]), unusual.TooLittle) is not None)
    check("values that never change say nothing about what is usual", "almost all the same" in (says(lambda: unusual.band([5] * 12), unusual.TooLittle) or ""))


def test_no_peeking():
    print("\n== nobody sees a later value ==")
    rng = np.random.default_rng(5)
    y = np.cumsum(rng.normal(0, 1, 40)) + 100
    seen = []
    spy = {"spy": lambda known, steps: (seen.append(known.copy()), np.zeros(steps))[1]}
    forecast.replay(y, spy, 11, 4)
    check("each test is given exactly what was known then", len(seen) == 29 and all(np.array_equal(s, y[:11 + i]) for i, s in enumerate(seen)))
    changed = y.copy()
    changed[30:] = 1e6
    methods = forecast._methods(40, "week")
    a, b = (forecast.replay(v, methods, 11, 1) for v in (y, changed))
    check("a later change does not touch an earlier test", all(a[m][0][:19] == b[m][0][:19] for m in methods))

    def spoil(known, steps):
        known[:] = 0
        return np.zeros(steps)
    kept = y.copy()
    forecast.replay(kept, {"spoil": spoil}, 11, 1)
    check("a method cannot change the past for the others", np.array_equal(kept, y))


def series(kind, rng, n):
    noise = rng.normal(0, 5, n)
    return {"level": 100 + noise, "trend": 100 + 3 * np.arange(n) + noise, "walk": 100 + np.cumsum(noise)}[kind]


def test_range():
    print("\n== the forecast ==")
    rng = np.random.default_rng(11)
    for kind in ("level", "trend", "walk"):
        held, misses, simple, chosen = [], [], [], []
        for _ in range(500):
            y = series(kind, rng, 64)
            f = forecast.ahead(list(y[:60]), "week")
            held.append([s.low <= v <= s.high for s, v in zip(f.steps, y[60:])])
            misses.append(np.mean([abs(s.value - v) for s, v in zip(f.steps, y[60:])]))
            simple.append(np.mean(np.abs(y[60:] - y[59])))
            chosen.append(f.method)
        share = np.mean(held)
        print(f"      {kind}: range holds {share:.1%}, mean miss {np.mean(misses):.2f}, last value {np.mean(simple):.2f}")
        check(f"{kind}: the range holds 75 to 90 of 100 values", 0.75 <= share <= 0.90, share)
        check(f"{kind}: on average not worse than the last value", np.mean(misses) <= 1.05 * np.mean(simple), (np.mean(misses), np.mean(simple)))
        if kind == "trend":
            check("a steady rise is found", chosen.count("drift") > 400, {m: chosen.count(m) for m in set(chosen)})
    months = np.arange(60)
    y = 1000 + 300 * np.sin(2 * np.pi * months / 12) + rng.normal(0, 10, 60)
    f = forecast.ahead(list(y[:56]), "month")
    check("a yearly pattern is found", f.method == "season" and max(abs(s.value - v) for s, v in zip(f.steps, y[56:])) < 60, f)
    check("... but not offered with less than 3 years", "season" not in forecast._methods(35, "month") and "season" in forecast._methods(36, "month"))
    f = forecast.ahead(list(y[:36]), "month")
    check("... and with exactly 3 years there is an answer", len(f.steps) >= 1 and all(s.tests >= 6 for s in f.steps), f)


def test_limits():
    print("\n== limits ==")
    y = [100 + (i * 37) % 11 for i in range(60)]
    check("22 periods are too few", "at least 23" in (says(lambda: forecast.ahead(y[:22], "week"), forecast.NoForecast) or ""))
    for n, want in ((23, 1), (24, 2), (25, 3), (26, 4), (60, 4)):
        f = forecast.ahead(y[:n], "week")
        check(f"{n} periods: {want} ahead, each from at least 6 later tests", len(f.steps) == want and all(s.tests >= 6 for s in f.steps), f)
    check("a missing value: no forecast", says(lambda: forecast.ahead([*y[:30], None, *y[:30]], "week"), forecast.NoForecast) is not None)
    check("an infinite one: no forecast", says(lambda: forecast.ahead([*y[:30], math.inf], "week"), forecast.NoForecast) is not None)
    small = [abs(((i * 7919) % 13) - 6) for i in range(40)]
    f = forecast.ahead(small, "week", floor=0.0)
    check("a figure that cannot be below zero has no range below zero", all(s.low >= 0 and s.value >= 0 for s in f.steps))
    f = forecast.ahead(y, "week")
    check("further away is never more certain", all(b.high - b.low >= a.high - a.low for a, b in zip(f.steps, f.steps[1:])), f)
    flat = forecast.ahead([7] * 30, "week")
    check("a figure that never changes stays, by the simplest method", flat.method == "last" and [s.value for s in flat.steps] == [7] * 4)
    check("the method is said in words", "period" in f.words or "year" in f.words, f.words)


def main():
    test_band()
    test_no_peeking()
    test_range()
    test_limits()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
