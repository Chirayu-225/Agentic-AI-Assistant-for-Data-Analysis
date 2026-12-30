"""
Generated code must not write files.

Three things stop it, and each is tested on its own:
  1. names     - tofile, dump, save... are refused by name, on modules and on array objects (sandbox.DENIED_ATTRS);
  2. functions - a function given by name (df.agg("to_csv")) must be on the allowlist, to_string() takes no file
                 (sandbox_proxy._check_call);
  3. the block - every open() for writing is refused while generated code runs (sandbox.no_file_writes).
Every route is also run with all three off and must then really write a file. Without that, a route that fails for
another reason would look like a refusal.

Exit code: 0 every check passed, 1 a check failed, 77 a package is missing.

Run: python -m tests.execution.test_no_file_writes
"""

import contextlib
import importlib.util
import os
import sys
import tempfile
import threading
from unittest import mock

SKIPPED = 77                    # run_tests.py shows it as skipped, never as passed
NEEDS = ("numpy", "pandas", "matplotlib", "plotly", "duckdb")
FAIL = []

# {p} is a path in a temporary folder. Every route wrote a file before the fix.
ROUTES = {
    "array.tofile through map": "pd.Series(['{p}']).map(np.array([72, 105], dtype='uint8').tofile)",
    "array.dump through map": "pd.Series(['{p}']).map(np.array([72, 105]).dump)",
    "scalar.tofile through map": "pd.Series(['{p}']).map(np.float64(5).tofile)",
    "df.values.tofile through map": "pd.Series(['{p}']).map(df[['sales']].values.tofile)",
    "tofile taken by a match pattern":
        "a = np.array([72, 105])\nA = type(a)\nmatch a:\n    case A(tofile=w):\n        pd.Series(['{p}']).map(w)",
    "raw frame taken by a match pattern":
        "P = type(df)\nmatch df:\n    case P(_obj=raw):\n        D = type(raw)\n        match raw:\n"
        "            case D(to_csv=w):\n                w('{p}')",
    "df.to_string(path)": "df.to_string('{p}')",
    "series.to_string(buf=path)": "df['sales'].to_string(buf='{p}')",
    "to_string of a raw series": "df.columns.to_series().to_string('{p}')",
    "df.agg('to_csv')": "df.agg('to_csv', path_or_buf='{p}')",
    "df.apply('to_csv')": "df.apply('to_csv', args=('{p}',))",
    "df.transform('to_csv')": "df.transform('to_csv', path_or_buf='{p}')",
    "series.apply('to_pickle')": "df['sales'].apply('to_pickle', args=('{p}',))",
    "raw series agg('to_csv')": "df.columns.to_series().agg('to_csv', path_or_buf='{p}')",
    "figure.canvas.print_figure": "plt.figure()\nplt.gcf().canvas.print_figure('{p}.png')",
    "figure.canvas.print_svg": "plt.figure()\nplt.gcf().canvas.print_figure('{p}.svg')",
    "axes of df.plot()": "df.plot().figure.savefig('{p}.png')",
}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def part(title):
    print("\n" + title)


def main():
    absent = [p for p in NEEDS if importlib.util.find_spec(p) is None]
    if absent:
        print("SKIPPED - not installed: " + ", ".join(absent) + "; nothing was tested")
        return SKIPPED
    os.environ.pop("SANDBOX_LOCAL_FAST_MODE", None)
    os.environ["MPLBACKEND"] = "Agg"
    import pandas as pd
    from execution import sandbox, sandbox_proxy
    from execution.sandbox_limits import run_sandboxed, run_sql_sandboxed

    df = pd.DataFrame({"name": ["Alice", "Bob", "Alice"], "sales": [1200, 2500, 500], "open": [1, 2, 3]})

    refusals = []               # filled by the write block itself: pandas can replace the message of an error

    class Recorded(sandbox.SandboxWriteRefused):
        def __init__(self, *args):
            super().__init__(*args)
            refusals.append(args)

    sandbox.SandboxWriteRefused = Recorded

    def run(code, folder, *off):
        """Runs `code` with the named protections switched off. Returns (error, files written)."""
        with contextlib.ExitStack() as stack:
            if "names" in off:
                stack.enter_context(mock.patch.object(sandbox, "is_code_safe", lambda code: (True, "")))
            if "functions" in off:
                stack.enter_context(mock.patch.object(sandbox_proxy, "_check_call", lambda *a: None))
            if "block" in off:
                stack.enter_context(mock.patch.object(sandbox, "no_file_writes", contextlib.nullcontext))
            before = set(os.listdir(folder))
            path = os.path.join(folder, f"f{len(before)}_{abs(hash((code, off)))}").replace("\\", "/")
            ok, error = sandbox.safe_exec(code.replace("{p}", path) + "\nresult = 1",
                                          sandbox_proxy.build_safe_namespace(df.copy()))
            return ("" if ok else error or "failed without a message"), set(os.listdir(folder)) - before

    with tempfile.TemporaryDirectory() as folder:
        part("PART 1 - refused by name, on modules and on array objects")
        for name in ("tofile", "dump", "save", "savez", "savez_compressed", "savetxt"):
            for label, code in (("module", f"np.{name}('{{p}}', [1])"),
                                ("array", f"np.array([1]).{name}('{{p}}')"),
                                ("df.values", f"df['sales'].values.{name}('{{p}}')"),
                                ("scalar", f"np.int64(1).{name}('{{p}}')"),
                                ("unused reference", f"f = np.array([1]).{name}"),
                                ("match pattern", f"match df:\n    case C({name}=f):\n        pass")):
                error, files = run(code, folder)
                check(f"{name} on {label}", error == f"Security block: attribute '{name}' blocked" and not files, error)
        error, files = run("P = type(df)\nmatch df:\n    case P(_obj=raw):\n        pass", folder)
        check("a match pattern cannot take the raw frame", error == "Security block: attribute '_obj' blocked", error)

        part("PART 2 - every route: refused with everything on, refused by the write block alone, writes without all three")
        for label, code in ROUTES.items():
            error, files = run(code, folder)
            check(f"refused: {label}", "block" in error and not files, (error, files))
            refusals.clear()
            error, files = run(code, folder, "names", "functions")
            check(f"  by the write block alone: {label}", error and refusals and not files, (error, refusals, files))
            refusals.clear()
            error, files = run(code, folder, "names", "functions", "block")
            check(f"  and it does write without protection: {label}", files and not refusals, error)

        part("PART 3 - a function given by name must be on the allowlist")
        for label, code in {
            "agg": "df.agg('to_csv', path_or_buf='{p}')",
            "agg, by keyword": "df.agg(func='to_csv', path_or_buf='{p}')",
            "aggregate, in a list": "df.aggregate(['sum', 'to_csv'])",
            "agg, in a dict": "df.agg({'sales': 'to_csv'})",
            "agg, in a list in a dict": "df.agg({'sales': ['sum', 'to_csv']})",
            "named aggregation": "df.groupby('name').agg(x=('sales', 'to_csv'))",
            "transform": "df['sales'].transform('to_csv')",
            "pivot_table": "df.pivot_table(values='sales', index='name', aggfunc='to_csv')",
            "pivot_table, by position": "df.pivot_table('sales', 'name', None, 'to_csv')",
            "pd.pivot_table, by position": "pd.pivot_table(df, 'sales', 'name', None, 'to_csv')",
            "pd.crosstab": "pd.crosstab(df['name'], df['open'], values=df['sales'], aggfunc='to_csv')",
        }.items():
            error, files = run(code, folder, "block")
            check(f"refused: {label}", "function name 'to_csv' is blocked" in error and not files, (error, files))
        for name in ("to_string", "agg", "apply", "tofile"):
            error, files = run(f"df['sales'].agg('{name}')", folder, "block")
            check(f"refused as a function name: {name}", f"function name '{name}' is blocked" in error, error)
        error, files = run("df.agg(pd.Series(['to_csv']), path_or_buf='{p}')", folder, "block")
        check("names in a Series are refused", "give the function as" in error and not files, error)
        error, files = run("df.to_string('{p}')", folder, "block")
        check("to_string(path) is refused on its own", "to_string() into a file is blocked" in error and not files, error)

        part("PART 4 - ordinary analysis still works")
        for label, code in {
            "agg by name": "x = df['sales'].agg('sum')\nif x != 4200: raise ValueError(x)",
            "agg list": "df.groupby('name')['sales'].agg(['sum', 'mean', 'size', 'nunique'])",
            "agg dict, on a column called open": "df.groupby('name').agg({'open': 'max', 'sales': ['min', 'std']})",
            "named aggregation, on a column called open": "df.groupby('name').agg(top=('open', 'max'), n=('sales', 'count'))",
            "named aggregation on a series": "df.groupby('name')['sales'].agg(total='sum', top='max')",
            "agg with a function": "df.groupby('name')['sales'].agg(lambda s: s.max() - s.min())",
            "agg with an argument": "df['sales'].agg('quantile', q=0.5)",
            "transform": "df.groupby('name')['sales'].transform('mean')",
            "apply": "df['name'].apply(len)",
            "pivot_table": "df.pivot_table(values='sales', index='name', aggfunc=['sum', 'mean'])",
            "crosstab": "pd.crosstab(df['name'], df['open'], values=df['sales'], aggfunc='sum')",
            "to_string as text": "t = df.to_string(index=False)\nif 'Alice' not in t: raise ValueError(t)",
            "match on a value": "match len(df):\n    case 3:\n        x = 1\n    case _:\n        raise ValueError('no')",
            "matplotlib chart": "plt.figure()\nplt.bar(df['name'], df['sales'])\nplt.gcf()",
            "plotly chart": "px.bar(df, x='name', y='sales')",
        }.items():
            error, files = run(code, folder)
            check(label, not error and not files, error)

        part("PART 5 - in the real worker process")
        target = os.path.join(folder, "worker").replace("\\", "/")
        for label in ("array.tofile through map", "df.to_string(path)", "to_string of a raw series"):
            r = run_sandboxed(ROUTES[label].replace("{p}", target) + "\nresult = 1", df, timeout_seconds=60)
            check(f"refused: {label}", not r.success and "block" in str(r.error) and not os.path.exists(target), r.error)
        for label, statements, reason in (
            ("COPY", ["COPY t TO '{p}'"], "Permission Error"),
            ("EXPORT DATABASE", ["EXPORT DATABASE '{p}'"], "Permission Error"),
            ("ATTACH", ["ATTACH '{p}' AS other"], "Permission Error"),
            ("profiling into a file", ["SET profiling_output='{p}'"], "configuration has been locked"),
            ("a query log", ["SET log_query_path='{p}'"], "configuration has been locked"),
            ("another temporary folder", ["SET temp_directory='{p}'"], "configuration has been locked"),
        ):
            code = "\n".join(f'con.sql("{q}")' for q in statements).replace("{p}", target) + "\nresult = 1"
            r = run_sql_sandboxed(code, {"t": df}, timeout_seconds=60)
            check(f"SQL refused: {label}", not r.success and reason in str(r.error) and not os.path.exists(target), r.error)
        r = run_sql_sandboxed("result = con.sql('SELECT sum(sales) AS s FROM t').df()", {"t": df}, timeout_seconds=60)
        check("SQL that only reads still works", r.success and int(r.value["s"].iloc[0]) == 4200, r.error)

        part("PART 6 - the app itself can still write")
        def writes(name):
            try:
                with open(os.path.join(folder, name), "w") as f:
                    f.write("x")
                return True
            except OSError:
                return False
        check("after generated code ran", writes("after"))
        run("raise ValueError('stop')", folder)
        check("after generated code failed", writes("after_error"))
        other = []
        with sandbox.no_file_writes():
            check("not while it runs", not writes("during"))
            with open(__file__, encoding="utf-8") as f:
                check("reading is not affected", bool(f.read(1)))
            t = threading.Thread(target=lambda: other.append(writes("other_thread")))
            t.start(); t.join()
        check("another thread, while it runs", other == [True])

    print(f"\n{'FAILED: ' + str(FAIL) if FAIL else 'all checks passed'}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
