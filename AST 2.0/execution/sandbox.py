"""
sandbox.py — Hardened code execution layer.

Two-layer defence:
  1. AST analysis  — catches imports, attribute access, dangerous calls
                     regardless of encoding tricks or obfuscation.
  2. Pattern guard — fast string scan as secondary check.
  3. exec() with a curated __builtins__ — a safe subset, not an empty
                     dict (see SAFE_BUILTINS below).

WHY NOT __builtins__: {} (as this used to be)
    Emptying __builtins__ entirely blocks EVERY builtin, not just
    dangerous ones — len(), round(), sum(), list(), range() all fail
    with NameError. That's not a security feature, it's collateral
    damage: it silently breaks completely ordinary pandas analysis code
    the LLM is very likely to generate (row counts via len(df), rounding
    a percentage, building a list of columns) with no security benefit,
    since none of those are attack surfaces. It even breaks the app's
    own documented prompt pattern in query_engine.py's
    build_analysis_prompt, which explicitly tells the LLM to write
    `if 'col' not in df.columns: raise ValueError('Column not found')`
    — ValueError itself is a builtin, and was unreachable under the old
    empty dict.

    SAFE_BUILTINS is an allowlist (same philosophy as sandbox_proxy.py):
    ordinary type/iteration/formatting functions and the common
    exception types, with everything actually dangerous (open, eval,
    exec, compile, input, __import__, getattr/setattr/delattr, vars,
    dir, globals, locals, breakpoint, memoryview, ...) left out. The
    AST/pattern layers above still independently block those names too
    — this is defense in depth, not a replacement for them.
"""

import ast
import builtins as _builtins_module

# ── Layer 2: string-level blocklist ──────────────────────────────────────────
BLOCKED_PATTERNS = [
    "while True", "while 1", "for(;;)",
    "open(", "eval(", "exec(",
    "os.", "sys.", "subprocess", "shutil",
    "socket", "requests", "urllib", "pathlib",
    "globals()", "locals()",
    "getattr", "setattr", "delattr",
]

BLOCKED_NAMES = {
    "open", "eval", "exec", "compile", "input",
    "__import__", "importlib", "breakpoint",
    "memoryview", "vars", "dir",
}

BLOCKED_MODULES = {
    "os", "sys", "subprocess", "shutil", "socket",
    "requests", "urllib", "pathlib", "importlib",
    "ctypes", "pickle", "shelve", "multiprocessing",
    "threading", "signal", "pty", "fcntl",
}

# Ordinary, non-dangerous builtins that legitimate analysis code needs.
# Deliberately excludes anything in BLOCKED_NAMES above, plus anything
# else with file/process/introspection access (staticmethod/classmethod/
# super/object are left out too — never needed by generated analysis code,
# and no reason to widen the surface for something unused).
_SAFE_BUILTIN_NAMES = {
    # type conversion / construction
    "int", "float", "str", "bool", "list", "dict", "tuple", "set", "frozenset",
    # iteration / aggregation
    "len", "range", "enumerate", "zip", "map", "filter", "sorted", "reversed",
    "sum", "min", "max", "any", "all", "abs", "round", "pow", "divmod",
    # read-only introspection — safe, no state access
    "isinstance", "issubclass", "type", "hasattr",
    # formatting
    "format", "repr", "ord", "chr", "hex", "oct", "bin",
    # exceptions — needed because query_engine.py's own prompt tells the
    # LLM to `raise ValueError(...)` for column-existence checks
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
    "AttributeError", "ZeroDivisionError", "StopIteration", "RuntimeError",
    "ArithmeticError", "OverflowError", "NotImplementedError", "NameError",
}

SAFE_BUILTINS = {name: getattr(_builtins_module, name) for name in _SAFE_BUILTIN_NAMES}


# ── Layer 1: AST analysis ─────────────────────────────────────────────────────
def is_code_safe_ast(code: str) -> tuple[bool, str]:
    """
    Parse the code into an AST and walk every node.
    Catches imports, dangerous calls, and blocked module attribute access.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return True, ""  # let exec() surface the syntax error

    for node in ast.walk(tree):
        # Block ALL import statements
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for name in names:
                return False, f"import '{name}' blocked"

        # Block calls to dangerous built-in names
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in BLOCKED_NAMES:
                    return False, f"call to '{node.func.id}' blocked"
            if isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name):
                    if node.func.value.id in BLOCKED_MODULES:
                        return False, f"module access '{node.func.value.id}.{node.func.attr}' blocked"

        # Defense in depth: attribute names that read/write files or evaluate
        # expressions are refused wherever they appear, even if some other
        # path ever hands generated code a raw pandas/plotly object.
        if isinstance(node, ast.Attribute) and node.attr in DENIED_ATTRS:
            return False, f"attribute '{node.attr}' blocked"

        # `case SomeType(to_csv=f)` reads the attribute to_csv without any ast.Attribute node, so the names in a
        # class pattern follow the same two rules. Real escape: `case C(_obj=raw)` returned the raw DataFrame.
        if isinstance(node, ast.MatchClass):
            for attr in node.kwd_attrs:
                if attr in DENIED_ATTRS or attr.startswith("_"):
                    return False, f"attribute '{attr}' blocked"

        # Block ANY private (underscore-prefixed) attribute access.
        # AI SECURITY — real escape found by running the evaluation harness
        # against real model output: the proxies in sandbox_proxy.py keep the
        # real object in a slot named `_obj` (`_mod`, `_con`, `_rel`, ...).
        # A slot is found by normal attribute lookup BEFORE __getattr__ runs,
        # so `df._obj` returned the raw, unproxied DataFrame and
        # `df._obj.to_csv("x.csv")` wrote a file from inside the sandbox.
        # The dunder check only catches `__x__`, not single-underscore names.
        # Nothing legitimate in analysis code needs a private attribute.
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return False, f"private attribute '{node.attr}' blocked"

        # Block attribute access on blocked modules
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name):
                if node.value.id in BLOCKED_MODULES:
                    return False, f"attribute access '{node.value.id}.{node.attr}' blocked"

        # Block Name references to dangerous identifiers
        if isinstance(node, ast.Name):
            if node.id in BLOCKED_NAMES:
                return False, f"name '{node.id}' blocked"

    return True, ""


DENIED_ATTRS = {
    "to_csv", "to_pickle", "to_excel", "to_json", "to_parquet", "to_hdf", "to_sql",
    "to_feather", "to_stata", "to_latex", "to_html", "to_markdown", "to_xml",
    "to_clipboard", "to_orc", "to_gbq", "to_xarray",
    "read_csv", "read_excel", "read_pickle", "read_json", "read_parquet", "read_sql",
    "read_html", "read_table", "read_fwf", "read_clipboard", "read_feather", "read_hdf",
    "savefig", "write_html", "write_image", "write_json", "write_kaleido",
    "open", "eval", "query", "style",
    # numpy: methods of every array and scalar, and functions of the module
    "tofile", "dump", "save", "savez", "savez_compressed", "savetxt", "memmap", "open_memmap",
    # pandas 3, matplotlib (figure.canvas.print_*) and plotly.io
    "to_iceberg", "imsave", "write_images",
    "print_figure", "print_png", "print_jpg", "print_jpeg", "print_pdf", "print_ps", "print_eps", "print_svg",
    "print_svgz", "print_tif", "print_tiff", "print_webp", "print_gif", "print_avif", "print_pgf", "print_raw",
    "print_rgba",
    # AI SECURITY - real escape (tests/execution/test_sandbox_security.py,
    # Part 7): str.format() walks attributes named INSIDE the format string,
    # e.g. '{0.__class__}'.format(df). The dangerous text lives in a string
    # literal or is built at runtime (chr(95)*2, '\\x5f'), so the text-based
    # guards cannot see it. The only way plain code reaches str.format is an
    # attribute named one of these, so refuse them. f-strings and % are fine:
    # their expressions are ordinary code and go through every check above.
    "format", "format_map", "vformat",
}


# ── Layer 2: string-level pattern guard ───────────────────────────────────────
# AI SECURITY / correctness — real false positive found on a user's dataset:
# the guard used plain substring matching on the WHOLE source, so a column
# named `total_of_special_requests` (inside a string literal, df['...']) tripped
# the "requests" pattern and the cleaning agent's fix code was rejected. The
# same flaw hit any column containing "socket", "pathlib", "...pos." ("os."),
# "reopen(" ("open("), and so on. Fix:
#   1. string literals and comments are blanked out before scanning (data/column
#      names live there; code that EXECUTES a string needs eval/exec/getattr,
#      which the AST layer and the name checks below still block), and
#   2. identifiers are matched as whole words, so `total_of_special_requests`
#      or `cos.` can never match `requests` / `os.`.
# f-strings are still scanned, since their {...} parts are real code.
import io as _io
import re as _re
import tokenize as _tokenize

_WORD_PATTERNS = [
    ("open(", r"\bopen\s*\("), ("eval(", r"\beval\s*\("), ("exec(", r"\bexec\s*\("),
    ("os.", r"\bos\s*\."), ("sys.", r"\bsys\s*\."),
    ("subprocess", r"\bsubprocess\b"), ("shutil", r"\bshutil\b"),
    ("socket", r"\bsocket\b"), ("requests", r"\brequests\b"),
    ("urllib", r"\burllib\b"), ("pathlib", r"\bpathlib\b"),
    ("globals()", r"\bglobals\s*\(\s*\)"), ("locals()", r"\blocals\s*\(\s*\)"),
    ("getattr", r"\bgetattr\b"), ("setattr", r"\bsetattr\b"), ("delattr", r"\bdelattr\b"),
]
_LOOP_PATTERNS = ["while True", "while 1", "for(;;)"]


def _strip_literals(code: str) -> str:
    """Blank out plain string literals and comments (keeping line structure).
    f-strings are left intact. On any tokenizer error, returns code unchanged
    (stricter, never looser)."""
    try:
        toks = list(_tokenize.generate_tokens(_io.StringIO(code).readline))
    except (_tokenize.TokenError, IndentationError, SyntaxError):
        return code
    lines = code.splitlines(keepends=True)
    # collect spans to blank, apply from the end so offsets stay valid
    spans = []
    for t in toks:
        if t.type == _tokenize.COMMENT:
            spans.append((t.start, t.end))
        elif t.type == _tokenize.STRING:
            prefix = _re.match(r"[A-Za-z]*", t.string).group(0).lower()
            if "f" not in prefix:
                spans.append((t.start, t.end))
    for (sr, sc), (er, ec) in sorted(spans, reverse=True):
        if sr == er:
            ln = lines[sr - 1]
            lines[sr - 1] = ln[:sc] + " " * (ec - sc) + ln[ec:]
        else:  # multi-line string: blank each covered line segment
            lines[sr - 1] = lines[sr - 1][:sc] + " " * (len(lines[sr - 1]) - sc - 1) + "\n"
            for r in range(sr, er - 1):
                lines[r] = " " * (len(lines[r]) - 1) + "\n"
            lines[er - 1] = " " * ec + lines[er - 1][ec:]
    return "".join(lines)


def is_code_safe_patterns(code: str) -> tuple[bool, str]:
    # Dunders stay blocked everywhere, strings included — nothing legitimate
    # needs `__`, and it is the classic introspection route.
    if "__" in code:
        return False, "__ (dunder) usage blocked"
    scan = _strip_literals(code)
    for pattern in _LOOP_PATTERNS:
        if pattern in scan:
            return False, f"pattern '{pattern}' blocked"
    for label, rx in _WORD_PATTERNS:
        if _re.search(rx, scan):
            return False, f"pattern '{label}' blocked"
    return True, ""


# ── Combined guard ────────────────────────────────────────────────────────────
def is_code_safe(code: str) -> tuple[bool, str]:
    """Run both layers. Both must pass."""
    safe, reason = is_code_safe_ast(code)
    if not safe:
        return False, reason
    return is_code_safe_patterns(code)


# ── No file writes while generated code runs ─────────────────────────────────
# The names above stop the known ways to write a file. This stops the rest: pandas, numpy and matplotlib have more of
# them than a list can hold (df.to_string("x.txt") wrote a file, and so did df.agg("to_csv", ...)), and many allowed
# calls return a raw pandas object. Python reports every open() to its audit hooks, also one made inside a library,
# and an exception raised in the hook stops it. DuckDB writes from C++ and is not seen here: its connection is locked
# where it is made (sandbox_limits.py).
import os as _os
import sys as _sys
import threading as _threading
from contextlib import contextmanager as _contextmanager

WRITE_REFUSED = "Security block: generated code may not write or change files"
_WRITE_FLAGS = _os.O_WRONLY | _os.O_RDWR | _os.O_APPEND | _os.O_CREAT | _os.O_TRUNC
_CHANGE_EVENTS = {"os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.link", "os.symlink", "os.truncate"}
_running = _threading.local()                   # only the thread that runs generated code is held to this
_hook_lock = _threading.Lock()
_hook_added = False


class SandboxWriteRefused(PermissionError):
    """A library that can do without the file, such as Python's own .pyc cache, handles it like any PermissionError."""


def _refuse_writes(event, args):
    if not getattr(_running, "generated_code", False):
        return
    if event == "open":
        _path, mode, flags = args
        writes = bool(flags & _WRITE_FLAGS) if isinstance(flags, int) else False
        if writes or (isinstance(mode, str) and set(mode) & set("wax+")):
            raise SandboxWriteRefused(WRITE_REFUSED)
    elif event in _CHANGE_EVENTS:
        raise SandboxWriteRefused(WRITE_REFUSED)


@_contextmanager
def no_file_writes():
    """Refuses every file write by this thread until the block ends. Reading is not affected."""
    global _hook_added
    with _hook_lock:
        if not _hook_added:
            _sys.addaudithook(_refuse_writes)   # Python cannot remove a hook again, so it is added once
            _hook_added = True
    before = getattr(_running, "generated_code", False)
    _running.generated_code = True
    try:
        yield
    finally:
        _running.generated_code = before


# ── Hardened exec ─────────────────────────────────────────────────────────────
def safe_exec(code: str, local_vars: dict) -> tuple[bool, str]:
    """
    Execute code in a hardened sandbox.
    - Runs both safety layers before exec.
    - Passes SAFE_BUILTINS (a curated allowlist) instead of the full
      builtins module — ordinary functions work, dangerous ones don't
      exist in the namespace at all.
    - Refuses every file write while the code runs (no_file_writes).
    """
    safe, reason = is_code_safe(code)
    if not safe:
        return False, f"Security block: {reason}"
    try:
        # ONE namespace for globals and locals. With two separate dicts,
        # Python resolves names inside comprehensions, lambdas and nested
        # functions against the globals dict only, so ordinary code like
        #   [c for c in df.columns if np.issubdtype(df[c].dtype, np.number)]
        # failed with "name 'np' is not defined". The namespace still only
        # holds the proxied df/pd/np/px objects plus SAFE_BUILTINS, so this
        # exposes nothing new. (Found by the held-out eval.)
        local_vars["__builtins__"] = SAFE_BUILTINS
        with no_file_writes():
            exec(code, local_vars)
        return True, ""
    except Exception as e:
        return False, str(e)
