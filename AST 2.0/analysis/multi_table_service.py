"""
multi_table_service.py — natural-language questions across several
uploaded datasets at once, joined via real SQL (DuckDB).

WHY THIS EXISTS
    Every other query feature in this app answers a question about ONE
    dataset. This is for "how does X in file A relate to Y in file B" —
    genuinely needs a join, which pandas can do but SQL expresses far
    more naturally (and is what "SQL-esque" queries actually means).

WHY DUCKDB *INSIDE* THE EXISTING SANDBOX, NOT A NEW EXECUTION PATH
    The two options considered: (a) widen the Python sandbox so
    generated code can hold several named DataFrames and write pandas
    joins itself, or (b) run generated SQL text through DuckDB. SQL is
    the better fit for "SQL-esque" — but a naive version of (b) (just
    execute whatever SQL text the LLM writes) has its own real risk:
    DuckDB's SQL syntax itself has built-in functions
    (read_csv/read_parquet, the httpfs extension) that can read
    arbitrary local files or even fetch from a URL — a text-level
    keyword denylist trying to catch every way SQL could invoke those
    is fragile and easy to route around with creative phrasing.

    DuckDB has a real, engine-level answer to this:
    `enable_external_access=False` on the connection, verified (not
    assumed) to block read_csv/httpfs/ATTACH-to-file/INSTALL regardless
    of how the SQL is phrased, while registered-DataFrame joins keep
    working normally. Running that connection INSIDE the existing
    sandboxed subprocess (sandbox_limits.run_sql_sandboxed) adds a
    second, independent layer on top for free: the existing AST guard
    (sandbox.py) unconditionally blocks EVERY `import` statement, so
    generated code can't `import duckdb` itself to get a fresh,
    unrestricted connection — the only DuckDB connection it can ever
    touch is the one this module locks down before generated code sees
    a single line of it (sandbox_proxy.SafeDuckDBConnection wraps that
    connection down to just `.sql()`, nothing else).

WHY NOT AUTOMATIC JOIN-KEY DETECTION BEYOND "SAME COLUMN NAME"
    _find_likely_join_keys() below only looks for identically-named
    columns across tables (e.g. "customer_id" in both `orders` and
    `customers`) — a real but deliberately narrow heuristic. It's a
    hint handed to the LLM, not a decision made for it: the LLM still
    reads full schemas and can join on differently-named columns if the
    question calls for it. Widening this heuristic (fuzzy name
    matching, type-based guessing) risks confidently suggesting a WRONG
    join key, which is worse than suggesting none.
"""

from __future__ import annotations

import io
import os
import re
import tempfile

import numpy as np
import pandas as pd

from data_cleaning.cleaning import rule_based_clean
from ingestion import workbook
from ingestion.file_reader import read_tabular_file, should_use_large_csv_path, MAX_RESULT_ROWS
from ingestion import file_reader as _file_reader
from ingestion.date_display import show_plain_dates
from llm import gate
from llm.resilience import UserFacingError
from security import sending
from security.error_scrub import plain_run_error
from security.error_values import for_the_ai


def _json_safe(value):
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value) if not np.isnan(value) else None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, float) and np.isnan(value):
        return None
    return value


def _records(df: pd.DataFrame, max_rows: int = MAX_RESULT_ROWS) -> tuple[list[dict], int, bool]:
    """Returns (records, total_row_count, truncated) — same cap and same
    rationale as analysis_service._dataframe_to_records: a join can fan
    out to far more rows than either input table had, so this is at
    least as likely to matter here as on the single-dataset path."""
    total = len(df)
    df = show_plain_dates(df)          # decided on the whole column, before the cut below
    truncated = total > max_rows
    if truncated:
        df = df.head(max_rows)
    df = df.where(pd.notnull(df), None)
    records = [{k: _json_safe(v) for k, v in row.items()} for row in df.to_dict(orient="records")]
    return records, total, truncated


def _unreadable(filename: str, exc: Exception) -> dict:
    print(f"[multi-table] could not read {filename!r}: {type(exc).__name__}: {exc}", flush=True)
    words = workbook.reason(exc, "It could not be read as a table. Check that it is a valid CSV or Excel file.")
    return {"success": False, "error": f"'{filename}': {words}"}


def sanitize_alias(raw_alias: str, fallback: str) -> str:
    """Table aliases become real SQL identifiers (used directly in
    con.register() and referenced in generated SQL) — must be
    alphanumeric/underscore only and not start with a digit, regardless
    of what the frontend sent. Never trust a name crossing this
    boundary unchecked, even though the frontend already tries to
    generate sane ones from filenames."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", raw_alias).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"t_{cleaned}" if cleaned else fallback
    return cleaned.lower()


def _find_likely_join_keys(named_dfs: dict[str, pd.DataFrame]) -> list[str]:
    """Columns appearing (by exact name) in 2+ tables — a hint, not a
    decision. See this module's docstring for why this stays narrow."""
    column_to_tables: dict[str, list[str]] = {}
    for alias, df in named_dfs.items():
        for col in df.columns:
            column_to_tables.setdefault(col, []).append(alias)
    return [
        f"{col}: appears in {', '.join(tables)}"
        for col, tables in column_to_tables.items()
        if len(tables) > 1
    ]


_KEY_LIKE = re.compile(r"(^|_)(id|code|key|sku|no|num|number|ref|reference|uuid|guid)$", re.I)

# A shared column whose NAME isn't key-like still links two tables when its VALUES behave like an
# identifier: text, nearly unique in at least one table, and largely the same values on both sides.
# Deliberately text-only: numeric columns (amount, quantity, year) overlap by coincidence.
_VALUE_KEY_MIN_ROWS = 5
_VALUE_KEY_UNIQUE = 0.9
_VALUE_KEY_OVERLAP = 0.5


def _is_text(s: pd.Series) -> bool:
    return pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s)


def _values_look_like_key(a: pd.Series, b: pd.Series) -> bool:
    if not (_is_text(a) and _is_text(b)):
        return False
    va, vb = a.dropna().astype(str).str.strip(), b.dropna().astype(str).str.strip()
    va, vb = va[va != ""], vb[vb != ""]
    if len(va) < _VALUE_KEY_MIN_ROWS or len(vb) < _VALUE_KEY_MIN_ROWS:
        return False
    ua, ub = set(va), set(vb)
    if max(len(ua) / len(va), len(ub) / len(vb)) < _VALUE_KEY_UNIQUE:
        return False
    small, big = (ua, ub) if len(ua) <= len(ub) else (ub, ua)
    return len(small & big) / len(small) >= _VALUE_KEY_OVERLAP


def _any_value_matches(a_df: pd.DataFrame, b_df: pd.DataFrame, on: list[str]) -> bool:
    ka = set(map(tuple, a_df[on].dropna().astype(str).values.tolist()))
    kb = set(map(tuple, b_df[on].dropna().astype(str).values.tolist()))
    return bool(ka & kb)


def _link_details(a_df: pd.DataFrame, b_df: pd.DataFrame, on: list[str], complete: bool) -> dict:
    """Cardinality, orphans and key-type agreement for one a<->b link.

    The classic analytics error this guards against is FAN-OUT: joining
    orders (one row per order) to order_items (many rows per order) and
    then summing an order-level column such as shipping_fee, which counts
    each order once per item. Knowing which side is unique is what lets the
    model (and the user) avoid it. Only computed when both tables are fully
    loaded — a large file is only sampled, so its uniqueness is unknown."""
    if not complete:
        return {"kind": "unknown (large file only sampled)", "aUnique": None, "bUnique": None,
                "orphansInA": None, "orphansInB": None, "typeMismatch": False}
    ka = a_df[on].dropna().astype(str)
    kb = b_df[on].dropna().astype(str)
    a_unique = not ka.duplicated().any()
    b_unique = not kb.duplicated().any()
    kind = {(True, True): "one-to-one", (True, False): "one-to-many",
            (False, True): "many-to-one", (False, False): "many-to-many"}[(a_unique, b_unique)]
    a_keys = set(map(tuple, ka.values.tolist()))
    b_keys = set(map(tuple, kb.values.tolist()))
    orphans_in_a = int(sum(1 for k in map(tuple, ka.values.tolist()) if k not in b_keys))
    orphans_in_b = int(sum(1 for k in map(tuple, kb.values.tolist()) if k not in a_keys))
    mismatch = any(
        pd.api.types.is_numeric_dtype(a_df[c]) != pd.api.types.is_numeric_dtype(b_df[c]) for c in on)
    return {"kind": kind, "aUnique": a_unique, "bUnique": b_unique,
            "orphansInA": orphans_in_a, "orphansInB": orphans_in_b, "typeMismatch": mismatch}


def describe_relationships(named_dfs: dict[str, pd.DataFrame], partial: frozenset = frozenset()) -> dict:
    """Which tables can be joined to which, worked out from column names
    and values (deterministic — no AI). Two tables are linked when they share
    an ID-like column name (customer_id, order_id, sku, ref, uuid...) or a text
    column whose values behave like an identifier on both sides (mostly
    unique, mostly the same values; basis "values"). When both tables are
    fully loaded, a shared key NAME whose values never match is not a link:
    it is reported under "nameOnly" instead. Groups are the
    sets of tables reachable from one another through such links; a table
    in a group of one can't be joined to anything uploaded.

    Shown to the user with every result and given to the model, so "these
    four tables can't all be joined" comes with WHICH ones can and what
    is missing, instead of an empty result. (Found in review: customers,
    order_items and products uploaded without orders.csv returned 0 rows
    and a misleading "only common key is product_id".)"""
    aliases = list(named_dfs)
    cols = {a: {str(c) for c in named_dfs[a].columns} for a in aliases}
    links, name_only = [], []
    for i, a in enumerate(aliases):
        for b in aliases[i + 1:]:
            complete = a not in partial and b not in partial
            shared = cols[a] & cols[b]
            on = sorted(c for c in shared if _KEY_LIKE.search(c))
            basis = "name"
            if on and complete:
                # Keep only key columns that actually share values; a name match alone joins nothing.
                matching = [c for c in on if _any_value_matches(named_dfs[a], named_dfs[b], [c])]
                for c in on:
                    if c not in matching:
                        name_only.append({"a": a, "b": b, "column": c})
                on = matching
            if not on and complete:
                on = sorted(c for c in shared
                            if _values_look_like_key(named_dfs[a][c], named_dfs[b][c]))
                basis = "values"
            if on:
                links.append({"a": a, "b": b, "on": on, "basis": basis,
                              **_link_details(named_dfs[a], named_dfs[b], on, complete)})
    parent = {a: a for a in aliases}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for l in links:
        parent[find(l["a"])] = find(l["b"])
    groups: dict[str, list[str]] = {}
    for a in aliases:
        groups.setdefault(find(a), []).append(a)
    group_list = sorted(groups.values(), key=len, reverse=True)
    unlinked = [g[0] for g in group_list if len(g) == 1]
    # For an unlinked table, name the ID columns it has, so the user knows
    # what kind of table would connect it ("needs a table with customer_id").
    id_cols = {a: sorted(c for c in cols[a] if _KEY_LIKE.search(c)) for a in unlinked}
    return {
        "links": links,
        "groups": group_list,
        "allConnected": len(group_list) == 1,
        "unlinked": [{"table": a, "idColumns": id_cols[a]} for a in unlinked],
        "nameOnly": name_only,
    }


def _relationships_text(rel: dict) -> str:
    lines = ["\nHow the tables connect (from shared ID-column names and values, checked on the data):"]
    for l in rel["links"]:
        a, b, on = l["a"], l["b"], ", ".join(l["on"])
        kind = l.get("kind", "")
        via = " (matched on values, not on the column name)" if l.get("basis") == "values" else ""
        lines.append(f"  {a} <-> {b} on {on}: {kind}{via}")
        one, many = (a, b) if kind == "one-to-many" else (b, a) if kind == "many-to-one" else (None, None)
        if one:
            lines.append(
                f"    FAN-OUT: each {one} row matches many {many} rows. Per-line maths using a {one} "
                f"column is fine (e.g. quantity * unit_price). But a TOTAL of a {one}-level column "
                f"(a value that belongs to the {one} row itself, like an order's shipping fee or a "
                f"customer's credit limit) gets counted once per {many} row — aggregate {many} to the "
                f"{on} level in a subquery first, or take the {one} values from {one} on its own.")
        elif kind == "many-to-many":
            lines.append(f"    MANY-TO-MANY: joining multiplies rows on both sides; aggregate one side to "
                         f"the key first, or say the question can't be answered reliably.")
        if l.get("orphansInA"):
            lines.append(f"    {l['orphansInA']} {a} row(s) have no matching {b} row (an INNER JOIN drops them).")
        if l.get("orphansInB"):
            lines.append(f"    {l['orphansInB']} {b} row(s) have no matching {a} row (an INNER JOIN drops them).")
        if l.get("typeMismatch"):
            lines.append(f"    Key types differ (text vs number): CAST both sides to VARCHAR when joining.")
    for n in rel.get("nameOnly", []):
        lines.append(f"  {n['a']} and {n['b']} both have {n['column']}, but no values match: "
                     f"do NOT join on {n['column']} (it would return no rows).")
    if not rel["links"]:
        lines.append("  no two tables share an ID-like column")
    if rel["allConnected"]:
        lines.append("  All tables are connected.")
    else:
        lines.append("  NOT all tables are connected. Groups that can be joined: "
                     + "; ".join(" + ".join(g) for g in rel["groups"]))
    return "\n".join(lines)


def _table_text(alias: str, df: pd.DataFrame, large: bool) -> str:
    """What the AI is told about one table of a join. AI SECURITY: these are real sample rows. Columns with personal data are
    withheld here, and the whole text is redacted and fenced by _build_schema_text. At the level Strict there are no sample rows."""
    from security.pii_redaction import mask_personal_columns
    cols = ", ".join(f"{c} ({df[c].dtype})" for c in df.columns)
    sample = f"\n  sample rows: {mask_personal_columns(df.head(3)).to_dict(orient='records')}" if sending.values_allowed() else ""
    row_count_text = "large file, exact row count not loaded — schema/sample only" if large else f"{len(df)} rows"
    return f"TABLE '{alias}' ({row_count_text}):\n  columns: {cols}{sample}"


def what_is_sent(csv_bytes: bytes, filename: str, table: pd.DataFrame | None = None):
    """The same for the line a person sees before the first join question (analysis_service.Sent)."""
    from analysis.analysis_service import Sent, table_or_sample
    from security.pii_redaction import personal_columns, redact_pii
    df, large = table_or_sample(csv_bytes, filename, table)
    rows = min(len(df), 3) if sending.values_allowed() else 0
    text = redact_pii(_table_text(sanitize_alias(filename.rsplit(".", 1)[0], fallback="table"), df, large))[0]
    return Sent(text, [str(c) for c in df.columns], [str(c) for c in personal_columns(df.columns)], [], [], rows)


def _build_schema_text(named_dfs: dict[str, pd.DataFrame], large_aliases: frozenset[str] = frozenset()) -> str:
    """`named_dfs` may hold a SAMPLE DataFrame (not the real, full table)
    for any alias in `large_aliases` — see run_multi_table_query's large-
    file branch. len(df) would silently print the sample's row count as
    if it were the real one in that case, so it's called out explicitly
    instead of just being wrong."""
    sections = []
    for alias, df in named_dfs.items():
        sections.append(_table_text(alias, df, alias in large_aliases))

    join_keys = _find_likely_join_keys(named_dfs)
    join_key_text = (
        "\nLikely join keys (identical column name across tables):\n  " + "\n  ".join(join_keys)
        if join_keys else ""
    ) + _relationships_text(describe_relationships(named_dfs, frozenset(large_aliases)))
    from security.pii_redaction import redact_pii_logged
    from security.prompt_injection_guard import wrap_untrusted
    text = "\n\n".join(sections) + join_key_text
    return wrap_untrusted(
        redact_pii_logged(text, context="multi-table schema and sample rows"),
        source_label="multi-table schema and sample rows",
    )


def build_multi_table_prompt(schema_text: str, query: str) -> str:
    return f"""You are a data analyst answering a question that requires
querying — and likely joining — multiple datasets, using SQL
(DuckDB syntax, which is close to standard SQL).

{schema_text}

User's question: {query}

Write ONE SQL query answering this question. Respond in exactly this
format — a one-sentence reasoning line, then ONE python code block:

REASONING: <which tables you're using and why, one sentence>

```python
result = con.sql(\"\"\"
<your SQL query here>
\"\"\").df()
```

Rules:
- Only reference tables and columns listed above — never invent one.
- The only operation available is con.sql(...).df() — nothing else.
- Prefer explicit JOIN ... ON clauses over implicit/comma joins.
- If NOT all tables can be joined (see "How the tables connect"), don't
  return an empty result: join the largest group that CAN be joined and
  answer as much as that allows. In REASONING, name each table you left
  out and what it would need to connect (e.g. "customers was left out:
  nothing uploaded links customer_id to order_id — an orders table with
  both columns would").
- Never invent a join on columns that only look similar by accident.
- Respect every FAN-OUT note above: never SUM/AVG a column from the "one"
  side of a one-to-many join without first aggregating the "many" side
  (or deduplicating). Double counting is the most common join error.
- If even that can't answer the question, write a query that returns an
  empty result, and say why in REASONING rather than guessing.
"""


def _parse_sql_response(raw: str) -> tuple[str, str]:
    """Splits the response into (reasoning, code) — same REASONING +
    ```python block pattern used by cleaning_agent.py and
    auto_analyze_service.py, so no new parsing convention to learn."""
    code_match = re.search(r"```(?:python)?\s*(.*?)```", raw, re.DOTALL)
    code = code_match.group(1).strip() if code_match else ""

    reasoning_match = re.search(r"REASONING\s*:\s*(.+)", raw.replace("**", ""))
    reasoning = reasoning_match.group(1).strip() if reasoning_match else ""
    return reasoning, code


COUNT_TIMEOUT_S = 15


def _full_row_count(query, dataframe_tables: dict, file_tables: dict, rows: int) -> int | None:
    """How many rows the query has without its LIMIT, or None when that cannot be known cheaply. It is the model's own
    SQL, so it is counted in the sandbox too; a very large file is not read a second time for it."""
    from analysis import join_check
    from execution.sandbox_limits import run_multi_table_mixed_sql_sandboxed, DEFAULT_MEMORY_MB
    from llm import resilience
    if file_tables or not join_check.needs_total(query, rows) or resilience.remaining() < COUNT_TIMEOUT_S + 5:
        return None
    sql = query.without_limit()
    if not sql:
        return None
    counting = "SELECT count(*) AS n FROM (" + sql + ") AS whole_result"
    out = run_multi_table_mixed_sql_sandboxed(f"result = con.sql({counting!r}).df()", dataframe_tables, {},
                                              timeout_seconds=COUNT_TIMEOUT_S, memory_mb=DEFAULT_MEMORY_MB)
    return int(out.value.iloc[0, 0]) if out.success and isinstance(out.value, pd.DataFrame) else None


def _presented(query, frames: dict, result: pd.DataFrame, total: int | None) -> dict:
    """The chart, takeaway and plain-English summary (join_present.py); each is absent when its rule does not apply."""
    from analysis import join_check, join_present, sql_reader
    found = sql_reader.selects(query, {t: list(f.columns) for t, f in frames.items()}) if query else []
    outer = found[0] if found and found[0].node is query.node else None
    chart = join_present.pick_chart(result)
    additive = bool(chart) and join_present.adds_up(outer, result, chart["yName"])
    # Every row is here when no LIMIT cut the result, or when the count without it came out the same.
    complete = query is not None and (total == len(result) or not join_check.may_be_cut(query, len(result)))
    return {"chart": chart, "summary": join_present.summarise(query, outer),
            "takeaway": join_present.takeaway(result, chart, additive, complete)}


def _examine_result(code: str, frames: dict, dataframe_tables: dict, file_tables: dict, result: pd.DataFrame, shown: int,
                    session_id: str) -> dict:
    """What the page shows about the result besides its rows. None of it can cost the user the answer: a part that fails
    is left out, and the rest is shown."""
    from analysis import join_check, sql_reader
    from storage import result_store
    query, total, out = None, None, {}

    def attempt(what, make):
        try:
            return make()
        except Exception as e:
            print(f"[multi-table] {what} failed: {type(e).__name__}: {e}", flush=True)
            return None
    query = attempt("reading the query", lambda: sql_reader.read_query(code))
    total = attempt("counting the rows", lambda: _full_row_count(query, dataframe_tables, file_tables, len(result)))
    check = attempt("the result check", lambda: join_check.build_check(query, frames, set(file_tables), result, shown, total))
    if check:
        out["joinCheck"] = check
    out.update(attempt("the chart and summary", lambda: _presented(query, frames, result, total)) or {})
    out["resultId"] = attempt("keeping the result", lambda: result_store.put(session_id, result))
    return out


def run_multi_table_query(datasets: list[dict], query: str, session_id: str) -> dict:
    """Skips byte-identical duplicate uploads, runs the query, and attaches
    the relationship map (which tables link, which don't) plus any notes
    to EVERY response — success or failure — so the UI can always show
    why a join did or didn't happen."""
    import hashlib
    notes: list[str] = []
    seen: dict[str, str] = {}
    unique = []
    for ds in datasets:
        digest = hashlib.sha256(ds["csv_bytes"]).hexdigest()
        if digest in seen:
            notes.append(f"'{ds['filename']}' (as '{ds['alias']}') is identical to "
                         f"'{seen[digest]}' and was skipped.")
            continue
        seen[digest] = ds["alias"]
        unique.append(ds)
    info: dict = {}
    out = _run_multi_table_query(unique, query, session_id, info)
    out["notes"] = notes + info.get("notes", [])
    if "relationships" in info:
        out["relationships"] = info["relationships"]
    return out


def _run_multi_table_query(datasets: list[dict], query: str, session_id: str, info: dict) -> dict:
    """
    datasets: [{"alias": str, "csv_bytes": bytes, "filename": str, "table": DataFrame or absent}, ...]

    Each dataset is routed individually, on its own size — a join isn't
    "small" or "large" as a whole, one table in it can be either:
      - CSV/TXT over file_reader.LARGE_FILE_THRESHOLD_BYTES: never
        pd.read_csv()'d. Written to a temp file and handed to the sandbox
        as a file path — sandbox_limits.run_multi_table_mixed_sql_sandboxed
        loads it via DuckDB's own CSV engine inside the worker, exactly
        like the single-dataset large-file path
        (sandbox_limits.run_large_csv_sql_sandboxed). Before this, EVERY
        dataset in a join went through read_tabular_file() regardless of
        size, so one large table in a join hit the same ceiling the
        large-file path exists to remove from single-dataset analysis —
        this was the actual gap, not something this function's small-file
        branch below ever had.
      - Everything else (small CSV/TXT, or any XLSX/XLS — Excel has no
        out-of-core engine here, see file_reader.py's module docstring,
        so it always takes this branch regardless of size): read fully
        via read_tabular_file() and rule-cleaned, same as any single-CSV
        upload, exactly as before.

    Rule-based cleaning only runs on the small-file branch, deliberately
    consistent with analysis_service._run_large_csv_analysis, which
    doesn't run it either: cleaning here means rule_based_clean() over a
    full pandas DataFrame, which is exactly the cost the large-file
    branch exists to avoid paying. Not a silent gap — a large table
    joining alongside a cleaned small one may still have the raw currency
    symbols/inconsistent categories rule_based_clean() would otherwise
    fix; a real, documented trade-off (see file_reader.py's own README-
    referenced "Known Limitations"), not something to paper over here.
    """
    if len(datasets) < 2:
        return {"success": False, "error": "Add at least 2 different datasets to ask a question across them."}

    dataframe_tables: dict[str, pd.DataFrame] = {}
    file_tables: dict[str, str] = {}          # alias -> temp file path, large CSV/TXT only
    schema_dfs: dict[str, pd.DataFrame] = {}  # alias -> full df (small) or small SAMPLE df (large)
    large_aliases: set[str] = set()
    contents: dict[str, bytes] = {}           # alias -> the file, large CSV/TXT only
    tmp_paths: list[str] = []
    used_aliases: set[str] = set()

    try:
        for i, ds in enumerate(datasets):
            alias = sanitize_alias(ds["alias"], fallback=f"table_{i+1}")
            # Guard against two datasets sanitizing to the same alias
            # (e.g. "Orders!" and "orders?" both -> "orders") silently
            # overwriting one another.
            original_alias = alias
            suffix = 2
            while alias in used_aliases:
                alias = f"{original_alias}_{suffix}"
                suffix += 1
            used_aliases.add(alias)

            csv_bytes, filename = ds["csv_bytes"], ds["filename"]

            if ds.get("table") is not None:      # a dataset the user cleaned: its saved version, as everywhere else
                dataframe_tables[alias] = schema_dfs[alias] = ds["table"]
            elif should_use_large_csv_path(csv_bytes, filename):
                ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else "csv"
                try:
                    with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
                        tmp.write(csv_bytes)
                        tmp_path = tmp.name
                    tmp_paths.append(tmp_path)

                    # Schema-only sample — same bounded, pandas-based
                    # technique as analysis_service._run_large_csv_analysis;
                    # the real query still runs against the whole file,
                    # via file_tables below, never this sample.
                    try:
                        sample_df = pd.read_csv(io.BytesIO(csv_bytes), nrows=20, sep=_file_reader.detect_delimiter(csv_bytes))
                    except UnicodeDecodeError:
                        sample_df = pd.read_csv(io.BytesIO(csv_bytes), nrows=20, encoding="latin1", sep=_file_reader.detect_delimiter(csv_bytes))
                except Exception as e:
                    return _unreadable(filename, e)

                file_tables[alias] = tmp_path
                contents[alias] = csv_bytes
                schema_dfs[alias] = sample_df
                large_aliases.add(alias)
            else:
                try:
                    df = read_tabular_file(csv_bytes, filename)
                    from storage.cache_layer import cached_rule_clean
                    df, _ = cached_rule_clean(df, csv_bytes, rule_based_clean)
                except Exception as e:
                    return _unreadable(filename, e)
                dataframe_tables[alias] = df
                schema_dfs[alias] = df

        try:
            from analysis.query_engine import llm_with_fallback
            from execution.sandbox_limits import run_multi_table_mixed_sql_sandboxed, SandboxResult, DEFAULT_MEMORY_MB, LARGE_FILE_MEMORY_MB

            all_aliases = list(schema_dfs.keys())  # preserves original dataset order across both branches
            info["relationships"] = describe_relationships(schema_dfs, frozenset(large_aliases))
            schema_text = _build_schema_text(schema_dfs, large_aliases=frozenset(large_aliases))
            # The model gets names for the personal values in the question; they are put back here (security/question_mask.py).
            from analysis.masked_question import large_file_values
            from security.question_mask import QuestionMask
            mask = QuestionMask(query, {**dataframe_tables, **{
                alias: large_file_values(contents[alias], schema_dfs[alias], query) for alias in file_tables}})
            prompt = build_multi_table_prompt(schema_text, mask.question)
            raw = llm_with_fallback(gate.says(prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.1, session_id=session_id)
            reasoning, written = _parse_sql_response(raw)          # `written`: as the model wrote it, with the names
            reasoning, code = mask.restore_text(reasoning), mask.restore_code(written, sql=True)

            if not code:
                print(f"[multi-table] no code block parsed. Raw response:\n{raw}", flush=True)
                return {
                    "success": False,
                    "error": "This question could not be turned into a query. Try rephrasing it.",
                    "tables": all_aliases,
                }

            # run_multi_table_mixed_sql_sandboxed's own default memory_mb
            # is LARGE_FILE_MEMORY_MB — right when file_tables is
            # non-empty, but a join with no large files at all is
            # ordinary, small-file work that deserves the SAME tight
            # DEFAULT_MEMORY_MB safety net run_sql_sandboxed always used
            # for it — passed explicitly here rather than silently
            # widening the ceiling for every join just because this
            # function is also able to handle large ones.
            memory_mb = LARGE_FILE_MEMORY_MB if file_tables else DEFAULT_MEMORY_MB
            problem = mask.unusable(written)
            sbr = SandboxResult(False, error=problem) if problem else run_multi_table_mixed_sql_sandboxed(
                code, dataframe_tables, file_tables, memory_mb=memory_mb)

            # One repair attempt, like single-table questions get: show the
            # model its SQL and the exact DuckDB error (e.g. "Binder Error:
            # Referenced table "o" not found" when an alias is used outside
            # the subquery that defines it — the one failure in the join
            # eval). Timeouts aren't retried: a rewrite rarely fixes those.
            retried = False
            if not sbr.success and "exceeded" not in (sbr.error or "").lower():
                repair_prompt = (
                    prompt
                    + "\n\nYOUR PREVIOUS QUERY FAILED.\nPrevious code:\n```python\n" + written + "\n```\n"
                    + "Error: " + for_the_ai(mask.hide(sbr.error), written, schema_dfs.values()) + "\n\n"
                    + "Rewrite it so it answers the same question and runs. Common causes: a table "
                    + "alias used outside the subquery that defines it, a column that doesn't exist, "
                    + "or a type mismatch in a join (CAST both sides to VARCHAR). Keep the same "
                    + "REASONING + ```python``` format."
                )
                repair_raw = llm_with_fallback(gate.says(repair_prompt, gate.QUESTION, *sending.table_kinds()), temperature=0.0, session_id=session_id)
                repair_reasoning, rewritten = _parse_sql_response(repair_raw)
                repair_reasoning, repair_code = mask.restore_text(repair_reasoning), mask.restore_code(rewritten, sql=True)
                if repair_code and not mask.unusable(rewritten) and repair_code.strip() != code.strip():
                    first_error = sbr.error
                    retried = True
                    reasoning, code = repair_reasoning or reasoning, repair_code
                    sbr = run_multi_table_mixed_sql_sandboxed(code, dataframe_tables, file_tables, memory_mb=memory_mb)
                    if not sbr.success:
                        sbr.error = f"{sbr.error} (first attempt: {first_error})"

            if not sbr.success:
                print(f"[multi-table] query failed: {sbr.error}", flush=True)
                return {
                    "success": False,
                    "error": plain_run_error(sbr.error),
                    "errorDetail": sbr.error,      # shown only next to the query, in the panel the user opens
                    "reasoning": reasoning,
                    "code": code,
                    "tables": all_aliases,
                }

            if not sbr.produced or not isinstance(sbr.value, pd.DataFrame):
                return {
                    "success": False,
                    "error": "The query did not return a table — try rephrasing the question.",
                    "reasoning": reasoning,
                    "code": code,
                    "tables": all_aliases,
                }

            records, total_rows, truncated = _records(sbr.value)
            return {
                "success": True,
                "reasoning": reasoning,
                "code": code,
                "tables": all_aliases,
                "resultType": "table",
                "resultData": records,
                # rowCount stays "rows actually in resultData" (matches what
                # MultiTableTab.tsx already renders as "{rowCount} ROW(S)" —
                # no frontend change needed for this to stay accurate even
                # once a join fans out past MAX_RESULT_ROWS). totalRowCount/
                # truncated are new, additive fields for a frontend that
                # wants to show "X of Y" later.
                "rowCount": len(records),
                "totalRowCount": total_rows,
                "truncated": truncated,
                "columns": list(sbr.value.columns),
                **_examine_result(code, schema_dfs, dataframe_tables, file_tables, sbr.value, len(records), session_id),
            }
        except UserFacingError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            print(f"[multi-table] failed: {type(e).__name__}: {e}", flush=True)
            return {"success": False, "error": "This question could not be answered because of a problem on our side. "
                                               "Please try again."}
    finally:
        # Large-file datasets each got their own temp file above (mirrors
        # analysis_service._run_large_csv_analysis's own cleanup) — clean
        # up regardless of which return path was taken, success or error.
        for tmp_path in tmp_paths:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
