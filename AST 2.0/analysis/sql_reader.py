"""
sql_reader.py - reads the SQL a join was answered with, without running it and without a model.

DuckDB's own parser turns the query into a tree (json_serialize_sql), so nothing here guesses at SQL text. Whatever is
not recognised for certain comes back as None, and the callers then say nothing or say it was not checked.

    sql_of(code)        the one con.sql("...") query inside the generated snippet, or None
    read_query(code)    Query(sql, node), or None
    Select(node, cols)  one SELECT: its tables, how they are joined, and which table a column belongs to
"""
from __future__ import annotations

import ast
import copy
import datetime as dt
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterator, Optional

AGGREGATES = frozenset({
    "sum", "count", "count_star", "avg", "mean", "min", "max", "median", "mode", "stddev", "stddev_samp", "stddev_pop",
    "variance", "var_samp", "var_pop", "first", "last", "any_value", "arg_min", "arg_max", "min_by", "max_by", "list",
    "array_agg", "string_agg", "group_concat", "product", "quantile", "quantile_cont", "quantile_disc", "bool_and",
    "bool_or", "approx_count_distinct", "corr", "histogram", "count_if", "sum_no_overflow", "fsum"})


def _connect():
    import duckdb
    return duckdb.connect(":memory:", config={"enable_external_access": False, "threads": 1})


def sql_of(code: str) -> Optional[str]:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return None
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "sql" and isinstance(n.func.value, ast.Name) and n.func.value.id == "con"]
    if len(calls) != 1 or len(calls[0].args) != 1:
        return None
    arg = calls[0].args[0]
    # The result must be that query's table as it is: `con.sql(...).df()` and nothing done to it afterwards.
    body = [s for s in tree.body if not isinstance(s, ast.Pass)]
    plain = (len(body) == 1 and isinstance(body[0], ast.Assign) and isinstance(body[0].value, ast.Call)
             and isinstance(body[0].value.func, ast.Attribute) and body[0].value.func.attr in ("df", "fetchdf", "to_df")
             and body[0].value.func.value is calls[0])
    if not plain or not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        return None
    return arg.value.strip().rstrip(";").strip()


@dataclass
class Query:
    sql: str
    node: dict

    @property
    def modifiers(self) -> dict:
        return {m["type"]: m for m in self.node.get("modifiers") or []}

    def without_limit(self) -> Optional[str]:
        """The same query with its LIMIT removed, as SQL text."""
        node = copy.deepcopy(self.node)
        node["modifiers"] = [m for m in node.get("modifiers") or [] if m["type"] != "LIMIT_MODIFIER"]
        con = _connect()
        try:
            doc = json.dumps({"error": False, "statements": [{"node": node, "named_param_map": []}]})
            return con.execute("SELECT json_deserialize_sql(?)", [doc]).fetchone()[0]
        except Exception as e:
            print(f"[join] could not rewrite the query: {type(e).__name__}", flush=True)
            return None
        finally:
            con.close()


def read_query(code: str) -> Optional[Query]:
    sql = sql_of(code or "")
    if not sql:
        return None
    con = _connect()
    try:
        doc = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    except Exception as e:
        print(f"[join] could not read the query: {type(e).__name__}", flush=True)
        return None
    finally:
        con.close()
    statements = doc.get("statements") or []
    if doc.get("error") or len(statements) != 1 or not isinstance(statements[0].get("node"), dict):
        return None
    return Query(sql, statements[0]["node"])


# ── expressions ───────────────────────────────────────────────────────────
def walk(node) -> Iterator[dict]:
    """Every dict in a tree, nested queries included."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def children(expr) -> Iterator[dict]:
    """Every expression in one expression, without going into a nested query."""
    if isinstance(expr, dict):
        if "class" in expr:
            yield expr
        if expr.get("class") == "SUBQUERY":
            return
        for v in expr.values():
            yield from children(v)
    elif isinstance(expr, list):
        for v in expr:
            yield from children(v)


def is_aggregate(expr: dict) -> bool:
    return expr.get("class") == "FUNCTION" and expr.get("function_name") in AGGREGATES


NOT_CONSTANT = object()


def constant(expr: dict):
    """The value of a literal, or NOT_CONSTANT. A decimal is stored as an integer and a scale: 1.5 is 15 with scale 1."""
    if expr.get("class") == "CAST" and (expr.get("cast_type") or {}).get("id") in ("DATE", "TIMESTAMP"):
        inner = constant(expr.get("child") or {})
        try:
            return dt.datetime.fromisoformat(inner).strftime("%Y-%m-%d") if isinstance(inner, str) else NOT_CONSTANT
        except ValueError:
            return NOT_CONSTANT
    if expr.get("class") != "CONSTANT":
        return NOT_CONSTANT
    v = expr.get("value") or {}
    if v.get("is_null"):
        return None
    kind, value = (v.get("type") or {}).get("id"), v.get("value")
    if kind == "DECIMAL":
        info = v["type"].get("type_info") or {}
        return Decimal(value).scaleb(-int(info["scale"])) if isinstance(value, int) and "scale" in info else NOT_CONSTANT
    if kind in ("INTEGER", "BIGINT", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "VARCHAR", "BOOLEAN"):
        return value if isinstance(value, (int, float, str, bool)) else NOT_CONSTANT
    return NOT_CONSTANT


# ── one SELECT ────────────────────────────────────────────────────────────
@dataclass
class Relation:
    table: Optional[str]          # the dataset's name, or None for a nested query
    alias: str


@dataclass
class Join:
    right: int                    # position of the table being joined on
    kind: str                     # INNER, LEFT, RIGHT, FULL
    on: Optional[list]            # [((left table, column), (right table, column)), ...]; None = not plain equal columns
    using: bool = False


@dataclass
class Select:
    """`columns`: dataset name -> its column names. `hidden`: names defined by WITH, which are not datasets."""
    node: dict
    columns: dict
    hidden: frozenset = frozenset()
    relations: list = field(default_factory=list)
    joins: list = field(default_factory=list)
    readable: bool = True         # False when FROM holds something this reader does not know

    def __post_init__(self):
        self._names = {t.lower(): t for t in self.columns}
        self._flatten(self.node.get("from_table") or {})

    def _flatten(self, ref: dict) -> None:
        kind = ref.get("type")
        if kind == "BASE_TABLE":
            name = str(ref.get("table_name", ""))
            table = None if name.lower() in self.hidden or ref.get("column_name_alias") else self._names.get(name.lower())
            self.relations.append(Relation(table, ref.get("alias") or name))
            self.readable = self.readable and not ref.get("sample")
        elif kind == "SUBQUERY":
            self.relations.append(Relation(None, ref.get("alias") or ""))
        elif kind == "JOIN" and (ref.get("right") or {}).get("type") in ("BASE_TABLE", "SUBQUERY"):
            self._flatten(ref.get("left") or {})
            self._flatten(ref["right"])
            plain = ref.get("ref_type") == "REGULAR" and ref.get("join_type") in ("INNER", "LEFT", "RIGHT", "FULL")
            using = ref.get("using_columns") or []
            on = (self._using(using) if using else self._pairs(ref.get("condition"))) if plain else None
            self.joins.append(Join(len(self.relations) - 1, str(ref.get("join_type")), on, bool(using)))
        else:
            self.readable = False

    def resolve(self, ref: dict) -> Optional[tuple]:
        """(table position, the column's real name) for a column reference, or None when it is not certain."""
        if ref.get("class") != "COLUMN_REF":
            return None
        names = ref.get("column_names") or []
        if len(names) == 2:
            at = [i for i, r in enumerate(self.relations) if r.alias.lower() == names[0].lower()]
        elif len(names) == 1 and all(r.table for r in self.relations):
            at = range(len(self.relations))
        else:
            return None
        hits = [(i, c) for i in at if self.relations[i].table
                for c in self.columns[self.relations[i].table] if str(c).lower() == names[-1].lower()]
        return hits[0] if len(hits) == 1 else None

    def _pairs(self, cond) -> Optional[list]:
        if not isinstance(cond, dict):
            return None
        if cond.get("type") == "CONJUNCTION_AND":
            parts = [self._pairs(c) for c in cond.get("children") or []]
            return [p for part in parts for p in part] if parts and all(parts) else None
        if cond.get("type") != "COMPARE_EQUAL":
            return None
        a, b = self.resolve(cond["left"]), self.resolve(cond["right"])
        last = len(self.relations) - 1
        if a and b and a[0] == last and b[0] != last:
            a, b = b, a
        return [(a, b)] if a and b and b[0] == last and a[0] != last else None

    def _using(self, names) -> Optional[list]:
        last, out = len(self.relations) - 1, []
        for name in names:
            def find(i):
                table = self.relations[i].table
                return [(i, c) for c in (self.columns[table] if table else ()) if str(c).lower() == str(name).lower()]
            left = [h for i in range(last) for h in find(i)]
            right = find(last)
            if len(left) != 1 or len(right) != 1 or not all(r.table for r in self.relations):
                return None
            out.append((left[0], right[0]))
        return out or None

    def items(self) -> list:
        return self.node.get("select_list") or []


def selects(query: Query, columns: dict) -> list:
    """Every SELECT in the query, the outermost first. Names defined by WITH are never mistaken for datasets."""
    hidden = frozenset(str(e.get("key", "")).lower() for n in walk(query.node) if isinstance(n.get("cte_map"), dict)
                       for e in n["cte_map"].get("map") or [])
    return [Select(n, columns, hidden) for n in walk(query.node) if n.get("type") == "SELECT_NODE"]
