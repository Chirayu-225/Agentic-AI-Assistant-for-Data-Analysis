"""
api.py — FastAPI service exposing /analyze to the Next.js frontend.

Run locally:
    uvicorn api:app --reload --port 8000

Run in production (e.g. Render):
    uvicorn api:app --host 0.0.0.0 --port $PORT

Required environment variables:
    PYTHON_SERVICE_SECRET — must match the Next.js app's PYTHON_SERVICE_SECRET.
                             Every request without a matching
                             X-Service-Secret header is rejected with 401.
                             This is the ONLY thing standing between this
                             sandboxed-exec endpoint and the open internet
                             on a free tier with no private networking
                             between services — see the Next.js repo's
                             lib/pythonClient.ts for the other side of this.
    GROQ_API_KEY           — required by llm_provider.py, unchanged from
                             the Streamlit app.

All the actual analysis logic lives in analysis_service.py, which has no
FastAPI dependency and can be unit tested directly — this file is
intentionally thin.
"""

from __future__ import annotations

import contextlib
import hmac
import math
import os
import re
import sys
import threading
import time
import traceback
import uuid
from typing import Annotated
from urllib.parse import unquote

from dotenv import load_dotenv
# Local dev: .env wins over a stale shell variable (e.g. an old `set PYTHON_SERVICE_SECRET=...`).
# Hosted (Render sets RENDER, or set APP_ENV=production): the platform's real environment variables
# win, so a stray .env file can never silently override production secrets. See .env.example.
_HOSTED = bool(os.environ.get("RENDER")) or os.environ.get("APP_ENV", "").lower() == "production"
load_dotenv(override=not _HOSTED)

import requests
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from analysis.analysis_service import run_analysis, run_analysis_from_cleaned_df
from rag.rag_service import index_document, answer_question, get_insights
from rag import index_jobs
from rag.index_deadline import run_with_index_deadline
from rag.warmup import start_warmup
from analysis.profile_service import get_profile, get_cleaning_report, get_pii_scan
from data_cleaning.cleaning_agent import run_cleaning_agent
from data_cleaning.fill_service import run_fill
from data_cleaning import audit_service
from data_cleaning import scale_service
from analysis.auto_analyze_service import run_auto_analyze, answer_followup, redo_chart
from analysis.multi_table_service import run_multi_table_query
from analysis.join_export import export_result
from storage import versions
from storage import working_table
from security.error_scrub import scrub_result
from audit import audit_ledger, audit_log
from storage import cache_layer
from security import rate_limiter
from storage import local_store
from storage import database
from storage import datasets
from storage import owner
from auth import assertion as auth_assertion
from auth import service as auth_service
from ingestion import data_connectors
from llm.llm_provider import usage_stats as llm_usage_stats
from llm import llm_provider, resilience

SERVICE_SECRET = os.environ.get("PYTHON_SERVICE_SECRET", "")


# Say only whether it is set: no part of the secret, hashed or not, goes to the log.
print(f"[api] PYTHON_SERVICE_SECRET: {'set' if SERVICE_SECRET else 'NOT SET'}", flush=True)
# Was 15s — sized for small test CSVs, not for the 200MB nominal upload
# ceiling this app actually advertises. On a realistic connection, a
# large CSV or a multi-hundred-page PDF can legitimately take longer
# than 15s just to *download* from Blob storage, well before parsing
# ever starts — that made this a silent, much-lower-than-advertised
# intake ceiling. 120s gives real headroom for large files without
# hanging forever on a genuinely dead/unreachable blob URL.
FETCH_TIMEOUT_SECONDS = 120

def _sweep_files() -> None:
    """Files that were stored but never recorded, because the app stopped in between. Without the database nothing is
    removed: then nobody can say which files are recorded."""
    try:
        removed = datasets.sweep(auth_service.is_user)
    except (database.DatabaseUnavailable, database.UnsafeRole) as e:
        print(f"[api] the check for unrecorded files was skipped ({type(e).__name__})", flush=True)
        return
    if removed:
        print(f"[api] removed {removed} unfinished or unrecorded file(s)", flush=True)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    database.open_at_startup()      # stops here when the role would ignore the row rules
    if database.configured():
        threading.Thread(target=_sweep_files, name="file-sweep", daemon=True).start()
    start_warmup()      # in the background: startup does not wait for it
    yield
    close_indexes()
    database.close()


def close_indexes() -> None:
    engine = sys.modules.get("rag.rag_engine")      # not loaded: nothing is open
    if engine is not None:
        engine.close_indexes()


# No /docs, /redoc or /openapi.json: they would describe every route to anyone who can reach the port.
app = FastAPI(title="Analyst Assistant API", lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)

# Say loudly, once, when generated code will run WITHOUT a memory cap.
# The cap is Unix resource.setrlimit, or a Job Object on Windows (see
# sandbox_limits._apply_windows_job_limits); the OS enforces both.
try:
    from execution.sandbox_limits import HAS_MEMORY_CAP as _SANDBOX_HAS_MEMORY_CAP
except Exception:
    _SANDBOX_HAS_MEMORY_CAP = False
if not _SANDBOX_HAS_MEMORY_CAP:
    print(
        "[api] WARNING: sandbox memory limit is NOT enforced on this platform "
        "(neither Unix 'resource' nor a Windows Job Object is available). Generated "
        "code can use unlimited memory.",
        flush=True,
    )


# How many reverse proxies of OURS sit in front of this service. Defaults to 1 when hosted
# (Render) and 0 locally, where nothing in front of us can be trusted and a client-sent
# X-Forwarded-For must be ignored. Override with TRUSTED_PROXY_HOPS.
# Each trusted proxy APPENDS the address it saw to X-Forwarded-For, so only the right-most
# entries are trustworthy. The first entry is whatever the caller chose to send.
TRUSTED_PROXY_HOPS = max(int(os.environ.get("TRUSTED_PROXY_HOPS") or (1 if _HOSTED else 0)), 0)


def _client_ip(request: Request) -> str:
    parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if parts and TRUSTED_PROXY_HOPS:
        return parts[max(len(parts) - TRUSTED_PROXY_HOPS, 0)]  # count from the right, never the left
    return request.client.host if request.client else "unknown"


SAFE_ERROR_MESSAGE = "Something went wrong."


def _safe_error_text(exc: BaseException) -> str:
    """Log the full trace server-side under a short reference id and return the only text a user may see.
    The id lets us find the trace; nothing from the exception (message, path, file name) reaches the response."""
    ref = uuid.uuid4().hex[:8]
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    print(f"[api] unexpected error ref={ref}\n{trace}", flush=True)
    return f"{SAFE_ERROR_MESSAGE} Reference: {ref}"


def _model_request(fn, kind: str = "default"):
    """Runs one model-backed request inside its time budget (llm/resilience.py), marks the result with
    llmFallbackUsed when the backup model answered, and turns a spent budget or a spent daily cap into its own
    clear message instead of the generic "Something went wrong"."""
    try:
        return resilience.run_with_deadline(fn, kind)
    except resilience.UserFacingError as e:
        return {"success": False, "error": str(e)}


def _server_error(exc: BaseException, **shape) -> dict:
    """The catch-all response for a route: the usual {success, ..., error} dict with the safe text. Extra keys
    (resultType / resultData for /analyze) keep the shape the frontend already expects. A saved version that was altered and
    a database that is down have a sentence of their own."""
    if isinstance(exc, (versions.Damaged, database.DatabaseUnavailable)):
        return {"success": False, **shape, "error": str(exc)}
    return {"success": False, **shape, "error": _safe_error_text(exc)}


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Anything a route did not catch itself. Returns HTTP 200, NOT 500, on purpose: lib/pythonClient.ts throws
    "Python service error (500): <raw body>" for every non-OK response, which would show the raw body to the user and
    skip the normal error display, while our other catch-all returns are 200 plus the standard {success: false, error}
    dict. HTTPException (401 bad secret, 429 rate limit, ...) has its own handler and is not affected."""
    return JSONResponse({"success": False, "error": _safe_error_text(exc)}, status_code=200)


# Asked over and over, and say nothing worth a record. The status route has its own limit per user.
_QUIET_PATHS = frozenset({"/health", "/rag/index/status"})
_NOT_COUNTED = _QUIET_PATHS | {"/auth/sign-out"}        # signing out must always work


_IN_PATH = re.compile(r"^/datasets/[^/]+")      # the log says what was asked for, not for which dataset


@app.middleware("http")
async def audit_requests(request: Request, call_next):
    """Every request gets an id (returned as X-Request-ID and stamped on
    every audit record written while handling it) and one `request` audit
    record on completion. _QUIET_PATHS are not recorded: they are polled
    constantly and reveal nothing. Limits are counted in current_user()."""
    path = request.url.path
    ip = _client_ip(request)
    ctx, token = audit_log.begin_request(method=request.method, path=_IN_PATH.sub("/datasets/{id}", path), ip=audit_log.sha_short(ip, 10))
    t0 = time.time()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = ctx["request_id"]
        return response
    finally:
        if path not in _QUIET_PATHS:
            audit_log.record("request", status=status, duration_ms=round((time.time() - t0) * 1000, 1))
        audit_log.end_request(token)


class AnalyzeRequest(BaseModel):
    fileUrl: str
    filename: str
    query: str


class RagIndexRequest(BaseModel):
    fileUrl: str
    filename: str


class RagIndexStatusRequest(BaseModel):
    jobId: str = Field(max_length=64)


class RagQueryRequest(BaseModel):
    docId: str
    filename: str
    query: str


class RagInsightsRequest(BaseModel):
    docId: str
    filename: str


class ProfileRequest(BaseModel):
    fileUrl: str
    filename: str


class PiiScanRequest(BaseModel):
    fileUrl: str
    filename: str


class CleanRequest(BaseModel):
    fileUrl: str
    filename: str


class CleanAgentRequest(BaseModel):
    fileUrl: str
    filename: str


class FillRequest(CleanAgentRequest):
    # also label the text blanks nothing in the file can fill with "Unknown" (a separate, explicit click)
    unknown: bool = False
    unknownColumns: list[str] = []      # label just these columns' text blanks "Unknown" (the user's per-column answer)


class ScaleRequest(CleanAgentRequest):
    columns: list[str] = []             # the columns the user said to divide by 1000 (the values are re-found server side)


class AuditRequest(CleanAgentRequest):
    scope: str = "clean"                # "agent" once the agent has run: the audit then covers its steps too
    offset: int = 0
    limit: int = 100
    rule: str | None = None
    column: str | None = None
    action: str | None = None
    q: str | None = None
    refresh: bool = False


class AutoAnalyzeRequest(BaseModel):
    fileUrl: str
    filename: str


class ChartRedoRequest(BaseModel):
    fileUrl: str
    filename: str
    title: str = Field(max_length=300)
    spec: str = Field(max_length=2000)
    why: str = Field(default="", max_length=300)


class InsightItem(BaseModel):
    finding: str
    action: str


class QaPair(BaseModel):
    question: str
    answer: str


class FollowUpRequest(BaseModel):
    fileUrl: str
    filename: str
    insights: list[InsightItem]
    question: str
    priorQa: list[QaPair] = []


class DatasetRef(BaseModel):
    alias: str
    fileUrl: str
    filename: str


class MultiTableQueryRequest(BaseModel):
    datasets: list[DatasetRef]
    query: str


class JoinResultRequest(BaseModel):
    resultId: str = Field(max_length=64)
    kind: str = Field(max_length=10)      # csv, xlsx or dataset


class DriveImportRequest(BaseModel):
    link: str = ""


class MySqlImportRequest(BaseModel):
    # Everything is optional/loose on purpose: a validation failure must never echo the password
    # back in an error body. data_connectors.validate_mysql_params() does the real checking.
    host: str = ""
    port: int | str | None = None
    user: str = ""
    password: str = ""
    database: str = ""
    table: str = ""
    limit: int | str | None = None
    ssl: bool = False


class PostgresImportRequest(BaseModel):
    # Loose on purpose, like MySqlImportRequest: validation must never echo the password back.
    host: str = ""
    port: int | str | None = None
    user: str = ""
    password: str = ""
    database: str = ""
    schema_name: str = Field(default="", alias="schema")   # "schema" shadows a BaseModel attribute
    table: str = ""
    limit: int | str | None = None
    ssl: bool = False

    model_config = {"populate_by_name": True}


def _audit_pii_scan(source: str, out) -> None:
    """One `pii_scan` audit event for every personal-data report shown to a user, whichever tab it
    came from. Only the risk level and how many columns / values were flagged: never a value."""
    try:
        rep_ = out.get("piiReport") if isinstance(out, dict) and out.get("success") else None
        if not rep_:
            return
        extra = ({"found": int(rep_.get("totalFound") or 0)} if rep_.get("kind") == "document"
                 else {"flagged": len(rep_.get("flaggedColumns") or [])})
        audit_log.record("pii_scan", source=source, risk=rep_.get("risk"), **extra)  # filename comes from bind()
    except Exception:
        pass  # auditing must never break the request


def _check_secret(request: Request, x_service_secret: str) -> None:
    if not SERVICE_SECRET:
        # Fail loudly rather than silently accepting every request —
        # a missing secret on THIS side is a misconfiguration, not "open by
        # default".
        print("[api] refused: PYTHON_SERVICE_SECRET is not configured", flush=True)
        raise HTTPException(status_code=500, detail="The analysis service is not set up correctly.")
    # Constant-time comparison: a plain != leaks, via response timing,
    # how many leading characters of a guess were right.
    if not hmac.compare_digest(x_service_secret.encode("utf-8"), SERVICE_SECRET.encode("utf-8")):
        _limit("ip", _client_ip(request))
        audit_log.record("auth_failure", reason="bad_or_missing_secret")
        print(f"[api] auth rejected: {'wrong' if x_service_secret else 'missing'} service secret", flush=True)
        raise HTTPException(status_code=401, detail="The web app and the analysis service are not set up to work together.")


def _auth_errors(fn):
    """Runs one step of the sign-in code and turns what it raises into a status and a plain sentence."""
    try:
        return fn()
    except auth_service.NotSignedIn as e:
        raise HTTPException(status_code=401, detail=str(e)) from None
    except auth_assertion.NotConfigured:
        print("[api] refused: AUTH_ASSERTION_SECRET is missing or shorter than 32 characters", flush=True)
        raise HTTPException(status_code=503, detail=auth_service.NOT_SET_UP) from None
    except database.DatabaseUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


async def current_user(request: Request, x_service_secret: str = Header(default=""),
                       x_user_assertion: str = Header(default="")) -> auth_service.User:
    """The signed-in user a request is for: the service secret, the signed assertion for this very path and an active
    session, all three. Every route depends on it, except /health and /auth/sign-in (tests/api/test_route_coverage.py).

    It is async so that the owner set here is still set when the route runs: a plain dependency runs on another thread,
    with its own copy of the context."""
    _check_secret(request, x_service_secret)
    path = request.url.path
    try:
        user = await run_in_threadpool(_auth_errors, lambda: auth_service.current_user(x_user_assertion, path))
    except HTTPException as e:
        if e.status_code == 401:
            _limit("ip", _client_ip(request))
        raise
    if path not in _NOT_COUNTED:
        _limit("user", str(user.id))
    owner.set_owner(user.id)
    return user


SignedIn = Annotated[auth_service.User, Depends(current_user)]


def _limit(group: str, key: str, filename: str | None = None) -> None:
    """Rate limit for one key (see rate_limiter.py for the policy table).
    The key starts with the user's id wherever there is a user. Also binds
    the file name to the audit context, so every record for this request
    carries it; who it was is bound by auth_service.current_user()."""
    audit_log.bind(filename=(filename or "")[:80] or None)
    ok, retry = rate_limiter.check(group, key)
    if not ok:
        wait = math.ceil(retry)
        audit_log.record("rate_limited", scope=group, key_hash=audit_log.sha_short(key), retry_after=wait)
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests. Please wait {wait}s and try again.",
            headers={"Retry-After": str(wait)},
        )


NO_SUCH_FILE = "The uploaded file is no longer available — please upload it again."


def _no_file(file_url: str) -> dict:
    """Why a file cannot be read. One sentence for a file that never existed and for somebody else's.

    Only local:// addresses made by this app are accepted. This used to download ANY other URL it was handed, which let a
    caller make the server fetch arbitrary addresses, including internal ones (server-side request forgery)."""
    if not local_store.is_local_url(file_url):
        audit_log.record("blocked_remote_url")
        return {"success": False, "error": "Only files uploaded through this app can be analysed."}
    return {"success": False, "error": NO_SUCH_FILE}


def _fetch_blob(file_url: str, user: auth_service.User) -> tuple[bytes | None, dict | None]:
    """The owner check of every route that reads a file: (bytes, None), or (None, error) when this user has no such file."""
    data = local_store.load(file_url, user.id) if local_store.is_local_url(file_url) else None
    return (data, None) if data is not None else (None, _no_file(file_url))


class _Open:
    """The dataset a request works on: this file under this name, and the table cleaning has made of it."""

    def __init__(self, req, user: auth_service.User):
        self.owner, self.url, self.filename = str(user.id), req.fileUrl, req.filename
        self.dataset = datasets.find(user.id, req.fileUrl, req.filename)
        self.key = working_table.key(req.fileUrl, self.dataset.id if self.dataset else None)
        version = self.dataset.version if self.dataset else None
        self.version = version if version is not None and not version.is_original else None      # None: not cleaned yet
        self.agent_day = self.dataset.agent_since.astimezone().date() if self.dataset and self.dataset.agent_since else None

    def table(self):
        """The current version's table (a copy), or None while the dataset is still the original file."""
        hit = working_table.get(self.owner, self.key) if self.version else None
        return hit.cleaned_df.copy() if hit else None

    def with_table(self) -> dict:
        table = self.table()
        return {} if table is None else {"table": table}

    def was_read(self, out) -> None:
        """Version 1, as soon as a report says how many rows and columns the file has."""
        if self.dataset is not None and self.dataset.version is None and isinstance(out, dict) and out.get("success") and out.get("totalRows") is not None:
            versions.record_original(self.owner, self.dataset.id, out["totalRows"], out["totalColumns"])

    def facts(self) -> dict:
        """What the page shows when a dataset was cleaned before: which version this is, what made it and when."""
        if self.version is None:
            return {}
        return {"dataset": {"versionNo": self.version.number, "changedBy": self.version.words, "changedAt": self.version.created_at.isoformat(timespec="seconds"),
                            "agentRan": self.agent_day is not None}}


def _file_key(user: auth_service.User, file_url: str) -> str:
    """For the reports the page asks for by itself after every upload or import: counted per user and file, so that
    importing a folder of 20 files does not use up the minute."""
    return f"{user.id}:file:{audit_log.sha_short(file_url)}"


@app.post("/upload")
async def upload(request: Request, user: SignedIn, x_filename: str = Header(default=""), x_source: str = Header(default="")):
    """Receives a file as the raw request body (no multipart, so no extra
    dependency), streams it into the user's folder, records it as a dataset
    and returns {"url": "local://<id>"}. X-Filename is URL-encoded."""
    name = datasets.clean_name(unquote(x_filename))
    _limit("light", f"{user.id}:upload", name)

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > local_store.max_upload_bytes():
        return JSONResponse({"success": False, "error": "File is larger than the upload limit."}, status_code=413)

    writer = local_store.UploadWriter(user.id)
    try:
        async for chunk in request.stream():
            if chunk:
                writer.write(chunk)
        # The browser sends the file's real size. If fewer bytes arrived,
        # something on the way truncated the upload (this happened through
        # Next.js middleware's 10 MB body limit) — reject it loudly rather
        # than store a corrupted file that fails later, or worse, a CSV that
        # parses with rows silently missing.
        expected = request.headers.get("x-file-size", "")
        if expected.isdigit() and int(expected) != writer.size:
            writer.abort()
            audit_log.record("upload_incomplete", expected=int(expected), received=writer.size)
            return JSONResponse(
                {"success": False,
                 "error": f"The upload arrived incomplete ({writer.size:,} of {int(expected):,} bytes). Please try again."},
                status_code=400)
        url = writer.finish()
        source = "document_table" if x_source == "document_table" else "upload"
        await run_in_threadpool(datasets.record, user.id, writer.sha256, name, writer.size, source)
    except local_store.UploadTooLarge as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=413)
    except database.DatabaseUnavailable as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=503)
    except ValueError as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)
    except Exception as e:
        writer.abort()
        # An OSError text can carry a disk path: fixed message + reference id, the trace stays in the server log.
        return JSONResponse(_server_error(e), status_code=500)

    audit_log.record("upload", bytes=writer.size, upload_id=url[-8:])
    return {"success": True, "url": url, "bytes": writer.size}


@app.post("/connect/google-drive")
def connect_google_drive(req: DriveImportRequest, user: SignedIn):
    """Fetch link-shared Drive files into local storage (see data_connectors.py): one file or Google Sheet link as before,
    or a folder link / several links, which import every CSV, Excel and Google Sheet they point to."""
    _limit("light", str(user.id), "drive-import")
    try:
        out = data_connectors.import_drive_many(req.link, owner=user.id)
    except data_connectors.ConnectorError as e:
        audit_log.record("connect_failed", source="google_drive")
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)
    audit_log.record("connect_import", source="google_drive", bytes=out["bytes"], files=out.get("count", 1))
    return out


@app.post("/connect/mysql")
def connect_mysql(req: MySqlImportRequest, user: SignedIn):
    """Read one table from a MySQL server into local storage. Credentials are used once and never
    stored or logged; only a short hash of the host goes to the audit log."""
    _limit("light", str(user.id), "mysql-import")
    params = req.model_dump()
    host_hash = data_connectors.short_hash(str(req.host).strip().lower())
    try:
        out = data_connectors.import_mysql(params, owner=user.id)
    except data_connectors.ConnectorError as e:
        audit_log.record("connect_failed", source="mysql", host_hash=host_hash)
        return {"success": False, "error": str(e)}
    except Exception as e:
        audit_log.record("connect_failed", source="mysql", host_hash=host_hash)
        return {"success": False, "error": "Could not read from MySQL. Check the connection details."}
    audit_log.record("connect_import", source="mysql", host_hash=host_hash, rows=out["rows"], bytes=out["bytes"])
    return out


@app.post("/connect/postgres")
def connect_postgres(req: PostgresImportRequest, user: SignedIn):
    """Read one table or view from PostgreSQL into local storage. Same rules as /connect/mysql:
    credentials used once, never stored or logged; only a short hash of the host is audited."""
    _limit("light", str(user.id), "postgres-import")
    params = req.model_dump(exclude={"schema_name"})
    params["schema"] = req.schema_name
    host_hash = data_connectors.short_hash(str(req.host).strip().lower())
    try:
        out = data_connectors.import_postgres(params, owner=user.id)
    except data_connectors.ConnectorError as e:
        audit_log.record("connect_failed", source="postgres", host_hash=host_hash)
        return {"success": False, "error": str(e)}
    except Exception:
        audit_log.record("connect_failed", source="postgres", host_hash=host_hash)
        return {"success": False, "error": "Could not read from PostgreSQL. Check the connection details."}
    audit_log.record("connect_import", source="postgres", host_hash=host_hash, rows=out["rows"], bytes=out["bytes"])
    return out


@app.get("/health")
def health():
    # Cheap endpoint for Render's health checks / manual "is it up" pings —
    # deliberately requires no secret, since it reveals nothing sensitive.
    # Model names are reported so the UI shows what is really configured
    # (they can be changed via GROQ_CODE_MODEL / GROQ_CHAT_MODEL).
    return {
        "status": "ok",
        "models": {"code": llm_provider._CODE_MODEL, "chat": llm_provider._CHAT_MODEL},
        "fallbackConfigured": llm_provider.fallback_configured(),
        "sandboxMemoryCap": _SANDBOX_HAS_MEMORY_CAP,
    }


class SignOutRequest(BaseModel):
    everywhere: bool = False


MAX_SIGN_IN_BYTES = 64 * 1024


@app.post("/auth/sign-in")
async def auth_sign_in(request: Request, x_service_secret: str = Header(default=""),
                       x_user_assertion: str = Header(default="")):
    """The web app reports what Google or GitHub said. Answers with a new session, or with why there is none."""
    _check_secret(request, x_service_secret)
    _limit("ip", _client_ip(request))
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_SIGN_IN_BYTES:
            raise HTTPException(status_code=413, detail="That sign-in request is too large.")

    def work():
        req = auth_service.read_sign_in(x_user_assertion, request.url.path, body)
        _limit("light", "sign-in:" + audit_log.sha_short(f"{req.provider}:{req.providerAccountId}"))
        return auth_service.sign_in(req)
    return await run_in_threadpool(_auth_errors, work)


@app.post("/auth/sign-out")
def auth_sign_out(req: SignOutRequest, user: SignedIn):
    return _auth_errors(lambda: auth_service.sign_out(user, req.everywhere))


@app.get("/me")
def me(user: SignedIn):
    return _auth_errors(lambda: auth_service.profile(user))


@app.post("/analyze")
def analyze(req: AnalyzeRequest, user: SignedIn):
    _limit("medium", str(user.id), req.filename)

    # The working table: what cleaning left, or the rule-cleaned file of a moment ago (storage/working_table.py). With one,
    # the file is neither read nor parsed again. A cold cache is never an error: the file is read and cleaned as before.
    try:
        this = _Open(req, user)
        cached = working_table.get(this.owner, this.key)
        if cached is not None:
            out = run_analysis_from_cleaned_df(cached.cleaned_df, req.query, this.owner)
        else:
            content, err = _fetch_blob(req.fileUrl, user)
            if err is not None:
                return {**err, "resultType": "error", "resultData": None}
            out = run_analysis(content, req.filename, req.query, this.owner, file_url=this.key)
        if this.dataset is not None and isinstance(out, dict):      # which data the answer was computed from
            now = this.dataset.version
            out["datasetVersion"] = {"datasetId": str(this.dataset.id), "versionId": str(now.id) if now else None, "versionNo": now.number if now else 1}
        return scrub_result(out)
    except Exception as e:
        # Last-resort catch-all — analysis_service.py has its own internal
        # guards, but a public endpoint should never return a raw 500
        # regardless. If this ever fires, it means something slipped past
        # those internal guards and is worth investigating directly.
        return _server_error(e, resultType="error", resultData=None)


@app.post("/rag/index")
def rag_index(req: RagIndexRequest, user: SignedIn):
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        out = run_with_index_deadline(lambda: index_document(content, req.filename, str(user.id)))
    except Exception as e:
        return _server_error(e)
    _audit_pii_scan("document", out)
    return scrub_result(out)


@app.post("/rag/index/start")
def rag_index_start(req: RagIndexRequest, user: SignedIn):
    """The same indexing as /rag/index, as a background job: returns its id at once (rag/index_jobs.py)."""
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    def work(on_stage):
        try:
            out = run_with_index_deadline(lambda: index_document(content, req.filename, str(user.id)), on_stage=on_stage)
        except Exception as e:
            return _server_error(e)
        _audit_pii_scan("document", out)
        return scrub_result(out)

    return {"success": True, "jobId": index_jobs.start(str(user.id), f"{req.fileUrl}\n{req.filename}", work)}


@app.post("/rag/index/status")
def rag_index_status(req: RagIndexStatusRequest, user: SignedIn):
    _limit("poll", str(user.id))
    job = index_jobs.status(str(user.id), req.jobId)
    if job is None:     # never existed, another user's, or gone with a restart: the answer is the same
        return {"success": False, "status": "lost", "error": "Indexing was interrupted. Please upload the document again."}
    return {"success": True, **job}


@app.post("/rag/query")
def rag_query(req: RagQueryRequest, user: SignedIn):
    _limit("medium", str(user.id), req.filename)

    try:
        return scrub_result(_model_request(lambda: answer_question(req.docId, req.query, req.filename, str(user.id))))
    except Exception as e:
        return _server_error(e)


@app.post("/rag/insights")
def rag_insights(req: RagInsightsRequest, user: SignedIn):
    _limit("medium", str(user.id), req.filename)

    try:
        return scrub_result(_model_request(lambda: get_insights(req.docId, req.filename, str(user.id))))
    except Exception as e:
        return _server_error(e)


@app.post("/profile")
def profile(req: ProfileRequest, user: SignedIn):
    _limit("light", _file_key(user, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        out = cache_layer.cached_result("profile", content, lambda: get_profile(content, req.filename, **this.with_table()),
                                        extra=f"{req.filename}|{this.version.id if this.version else ''}")
        if out.get("success"):
            this.was_read(out)
            out = {**out, **this.facts()}
    except Exception as e:
        return _server_error(e)
    _audit_pii_scan("spreadsheet", out)
    return scrub_result(out)


@app.post("/pii/scan")
def pii_scan(req: PiiScanRequest, user: SignedIn):
    """Personal-data report for one dataset (Join Datasets tab). Counts and percentages only, never
    a value; the audit log gets the risk level and how many columns were flagged."""
    _limit("light", _file_key(user, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        out = cache_layer.cached_result("pii_scan", content, lambda: get_pii_scan(content, req.filename),
                                        extra=req.filename)
        _Open(req, user).was_read(out)
    except Exception as e:
        return _server_error(e)
    _audit_pii_scan("join", out)
    return scrub_result(out)


@app.post("/clean")
def clean(req: CleanRequest, user: SignedIn):
    _limit("light", _file_key(user, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        return scrub_result(cache_layer.cached_result(
            "clean", content, lambda: get_cleaning_report(content, req.filename), extra=req.filename))
    except Exception as e:
        return _server_error(e)


DATA_CHECKS_ERROR = "Data checks are unavailable for this file."


def _data_checks_payload(content: bytes, filename: str, table=None) -> dict:
    """Parse and clean exactly as /clean does (same reader, same cached cleaned
    table), or take the saved version the questions use, then run the deterministic checks. Raises on any failure; the route
    turns that into a fixed message so no exception text reaches the client."""
    from ingestion.file_reader import read_tabular_file
    from data_cleaning.cleaning import rule_based_clean
    from data_cleaning import data_checks

    if table is None:
        table, _log = cache_layer.cached_rule_clean(read_tabular_file(content, filename), content, rule_based_clean)
    result = data_checks.check_dataframe(table)
    return {
        "success": True,
        "filename": filename,
        "nRows": result["n_rows"],
        "cards": result["cards"],
        "columns": result["columns"],
    }


def _data_checks_response(content: bytes, filename: str, this: _Open) -> dict:
    try:
        return cache_layer.cached_result("data-checks", content, lambda: _data_checks_payload(content, filename, **this.with_table()),
                                         extra=f"{filename}|{this.version.id if this.version else ''}")
    except Exception as e:
        # Detail stays server-side only; the client gets a fixed message.
        print(f"[api] data-checks failed: {type(e).__name__}: {e}", flush=True)
        return {"success": False, "error": DATA_CHECKS_ERROR}


@app.post("/data-checks")
def data_checks_route(req: CleanRequest, user: SignedIn):
    _limit("light", _file_key(user, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    return scrub_result(_data_checks_response(content, req.filename, _Open(req, user)))


@app.post("/clean/agent")
def clean_agent(req: CleanAgentRequest, user: SignedIn):
    # Separate, explicitly user-triggered endpoint — see cleaning_agent.py's
    # docstring for why this is never called automatically the way /clean is.
    _limit("heavy", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        saved = []

        def keep(table):
            # What the agent leaves becomes the next version, and the questions that follow use it. The agent starts from
            # the original file every time; its own second step builds on its first.
            working_table.put(this.owner, this.key, req.filename, content, table, "agent", from_original=not saved)
            saved.append(True)
            audit_ledger.store_drop((this.owner, this.key))

        out = _model_request(lambda: run_cleaning_agent(content, req.filename, this.owner, on_applied=keep), "cleaning_agent")
        if not saved and this.version and isinstance(out, dict) and out.get("success"):
            _replace_damaged(this, content, keep)
        return scrub_result(out)
    except Exception as e:
        return _server_error(e)


def _replace_damaged(this: _Open, content: bytes, keep) -> None:
    """The agent found nothing to change, and the current version cannot be read: go on from the original file."""
    try:
        this.table()
    except versions.Damaged:
        from ingestion.file_reader import read_tabular_file
        from data_cleaning.cleaning import rule_based_clean
        keep(cache_layer.cached_rule_clean(read_tabular_file(content, this.filename), content, rule_based_clean)[0])


@app.post("/clean/fill")
def clean_fill(req: FillRequest, user: SignedIn):
    # Explicitly user-triggered: fills the remaining blank cells from the data itself (the column median for numbers,
    # "Unknown" for text; never dates, true/false flags or identifiers) and keeps the result as this user's working
    # table, so the questions that follow use it. No model is involved, so nothing can be invented.
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        return scrub_result(run_fill(content, req.filename, str(user.id), _Open(req, user).key, unknown=req.unknown,
                                  unknown_columns=req.unknownColumns))
    except Exception as e:
        return _server_error(e)


@app.post("/clean/scale")
def clean_scale(req: ScaleRequest, user: SignedIn):
    # The user's "yes" to the x1000 question: divides the values that are exactly 1000x too large by 1000 in the working
    # table. Explicit click only; no model is involved.
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        return scrub_result(scale_service.run_scale_fix(content, req.filename, str(user.id), _Open(req, user).key, req.columns))
    except Exception as e:
        return _server_error(e)


@app.post("/clean/audit")
def clean_audit(req: AuditRequest, user: SignedIn):
    # The audit trail: every change the pipeline made, with its row, column, before and after. Read-only.
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        return scrub_result(audit_service.audit_response(
            content, req.filename, this.owner, this.key, agent_day=this.agent_day, scope=req.scope, offset=req.offset, limit=req.limit,
            rule=req.rule, column=req.column, action=req.action, q=req.q, force=req.refresh))
    except Exception as e:
        return _server_error(e)


@app.post("/clean/audit/csv")
def clean_audit_csv(req: AuditRequest, user: SignedIn):
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        from fastapi.responses import PlainTextResponse
        this = _Open(req, user)
        return PlainTextResponse(audit_service.audit_csv(content, req.filename, this.owner, this.key, req.scope, agent_day=this.agent_day),
                                 media_type="text/csv")
    except Exception as e:
        return _server_error(e)


@app.post("/clean/duplicates")
def clean_duplicates(req: CleanAgentRequest, user: SignedIn):
    # The user's answer to "keep or remove the identical rows": drops the repeats from the working table.
    _limit("light", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        return scrub_result(audit_service.remove_duplicates(content, req.filename, str(user.id), _Open(req, user).key))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze")
def auto_analyze(req: AutoAnalyzeRequest, user: SignedIn):
    # Separate, explicitly user-triggered endpoint — costs several LLM
    # calls (insights + chart plan + up to 3 chart code-gens), see
    # auto_analyze_service.py's docstring for why this is never automatic.
    _limit("heavy", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        return scrub_result(_model_request(lambda: run_auto_analyze(content, req.filename, str(user.id), **this.with_table()), "auto_analyze"))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze/chart")
def auto_analyze_chart(req: ChartRedoRequest, user: SignedIn):
    # "Redo analysis" on one chart that could not be drawn: draws that chart only. Its model calls count against the
    # daily cap and run inside the normal request deadline (_model_request); at most two redos per chart.
    _limit("medium", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        return scrub_result(_model_request(lambda: redo_chart(
            content, req.filename, str(user.id), req.title, req.spec, req.why, file_key=this.key, **this.with_table())))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze/follow-up")
def auto_analyze_followup(req: FollowUpRequest, user: SignedIn):
    _limit("medium", str(user.id), req.filename)

    content, err = _fetch_blob(req.fileUrl, user)
    if err is not None:
        return err

    try:
        this = _Open(req, user)
        return scrub_result(_model_request(lambda: answer_followup(
            content, req.filename,
            [i.model_dump() for i in req.insights],
            req.question,
            [qa.model_dump() for qa in req.priorQa],
            str(user.id),
            **this.with_table(),
        )))
    except Exception as e:
        return _server_error(e)


@app.post("/multi-table/query")
def multi_table_query(req: MultiTableQueryRequest, user: SignedIn):
    _limit("medium", str(user.id), "multi-table")

    if len(req.datasets) < 2:
        return {"success": False, "error": "Add at least 2 datasets to ask a question across them."}

    def refused(ds, err):
        return {"success": False, "error": f"Could not fetch '{ds.filename}': {err['error']}"}

    for ds in req.datasets:         # every one of them is this user's, before any of them is read
        if not local_store.exists(ds.fileUrl, user.id):
            return refused(ds, _no_file(ds.fileUrl))
    tables = []
    for ds in req.datasets:
        content, err = _fetch_blob(ds.fileUrl, user)
        if err is not None:
            return refused(ds, err)
        try:
            tables.append({"alias": ds.alias, "csv_bytes": content, "filename": ds.filename, **_Open(ds, user).with_table()})
        except versions.Damaged as e:
            return refused(ds, {"error": str(e)})

    try:
        return scrub_result(_model_request(lambda: run_multi_table_query(tables, req.query, str(user.id))))
    except Exception as e:
        return _server_error(e)


@app.post("/multi-table/result")
def multi_table_result(req: JoinResultRequest, user: SignedIn):
    """A join result this user made, as a file or as a new dataset. No model is called and no query is run again."""
    _limit("light", str(user.id), "join-result")
    try:
        out = export_result(str(user.id), req.resultId, req.kind)
    except Exception as e:
        return _server_error(e)
    audit_log.record("join_result_export", kind=req.kind if out["success"] else "refused", rows=out.get("rows"))
    if "content" in out:
        from fastapi.responses import Response
        return Response(out["content"], media_type=out["mediaType"],
                        headers={"Content-Disposition": f'attachment; filename="{out["filename"]}"'})
    return out


NO_SUCH_DATASET = {"success": False, "error": "This dataset is not available. Reload the page to see your list."}


class RenameRequest(BaseModel):
    name: str = Field(max_length=1000)


def _listed(d: datasets.Dataset) -> dict:
    v = d.version
    return {"id": str(d.id), "name": d.name, "source": d.source, "bytes": d.bytes, "rows": v.rows if v else None, "columns": v.columns if v else None,
            "versions": d.version_count, "createdAt": d.created_at.isoformat(timespec="seconds"),
            "changedAt": (v.created_at if v else d.created_at).isoformat(timespec="seconds")}


def _dataset_route(work) -> dict:
    try:
        return scrub_result(work())
    except Exception as e:
        return _server_error(e)


@app.get("/datasets")
def list_datasets(user: SignedIn, search: str = ""):
    """The user's own tables, the last changed first."""
    def work():
        found, total = datasets.list_all(user.id, search)
        return {"success": True, "datasets": [_listed(d) for d in found], "total": total}
    return _dataset_route(work)


@app.get("/datasets/{dataset_id}")
def one_dataset(dataset_id: str, user: SignedIn):
    def work():
        d = datasets.get(user.id, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        return {"success": True, "dataset": _listed(d), "versions": [
            {"versionNo": v.number, "madeBy": v.words, "rows": v.rows, "columns": v.columns, "createdAt": v.created_at.isoformat(timespec="seconds"),
             "current": d.version is not None and v.id == d.version.id} for v in versions.history(user.id, d.id)]}
    return _dataset_route(work)


@app.patch("/datasets/{dataset_id}")
def rename_dataset(dataset_id: str, req: RenameRequest, user: SignedIn):
    def work():
        d = datasets.get(user.id, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        try:
            name = datasets.rename(user.id, d, req.name)
        except datasets.RenameRefused as e:
            return {"success": False, "error": str(e)}
        audit_log.record("dataset_renamed")
        return {"success": True, "name": name}
    return _dataset_route(work)


@app.post("/datasets/{dataset_id}/open")
def open_dataset(dataset_id: str, user: SignedIn):
    """What an upload answers with, for a dataset that is there already. Its current version is read now, so that a file
    that was altered is reported here and the first question does not wait for it."""
    _limit("light", f"{user.id}:open")

    def work():
        d = datasets.get(user.id, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        if local_store.load(d.url, user.id) is None:
            return {"success": False, "error": "The stored file of this dataset is missing or was changed outside the app. Upload it again."}
        working_table.get(str(user.id), working_table.key(d.url, d.id))
        audit_log.record("dataset_opened", version=d.version.number if d.version else 1)
        return {"success": True, "url": d.url, "filename": d.name, "versionNo": d.version.number if d.version else 1}
    return _dataset_route(work)


@app.get("/admin/stats")
def admin_stats(user: SignedIn):
    """Operational view for an administrator: cache hit rates, rate-limiter
    counters, and whether the audit log's hash chain is still intact.
    Totals only, never anyone's data. Who is an administrator is decided on
    the machine (auth/make_admin.py), never in the app."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only an administrator can see this.")
    return {
        "cache": cache_layer.stats(),
        "rateLimiter": {"enabled": rate_limiter.enabled(), **rate_limiter.limiter.stats()},
        "audit": {
            "chain": audit_log.verify_chain(),
            "eventCounts": audit_log.summarize(),
        },
        "sandboxMemoryCap": _SANDBOX_HAS_MEMORY_CAP,
        "llmUsage": llm_usage_stats(),
        "circuitBreakers": _breaker_stats(),
    }


def _breaker_stats() -> dict:
    return resilience.breaker_stats()
