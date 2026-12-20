"""
test_postgres_connector.py - PostgreSQL import (Spreadsheet Analysis + Join tabs).

No Postgres server needed: the connection is a fake that records every statement.
Run: python -m tests.ingestion.test_postgres_connector
"""
import os, sys, tempfile

os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="pg_audit_"), "audit.jsonl")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
for k in ("RENDER", "APP_ENV", "ALLOW_PRIVATE_DB_HOSTS", "PG_IMPORT_MAX_ROWS"):
    os.environ.pop(k, None)

import decimal, uuid
from ingestion import data_connectors as dc
from storage import local_store
from tests.support import signed
ME = signed.user_id()

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

def raises(fn, *a, **k):
    try: fn(*a, **k)
    except dc.ConnectorError as e: return str(e)
    return None


# ---- fake psycopg connection --------------------------------------------------
class Col:
    def __init__(self, name): self.name = name

class Cur:
    def __init__(self, conn): self.c = conn; self.description = None; self._rows = []
    def execute(self, sql, params=None):
        self.c.sql.append((sql, params))
        if sql.startswith("SELECT table_schema"):
            self._rows = self.c.catalog
        elif sql.startswith("SELECT *"):
            self.description = [Col(n) for n in self.c.cols]; self._rows = self.c.rows
        else:
            self._rows = []
    def fetchall(self): return self._rows

class Conn:
    def __init__(self, cols, rows, catalog, **kw):
        self.cols, self.rows, self.catalog, self.kw = cols, rows, catalog, kw
        self.sql, self.closed, self.rolled_back = [], False, False
    def cursor(self): return Cur(self)
    def rollback(self): self.rolled_back = True
    def close(self): self.closed = True

def connector(cols, rows, holder, catalog=(("public", "orders"),)):
    def connect(**kw):
        holder.append(Conn(cols, rows, list(catalog), **kw)); return holder[-1]
    return connect

def sqls(conn): return [s for s, _ in conn.sql]

P = dict(host="localhost", port=5432, user="reader", password="hunter2", database="shop", table="orders")


# ---- happy path ----------------------------------------------------------------
h = []
U = uuid.UUID("12345678-1234-5678-1234-567812345678")
rows = [(1, decimal.Decimal("9.50"), memoryview(b"x"), U, {"k": 1}), (2, None, None, None, None)]
out = dc.import_postgres(P, owner=ME, connect=connector(["id", "total", "blob", "uid", "meta"], rows, h))
csv = local_store.load(out["url"], ME).decode()
check("postgres import -> csv in local store",
      csv.splitlines()[0] == "id,total,blob,uid,meta" and out["rows"] == 2 and out["filename"] == "orders.csv", out)
check("decimal/memoryview/uuid/json converted", "9.5" in csv and ",x," in csv and str(U) in csv and '""k"": 1' in csv, csv)
s = sqls(h[0])
check("read-only transaction is the first statement", s[0] == "SET TRANSACTION READ ONLY", s)
check("statement_timeout set for the transaction", s[1].startswith("SET LOCAL statement_timeout = "), s)
check("table name resolved with bound parameters", h[0].sql[2][1] == ("public", "orders") and "%s" in s[2], h[0].sql[2])
check("fixed double-quoted select", s[3].startswith('SELECT * FROM "public"."orders" LIMIT'), s)
check("connect kwargs: dbname, timeout, sslmode prefer",
      h[0].kw["dbname"] == "shop" and h[0].kw["connect_timeout"] <= 15 and h[0].kw["sslmode"] == "prefer", h[0].kw)
check("rolled back and closed", h[0].rolled_back and h[0].closed)
check("password never in the result", "hunter2" not in repr(out))

h = []
dc.import_postgres({**P, "ssl": True}, owner=ME, connect=connector(["a"], [(1,)], h))
check("ssl -> sslmode require", h[0].kw["sslmode"] == "require")

# schema handling + exact catalogue name used
h = []
out = dc.import_postgres({**P, "table": "sales.Orders"}, owner=ME, connect=connector(["a"], [(1,)], h, catalog=[("sales", "orders")]))
check("schema.table typed in the table box", h[0].sql[2][1] == ("sales", "Orders"), h[0].sql[2])
check("case-insensitive match uses the real catalogue name", sqls(h[0])[3].startswith('SELECT * FROM "sales"."orders"'), sqls(h[0]))
check("non-public schema in the file name", out["filename"] == "sales_orders.csv", out)
h = []
dc.import_postgres({**P, "schema": "Sales", "table": "orders"}, owner=ME, connect=connector(["a"], [(1,)], h, catalog=[("Sales", "orders")]))
check("separate schema field", h[0].sql[2][1] == ("Sales", "orders"))

check("table not visible -> clear message",
      "No table or view" in (raises(dc.import_postgres, P, owner=ME, connect=connector(["a"], [(1,)], [], catalog=[])) or ""))
check("ambiguous capitalisation refused",
      "capitalisation" in (raises(dc.import_postgres, {**P, "table": "ORDERS"}, owner=ME,
                                  connect=connector(["a"], [(1,)], [], catalog=[("public", "Orders"), ("public", "orders")])) or ""))
h = []
dc.import_postgres(P, owner=ME, connect=connector(["a"], [(1,)], h, catalog=[("public", "Orders"), ("public", "orders")]))
check("exact match wins over case variants", sqls(h[0])[3].startswith('SELECT * FROM "public"."orders"'))

check("identifier quoting doubles quotes", dc._pg_ident('a"b') == '"a""b"')


# ---- validation ------------------------------------------------------------------
for field, val, why in [("table", "orders; DROP TABLE x", "sql in table"), ("table", 'a"b', "double quote"),
                        ("table", "", "empty table"), ("table", "a.b.c", "two dots"), ("table", "or ders", "space"),
                        ("schema", "x;y", "bad schema"), ("database", "x y", "space in db"), ("database", "", "empty db"),
                        ("host", "", "empty host"), ("host", "postgres://h", "url as host"), ("host", "a b", "space in host"),
                        ("port", "abc", "port text"), ("port", 70000, "port range"), ("user", "", "empty user"),
                        ("limit", "lots", "limit text")]:
    check(f"rejected: {why}", raises(dc.validate_postgres_params, {**P, field: val}) is not None)
check("default port 5432 and schema public",
      (lambda c: c["port"] == 5432 and c["schema"] == "public")(dc.validate_postgres_params({**P, "port": None})))


# ---- row cap -------------------------------------------------------------------------
h = []
out = dc.import_postgres({**P, "limit": 2}, owner=ME, connect=connector(["id"], [(1,), (2,), (3,)], h))
check("row cap -> truncated flag + note", out["rows"] == 2 and out["truncated"] and "first 2" in out["note"], out)
check("cap asks the server for limit+1 only", sqls(h[0])[3].endswith("LIMIT 3"), sqls(h[0]))
os.environ["PG_IMPORT_MAX_ROWS"] = "5"
check("PG_IMPORT_MAX_ROWS caps a bigger request", dc.validate_postgres_params({**P, "limit": 999})["limit"] == 5)
os.environ.pop("PG_IMPORT_MAX_ROWS")
check("empty table refused", "no rows" in (raises(dc.import_postgres, P, owner=ME, connect=connector(["id"], [], [])) or ""))


# ---- errors never echo the server text ------------------------------------------------
class PgError(Exception):
    def __init__(self, msg, sqlstate=None): super().__init__(msg); self.sqlstate = sqlstate
def failing(exc):
    def connect(**kw): raise exc
    return connect
cases = [
    (PgError('FATAL: password authentication failed for user "reader" hunter2'), "refused the username or password"),
    (PgError("boom hunter2", "28P01"), "refused the username or password"),
    (PgError('FATAL: database "shop" does not exist'), "database does not exist"),
    (PgError("permission denied for table orders hunter2", "42501"), "not allowed to read"),
    (PgError("canceling statement due to statement timeout", "57014"), "took too long"),
    (PgError('could not translate host name "nope" to address'), "host name"),
    (PgError("connection refused hunter2"), "Could not connect to localhost"),
    (PgError("secret hunter2 detail"), "Could not read from PostgreSQL"),
]
for exc, want in cases:
    msg = raises(dc.import_postgres, P, owner=ME, connect=failing(exc)) or ""
    check(f"error -> '{want}'", want in msg and "hunter2" not in msg, msg)

class FailingCur(Cur):
    def execute(self, sql, params=None):
        if sql.startswith("SELECT *"): raise PgError("relation does not exist hunter2", "42P01")
        super().execute(sql, params)
h = []
def connect_fail_mid(**kw):
    c = Conn(["a"], [], [("public", "orders")], **kw); c.cursor = lambda: FailingCur(c); h.append(c); return c
msg = raises(dc.import_postgres, P, owner=ME, connect=connect_fail_mid) or ""
check("error mid-read -> friendly + connection still closed", "does not exist" in msg and h[0].closed and h[0].rolled_back, msg)


# ---- hosted: private/loopback targets refused -------------------------------------------
os.environ["APP_ENV"] = "production"
for host in ("127.0.0.1", "10.0.0.5", "192.168.1.9", "169.254.169.254", "::1"):
    check(f"hosted refuses {host}", raises(dc.fetch_postgres, {**P, "host": host}, connect=connector(["a"], [(1,)], [])) is not None)
os.environ["ALLOW_PRIVATE_DB_HOSTS"] = "1"
check("hosted + ALLOW_PRIVATE_DB_HOSTS=1 allows",
      raises(dc.fetch_postgres, {**P, "host": "10.0.0.5"}, connect=connector(["a"], [(1,)], [])) is None)
os.environ.pop("APP_ENV"); os.environ.pop("ALLOW_PRIVATE_DB_HOSTS")
check("local run allows localhost", raises(dc.fetch_postgres, P, connect=connector(["a"], [(1,)], [])) is None)


# ---- API endpoint -------------------------------------------------------------------------
import api
api.SERVICE_SECRET = "s3cret-for-tests"
c = signed.client(api)
H = {"X-Service-Secret": "s3cret-for-tests"}
r = c.post("/connect/postgres", json={**P, "table": "bad;name"}, headers=H).json()
check("endpoint: bad input -> success false + message", r["success"] is False and "table name" in r["error"], r)
r = c.post("/connect/postgres", json={**P, "schema": "x;y"}, headers=H).json()
check("endpoint: 'schema' field reaches the validator", r["success"] is False and "schema" in r["error"], r)
check("endpoint: needs the service secret", c.post("/connect/postgres", json=P).status_code in (401, 403))
r = c.post("/connect/postgres", json={**P, "port": {"x": 1}}, headers=H)
check("endpoint: malformed body does not echo the password", "hunter2" not in r.text, r.text[:200])
orig = dc.import_postgres
dc.import_postgres = lambda params, owner: orig(params, owner=owner, connect=connector(["id"], [(1,), (2,)], []))
r = c.post("/connect/postgres", json={**P}, headers=H).json()
dc.import_postgres = orig
check("endpoint: success returns a local:// dataset", r.get("success") and r["url"].startswith("local://") and r["rows"] == 2, r)
log = open(os.environ["AUDIT_LOG_PATH"], encoding="utf-8").read() if os.path.exists(os.environ["AUDIT_LOG_PATH"]) else ""
check("audit log has postgres events but no password/host",
      '"postgres"' in log and "connect_import" in log and "hunter2" not in log and "localhost" not in log)

print("\n" + ("ALL CHECKS PASSED" if not FAIL else f"{len(FAIL)} FAILED: {FAIL}"))
sys.exit(1 if FAIL else 0)
