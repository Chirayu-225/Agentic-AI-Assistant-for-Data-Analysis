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
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from dotenv import load_dotenv
# Local dev: .env wins over a stale shell variable (e.g. an old `set PYTHON_SERVICE_SECRET=...`).
# Hosted (Render sets RENDER, or set APP_ENV=production): the platform's real environment variables
# win, so a stray .env file can never silently override production secrets. See .env.example.
_HOSTED = bool(os.environ.get("RENDER")) or os.environ.get("APP_ENV", "").lower() == "production"
load_dotenv(override=not _HOSTED)

import requests
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from analysis.analysis_service import read_table, run_analysis, run_analysis_from_cleaned_df
from rag.rag_service import answer_question, get_insights, has_index, NOT_FOUND as DOCUMENT_GONE
from rag import index_files, old_chroma
from rag.warmup import start_warmup
from analysis.profile_service import get_profile, get_cleaning_report, get_pii_scan
from data_cleaning.fill_service import run_fill
from data_cleaning import audit_service, clean_review, clean_versions, notice
from data_cleaning import scale_service
from analysis.auto_analyze_service import run_auto_analyze, answer_followup, redo_chart
from analysis.multi_table_service import run_multi_table_query
from analysis.join_export import export_result
import bi_routes
from monitoring import arrivals
from metrics import catalogue, in_questions, remembered, values
from storage import added_by
from storage import versions
from storage import working_table
from security.error_scrub import scrub_result
from audit import activity, audit_ledger, audit_log
from storage import cache_layer
from storage import cleaning_decisions
from security import rate_limiter, sending
from security.secret_text import without_secrets
from storage import local_store
from storage import database
from storage import datasets
from storage import documents
from storage import in_use
from storage import job_queue
from storage import owner
from storage import policy
from storage import pulse
from storage import request_counts
from storage import result_store
from storage import saved
from storage import work_locks
from storage.space import Person, Space, personal
from auth import assertion as auth_assertion
from auth import accounts, administration, outside_tokens, workspaces
from auth import service as auth_service
from erasure import erase, goes_with
from outside import answers as outside_answers, calculate as outside_calculate, calls as outside_calls, files as outside_files, passages as outside_passages
from jobs import ai_calls, dataset as dataset_work, indexing, privacy
from jobs.lease import Lease, Lost
from ingestion import data_connectors
from ingestion.file_reader import should_use_large_csv_path
from llm.llm_provider import usage_stats as llm_usage_stats
from llm import gate, llm_provider, resilience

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
    """Deletions that a stop interrupted are finished first. Jobs are the workers' business (jobs/worker.py). Files that were stored but never recorded, because the
    app stopped in between, are removed. Without the database nothing is changed: then nobody can say which files are recorded."""
    try:
        if not erase.resume():
            erase.finish_in_background()
    except Exception as e:              # the database is down, say: it is tried again until it is done
        print(f"[api] unfinished deletions could not be looked up yet ({type(e).__name__})", flush=True)
        erase.finish_in_background()
    try:
        with work_locks.exclusive("sweep", "all", 0) as turn:
            if turn is None:
                return                  # another backend that starts at the same time is at it
            old_chroma.bring_all_over(accounts.is_known)
            removed = datasets.sweep(accounts.is_known) + index_files.sweep(accounts.is_known)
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
    allowed = accounts.allowed_emails()
    if allowed is None:
        print("[api] WARNING: ALLOWED_EMAILS is *, so anybody with a Google or GitHub account who can open the web app can sign in. See .env.example.", flush=True)
    elif not allowed:
        print("[api] WARNING: ALLOWED_EMAILS is not set or names no address, so nobody can sign in. See .env.example.", flush=True)
    start_warmup()      # in the background: startup does not wait for it
    alive = pulse.Pulse("backend", lambda: resilience.providers(llm_provider.fallback_configured())).start() if database.configured() else None
    yield
    if alive:
        alive.stop()
    audit_log.flush()
    database.close()


ai_calls.count_in_the_database()


def _count_request(group: str, key: str, rules) -> float | None:
    """One request on a limit that all processes share. The key starts with the user's id wherever there is a user."""
    try:
        person = Person(key.split(":")[0])
    except ValueError:
        person = None
    return request_counts.count(person, f"{group}:{key}", rules)


rate_limiter.set_store(_count_request)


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
    pulse.add("failures")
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
    something that was deleted meanwhile and a database that is down have a sentence of their own."""
    if isinstance(exc, (versions.Damaged, versions.Gone, saved.TableDamaged, database.DatabaseUnavailable, in_use.BeingDeleted, erase.Busy, erase.NotYours)):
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
_QUIET_PATHS = frozenset({"/health", "/rag/index/status", "/jobs/status"})
_NOT_COUNTED = _QUIET_PATHS | {"/auth/sign-out"}        # signing out must always work


# What a person asks the AI. Counted for the administrator, as a number for all users together.
_QUESTIONS = frozenset({"/analyze", "/rag/query", "/rag/insights", "/multi-table/query", "/auto-analyze/follow-up", "/auto-analyze/chart"})


_IN_PATH = re.compile(rf"^/(datasets|documents|history|results|{bi_routes.IN_PATH})/[^/]+")      # the log says what was asked for, not for which one


@app.middleware("http")
async def audit_requests(request: Request, call_next):
    """Every request gets an id (returned as X-Request-ID and stamped on
    every audit record written while handling it) and one `request` audit
    record on completion. _QUIET_PATHS are not recorded: they are polled
    constantly and reveal nothing. Limits are counted in current_user()."""
    path = request.url.path
    ip = _client_ip(request)
    ctx, token = audit_log.begin_request(method=request.method, path=_IN_PATH.sub(r"/\1/{id}", path), ip=audit_log.sha_short(ip, 10))
    t0 = time.time()
    status = 500
    request.state.working_for = []          # filled by current_user() and _workspace()
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = ctx["request_id"]
        return response
    finally:
        for key in request.state.working_for:
            in_use.end(key)
        if path in _QUESTIONS and status == 200:
            pulse.add("questions")
        if status >= 500:
            pulse.add("failures")
        if path not in _QUIET_PATHS:
            audit_log.record("request", status=status, duration_ms=round((time.time() - t0) * 1000, 1))
        audit_log.end_request(token)


# What a request may hold at most. The pages stop a person at the same length of a question (lib/limits.ts).
Address = Annotated[str, Field(max_length=2000)]
FileName = Annotated[str, Field(max_length=1000)]            # also the name of a column
Question = Annotated[str, Field(max_length=5000)]
Told = Annotated[str, Field(max_length=20_000)]              # a finding or an answer that the page sends back


class AnalyzeRequest(BaseModel):
    fileUrl: Address
    filename: FileName
    query: Question
    withoutRules: bool = False              # the saved rules of the workspace are switched off for this question


class RagIndexRequest(BaseModel):
    fileUrl: Address
    filename: FileName
    again: bool = False         # index it again although its index is there: a new scan, a new index


class RagIndexJobRequest(BaseModel):
    jobId: str = Field(max_length=64)


class RagQueryRequest(BaseModel):
    docId: Annotated[str, Field(max_length=64)]
    filename: FileName
    query: Question


class RagInsightsRequest(BaseModel):
    docId: Annotated[str, Field(max_length=64)]
    filename: FileName


class ProfileRequest(BaseModel):
    fileUrl: Address
    filename: FileName


class PiiScanRequest(BaseModel):
    fileUrl: Address
    filename: FileName


class CleanRequest(BaseModel):
    fileUrl: Address
    filename: FileName


class FileRequest(BaseModel):
    fileUrl: Address
    filename: FileName


class FillRequest(FileRequest):
    # also label the text blanks nothing in the file can fill with "Unknown" (a separate, explicit click)
    unknown: bool = False
    unknownColumns: list[FileName] = Field(default=[], max_length=5000)    # label just these columns' text blanks "Unknown" (the user's per-column answer)


class ScaleRequest(FileRequest):
    columns: list[FileName] = Field(default=[], max_length=5000)    # the columns the user said to divide by 1000 (the values are re-found server side)


class AuditRequest(FileRequest):
    scope: Annotated[str, Field(max_length=20)] = "clean"      # "agent" once the agent has run: the audit then covers its steps too
    offset: int = 0
    limit: int = 100
    rule: FileName | None = None
    column: FileName | None = None
    action: FileName | None = None
    q: FileName | None = None
    refresh: bool = False


class AutoAnalyzeRequest(BaseModel):
    fileUrl: Address
    filename: FileName


class ChartRedoRequest(BaseModel):
    fileUrl: Address
    filename: FileName
    title: str = Field(max_length=300)
    spec: str = Field(max_length=2000)
    why: str = Field(default="", max_length=300)
    reportId: str = Field(default="", max_length=64)      # the saved report the chart belongs to


class InsightItem(BaseModel):
    finding: Told
    action: Told


class QaPair(BaseModel):
    question: Question
    answer: Told


class FollowUpRequest(BaseModel):
    fileUrl: Address
    filename: FileName
    insights: list[InsightItem] = Field(max_length=100)
    question: Question
    priorQa: list[QaPair] = Field(default=[], max_length=500)
    reportId: str = Field(default="", max_length=64)


class DatasetRef(BaseModel):
    alias: FileName
    fileUrl: Address
    filename: FileName


class MultiTableQueryRequest(BaseModel):
    datasets: list[DatasetRef] = Field(max_length=50)
    query: Question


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
    came from (documents: jobs/indexing.py). Only the risk level and how many columns were flagged: never a value."""
    try:
        rep_ = out.get("piiReport") if isinstance(out, dict) and out.get("success") else None
        if not rep_:
            return
        audit_log.record("pii_scan", source=source, risk=rep_.get("risk"), flagged=len(rep_.get("flaggedColumns") or []))  # filename comes from bind()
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
    except auth_service.Paused as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except auth_assertion.NotConfigured:
        print("[api] refused: AUTH_ASSERTION_SECRET is missing or shorter than 32 characters", flush=True)
        raise HTTPException(status_code=503, detail=auth_service.NOT_SET_UP) from None
    except database.DatabaseUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from None


def _begin(request: Request, key: str) -> bool:
    """Noted here and not after the wait: a request that is cancelled must end it too."""
    if _auth_errors(lambda: in_use.begin(key)):
        request.state.working_for.append(key)
        return True
    return False


async def current_user(request: Request, x_service_secret: str = Header(default=""),
                       x_user_assertion: str = Header(default="")) -> auth_service.User:
    """The signed-in user a request is for: the service secret, the signed assertion for this very path and an active
    session, all three. Every route depends on it, except /health and /auth/sign-in (tests/api/test_route_coverage.py).

    It is async so that the owner set here is still set when the route runs: a plain dependency runs on another thread,
    with its own copy of the context."""
    await run_in_threadpool(_check_secret, request, x_service_secret)
    path = request.url.path
    try:
        user = await run_in_threadpool(_auth_errors, lambda: auth_service.current_user(x_user_assertion, path))
    except HTTPException as e:
        if e.status_code == 401:
            await run_in_threadpool(_limit, "ip", _client_ip(request))
        raise

    if not await run_in_threadpool(_begin, request, str(user.id)):           # the account is being deleted since a moment ago
        raise HTTPException(status_code=401, detail=auth_service.SIGNED_OUT)
    if path not in _NOT_COUNTED:
        await run_in_threadpool(_limit, "user", str(user.id))
    owner.set_owner(Person(user.id))
    return user


SignedIn = Annotated[auth_service.User, Depends(current_user)]


# ── AI programs outside of this app ──────────────────────────────────────────
# The second kind of sign-in. A route uses exactly one of the two: these take an access token and nothing else, the others never take one.
NO_WEB_PAGE = "A web page cannot use this address."


async def outside_caller(request: Request, authorization: str = Header(default="", max_length=500)) -> outside_tokens.Caller:
    """Who an outside AI program works for, and in which workspace: both come from the token. No owner is set for AI calls, so
    nothing behind these routes can make one."""
    if any(h in request.headers for h in ("origin", "sec-fetch-site", "referer")):
        audit_log.record("outside_refused", reason="web_page")
        raise HTTPException(status_code=403, detail=NO_WEB_PAGE)
    kind, _, token = authorization.partition(" ")
    try:
        who = await run_in_threadpool(_auth_errors, lambda: outside_tokens.caller(token.strip() if kind.lower() == "bearer" else ""))
        for key in dict.fromkeys((str(who.space.person), str(who.space))):
            if not await run_in_threadpool(_begin, request, key):           # it is being deleted since a moment ago
                raise outside_tokens.NotAccepted()
    except outside_tokens.NotAccepted as e:
        await run_in_threadpool(_limit, "ip", _client_ip(request))
        raise HTTPException(status_code=401, detail=str(e)) from None
    # The token's own limit first: a program that tries again and again uses up nothing of what the person's pages may ask.
    await run_in_threadpool(_limit, "outside", f"{who.space.person}:{who.token_id}")
    await run_in_threadpool(_limit, "user", str(who.space.person))
    return who


Outside = Annotated[outside_tokens.Caller, Depends(outside_caller)]


# ── in which workspace, and what for ─────────────────────────────────────────
# Every route says one of these: SignedIn (about the person only: no data of any workspace), Reads (any member), Changes (editors and
# owners) or Downloads. A route about data cannot forget it, because the functions behind it accept nothing but a Space, and
# the row rules look the role up again (tests/api/test_roles.py asks every route in every role).
VIEW_ONLY = "You can look at everything in this workspace, but not change it. Ask an owner for the editor role."
NO_DOWNLOADS = "Viewers cannot download from this workspace. Ask an owner for the editor role."


async def _workspace(request: Request, user: SignedIn, x_workspace: str = Header(default="", max_length=64)) -> Space:
    """The workspace the page has open, with this person's role there. The header is only a wish."""
    try:
        space = await run_in_threadpool(_auth_errors, lambda: workspaces.enter(user.id, x_workspace))
    except workspaces.NoSuchWorkspace as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    if space.team:
        if not await run_in_threadpool(_begin, request, str(space)):           # it is being deleted since a moment ago
            raise HTTPException(status_code=404, detail=str(workspaces.NoSuchWorkspace()))
        audit_log.bind(workspace_id=str(space))
    owner.set_owner(space)
    return space


async def _changes(space: Annotated[Space, Depends(_workspace)]) -> Space:
    if not space.may_change:
        raise HTTPException(status_code=403, detail=VIEW_ONLY)
    return space


async def _downloads(space: Annotated[Space, Depends(_workspace)]) -> Space:
    if not space.may_change and not (await run_in_threadpool(_auth_errors, lambda: policy.read(space))).viewers_download:
        raise HTTPException(status_code=403, detail=NO_DOWNLOADS)
    return space


Reads = Annotated[Space, Depends(_workspace)]
Changes = Annotated[Space, Depends(_changes)]
Downloads = Annotated[Space, Depends(_downloads)]


def _limit(group: str, key: str, filename: str | None = None) -> None:
    """Rate limit for one key (see rate_limiter.py for the policy table).
    The key starts with the user's id wherever there is a user. Also binds
    the file name to the audit context, so every record for this request
    carries it; who it was is bound by auth_service.current_user()."""
    audit_log.bind(filename=(filename or "")[:80] or None)
    ok, retry = rate_limiter.check(group, key)
    if not ok:
        wait = math.ceil(retry)
        pulse.add("refused")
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
    audit_log.bind(filename="")             # it may have been deleted: a page that is still open must not bring its name back
    return {"success": False, "error": NO_SUCH_FILE}


def _fetch_blob(file_url: str, space: Space, name: str = "") -> tuple[bytes | None, dict | None]:
    """The owner check of every route that reads a file: (bytes, None), or (None, error) when this user has no such file.
    With the page's `name` for it, the audit entry names the dataset it is now, so that its details can be erased with it and
    a page that is still open does not bring back a deleted name."""
    data = local_store.load(file_url, space) if local_store.is_local_url(file_url) else None
    if data is None:
        return None, _no_file(file_url)
    found = datasets.find(space, file_url, name) if name else None
    if found is not None:
        audit_log.bind(filename=found.name[:80], dataset_id=str(found.id))
    return data, None


class _Open(dataset_work.Open):
    """The dataset a request works on."""

    def __init__(self, req, space: Space):
        super().__init__(space, req.fileUrl, req.filename)


# ── saving what was answered (storage/saved.py) ──────────────────────────────
# Only what the page shows is kept, named here field by field, so a field added to an answer later is not saved by accident.
_ANSWER_FIELDS = ("success", "resultType", "resultData", "error", "unmappable", "abstained", "code", "method", "basis", "description",
                  "rowsAnalyzed", "resultRows", "rowCount", "totalRowCount", "truncated", "remarks", "llmFallbackUsed", "plan", "remembered", "cleaning")
_JOIN_FIELDS = ("success", "reasoning", "code", "summary", "takeaway", "relationships", "notes", "tables", "resultType", "resultData",
                "rowCount", "totalRowCount", "truncated", "columns", "joinCheck", "chart", "llmFallbackUsed", "cleaning")

_savers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="save")
_only, _text = dataset_work.only, dataset_work.as_text
SAVE_WAIT_S = 3.0           # the longest an answer waits for its saving
NOT_SAVED = "This answer could not be saved, so it will not be in your History."
NOT_SAVED_YET = "Saving this answer is taking long, so it may be missing from your History."
NOT_IN_REPORT = "This was not added to the saved report, because your data has changed since the report was made."


def _plain(text: str, limit: int) -> str:
    return without_secrets(str(text).replace("\x00", ""))[:limit]


def _keep(space, out: dict, work) -> dict:
    """The answer, with what became of saving it: {"id", "type"} or a {"note"} for the user. Saving runs beside the request
    and the answer waits a moment for it at most: whatever goes wrong there, the answer is shown. The deletion of an account waits
    for it too, and once that has begun nothing is saved."""
    def failed(job):
        if job.exception() is not None:
            print(f"[saved] an answer was not saved: {type(job.exception()).__name__}", flush=True)
    try:
        begun = in_use.enter(space)
    except database.DatabaseUnavailable:
        begun = False
    if not begun:
        return {**out, "saved": {"note": NOT_SAVED}}
    try:
        job = _savers.submit(work)
        job.add_done_callback(lambda _: in_use.leave(space))
        job.add_done_callback(failed)
        return {**out, "saved": job.result(SAVE_WAIT_S)}
    except TimeoutError:
        return {**out, "saved": {"note": NOT_SAVED_YET}}
    except Exception:
        return {**out, "saved": {"note": NOT_SAVED}}


def _keep_answer(this: _Open, question: str, out: dict) -> dict:
    """A question the app answered, or declined in words of its own. A technical failure is not an answer."""
    if not (out.get("success") or out.get("unmappable") or out.get("abstained")):
        return out

    def work():
        body = _only(out, _ANSWER_FIELDS) | ({"verification": _only(out["verification"], ("status",))} if out.get("verification") else {})
        return {"type": "answer", "id": str(saved.save_answer(this.owner, "question", saved.source_of(this.dataset), _plain(question, 4000), _text(body)))}
    return _keep(this.owner, out, work)


def _keep_report(this: _Open, out: dict) -> dict:
    if not out.get("success"):
        return out

    def work():
        report = uuid.uuid4()
        saved.save_result(this.owner, report, saved.REPORT, *dataset_work.report_to_save(out), [saved.source_of(this.dataset)])
        return {"type": "result", "id": str(report)}
    return _keep(this.owner, out, work)


def _with_cleaning(this: _Open, out: dict) -> dict:
    return {**out, "cleaning": this.cleaning()} if out.get("success") else out


def _keep_followup(this: _Open, req: FollowUpRequest, out: dict) -> dict:
    """In the history, and in the report it was asked about while that still stands for the same data."""
    if not out.get("success"):
        return out

    def work():
        source = saved.source_of(this.dataset)
        pair = {"question": req.question, "answer": out["answer"], "fallbackUsed": bool(out.get("llmFallbackUsed"))}

        def add(body, _redos):
            return _text({**body, "followUps": [*body.get("followUps", []), pair]})
        added = bool(req.reportId) and saved.change_report(this.owner, req.reportId, source, add)
        body = _only(out, ("success", "answer", "llmFallbackUsed", "cleaning")) | ({"reportId": req.reportId} if added else {})
        item = saved.save_answer(this.owner, "follow_up", source, _plain(req.question, 4000), _text(body))
        return {"type": "answer", "id": str(item), **({"note": NOT_IN_REPORT} if req.reportId and not added else {})}
    return _keep(this.owner, out, work)


def _failed_at(body: dict, title: str, spec: str) -> int | None:
    """Which chart of a saved report could not be drawn and has this title and description."""
    return next((i for i, ch in enumerate(body.get("charts", [])) if ch.get("failed") and ch.get("title") == title and ch.get("spec") == spec), None)


def _count_redo(this: _Open, req: ChartRedoRequest, by: int) -> int | None:
    """Counts one redo of a chart on its saved report (by=1), or takes it back (by=-1). The report's row is locked meanwhile, so
    two processes cannot both take the last one. Returns how many there are with this one, or None when the chart is in no saved
    report: then auto_analyze_service.py counts."""
    title, spec = (_plain(t, 2000) for t in (req.title, req.spec))
    now = None

    def count(body, redos):
        nonlocal now
        at = _failed_at(body, title, spec)
        if at is None:
            return None
        now = int(redos.get(str(at), 0)) + by
        if not 0 <= now <= saved.MAX_REDOS:
            return None                 # none left: nothing is changed
        redos[str(at)] = now
        return _text(body)
    if req.reportId:
        saved.change_report(this.owner, req.reportId, saved.source_of(this.dataset), count)
    return now


def _redo_counted(this: _Open, req: ChartRedoRequest, draw) -> dict:
    """Counts first, then draws. A redo that did not run, such as after the last AI call of the day, is given back."""
    used, out = _count_redo(this, req, 1), {}
    try:
        out = draw(used)
        return out
    finally:
        if used is not None and used <= saved.MAX_REDOS and not out.get("success"):
            try:
                _count_redo(this, req, -1)
            except database.DatabaseUnavailable as e:
                print(f"[api] a redo could not be given back: {type(e).__name__}", flush=True)


def _keep_chart(this: _Open, req: ChartRedoRequest, out: dict) -> dict:
    """A redrawn chart takes the place of the failed one in the saved report. It was counted there before it was drawn."""
    if not req.reportId or not out.get("success") or not out.get("chart"):
        return out

    def work():
        title, spec = (_plain(t, 2000) for t in (req.title, req.spec))

        def replace(body, _redos):
            at = _failed_at(body, title, spec)
            if at is None:
                return None
            charts = list(body["charts"])
            charts[at] = {"spec": spec, **dataset_work.report_chart(out["chart"])}
            return _text({**body, "charts": charts})
        if not saved.change_report(this.owner, req.reportId, saved.source_of(this.dataset), replace):
            return {"note": NOT_IN_REPORT}
        return {"type": "result", "id": req.reportId}
    return _keep(this.owner, out, work)


def _keep_join(opened: list[_Open], aliases: list[str], question: str, out: dict) -> dict:
    if not out.get("success"):
        return out
    owner_id = opened[0].owner

    def work():
        # The id of the whole table in memory is the saved result's id, so a download works the same before and after a restart.
        item = uuid.UUID(out["resultId"]) if out.get("resultId") else uuid.uuid4()
        table = result_store.get(owner_id, out["resultId"]) if out.get("resultId") else None
        names = {str(this.dataset.id): alias for this, alias in zip(opened, aliases)}
        body = _only(out, _JOIN_FIELDS) | {"question": question, "aliases": names}
        saved.save_result(owner_id, item, saved.JOIN, _plain(question, 300), _text(body), [saved.source_of(this.dataset) for this in opened], table)
        return {"type": "result", "id": str(item)}
    return _keep(owner_id, out, work)


# A small file is read once when it is registered, so that its rows are known without opening it. Larger files are counted
# when they are first opened, so that an upload stays fast. (Excel is read slower than CSV, hence its lower limit.)
ROW_COUNT_MAX_BYTES = {".csv": 5 * 1024 * 1024, ".xlsx": 1024 * 1024, ".xls": 1024 * 1024}


def _count_rows(space, url: str, name: str, size: int, found: datasets.Dataset | None = None) -> None:
    """Version 1 of a small new dataset, with its rows and columns. Never fails an upload: a file that cannot be read stays
    uncounted and says so when it is opened."""
    try:
        if size > ROW_COUNT_MAX_BYTES.get(os.path.splitext(name)[1].lower(), 0):
            return
        found = found or datasets.find(space, url, name)
        if found is None or found.version is not None:
            return
        content = local_store.load(url, space)
        if content is None:
            return
        from ingestion.file_reader import read_tabular_file
        table = read_tabular_file(content, name)
        versions.record_original(space, found.id, len(table), len(table.columns))
    except Exception as e:
        print(f"[upload] the rows of a new file were not counted: {type(e).__name__}", flush=True)


def _file_key(space: Space, file_url: str) -> str:
    """For the reports the page asks for by itself after every upload or import: counted per user and file, so that
    importing a folder of 20 files does not use up the minute."""
    return f"{space.person}:file:{audit_log.sha_short(file_url)}"


@app.post("/upload")
async def upload(request: Request, space: Changes, x_filename: str = Header(default=""), x_source: str = Header(default="")):
    """Receives a file as the raw request body (no multipart, so no extra
    dependency), streams it into the user's folder, records it as a dataset
    and returns {"url": "local://<id>"}. X-Filename is URL-encoded."""
    name = datasets.clean_name(unquote(x_filename))
    await run_in_threadpool(_limit, "light", f"{space.person}:upload", name)

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > local_store.max_upload_bytes():
        return JSONResponse({"success": False, "error": "File is larger than the upload limit."}, status_code=413)

    try:
        writer = local_store.UploadWriter(space)
    except in_use.BeingDeleted as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=409)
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
        source = "document_table" if x_source == "document_table" else "upload"
        url = await run_in_threadpool(datasets.put_in_place, space, writer, name, source)
        found = await run_in_threadpool(datasets.find, space, url, name)
        audit_log.bind(dataset_id=str(found.id) if found else None)
        await run_in_threadpool(_count_rows, space, url, name, writer.size, found)
    except local_store.UploadTooLarge as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=413)
    except in_use.BeingDeleted as e:
        writer.abort()
        return JSONResponse({"success": False, "error": str(e)}, status_code=409)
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
def connect_google_drive(req: DriveImportRequest, space: Changes):
    """Fetch link-shared Drive files into local storage (see data_connectors.py): one file or Google Sheet link as before,
    or a folder link / several links, which import every CSV, Excel and Google Sheet they point to."""
    _limit("light", space.person)
    try:
        out = data_connectors.import_drive_many(req.link, owner=space)
    except data_connectors.ConnectorError as e:
        audit_log.record("connect_failed", source="google_drive")
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)
    audit_log.record("connect_import", source="google_drive", bytes=out["bytes"], files=out.get("count", 1))
    for f in out.get("files") or [out]:
        _count_rows(space, f["url"], f["filename"], f.get("bytes") or 0)
    return out


@app.post("/connect/mysql")
def connect_mysql(req: MySqlImportRequest, space: Changes):
    """Read one table from a MySQL server into local storage. Credentials are used once and never
    stored or logged; only a short hash of the host goes to the audit log."""
    _limit("light", space.person)
    params = req.model_dump()
    host_hash = data_connectors.short_hash(str(req.host).strip().lower())
    try:
        out = data_connectors.import_mysql(params, owner=space)
    except data_connectors.ConnectorError as e:
        audit_log.record("connect_failed", source="mysql", host_hash=host_hash)
        return {"success": False, "error": str(e)}
    except Exception as e:
        audit_log.record("connect_failed", source="mysql", host_hash=host_hash)
        return {"success": False, "error": "Could not read from MySQL. Check the connection details."}
    audit_log.record("connect_import", source="mysql", host_hash=host_hash, rows=out["rows"], bytes=out["bytes"])
    return out


@app.post("/connect/postgres")
def connect_postgres(req: PostgresImportRequest, space: Changes):
    """Read one table or view from PostgreSQL into local storage. Same rules as /connect/mysql:
    credentials used once, never stored or logged; only a short hash of the host is audited."""
    _limit("light", space.person)
    params = req.model_dump(exclude={"schema_name"})
    params["schema"] = req.schema_name
    host_hash = data_connectors.short_hash(str(req.host).strip().lower())
    try:
        out = data_connectors.import_postgres(params, owner=space)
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
    await run_in_threadpool(_check_secret, request, x_service_secret)
    await run_in_threadpool(_limit, "ip", _client_ip(request))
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


# ── teams (auth/workspaces.py) ───────────────────────────────────────────────
class TeamName(BaseModel):
    name: str = Field(default="", max_length=200)


class Invitation(BaseModel):
    email: str = Field(default="", max_length=320)
    role: Literal["owner", "editor", "viewer"]


class InvitationId(BaseModel):
    id: str = Field(max_length=64)


class InvitationAnswer(InvitationId):
    accept: bool


class Member(BaseModel):
    person: str = Field(max_length=64)


class MemberRole(Member):
    role: Literal["owner", "editor", "viewer"]


def _team_route(who, event: str, work, **about) -> dict:
    """One change to a team, with its audit entry. It says who did what, and never the address of somebody else."""
    person = who.person if isinstance(who, Space) else who
    _limit("light", f"{person}:team")
    try:
        out = _auth_errors(work)
    except workspaces.Refused as e:
        return {"success": False, "error": str(e)}
    audit_log.record(event, **about)
    return {"success": True, **(out or {})}


@app.get("/workspaces")
def my_workspaces(user: SignedIn):
    return {"success": True, **_auth_errors(lambda: workspaces.mine(Person(user.id)))}


@app.post("/workspaces")
def create_workspace(req: TeamName, user: SignedIn):
    return _team_route(Person(user.id), "team_created", lambda: {"id": workspaces.create(Person(user.id), req.name)})


@app.post("/invitations/answer")
def answer_invitation(req: InvitationAnswer, user: SignedIn):
    return _team_route(Person(user.id), "invitation_answered", lambda: {"id": workspaces.answer(Person(user.id), req.id, req.accept)}, accepted=req.accept)


@app.get("/workspace")
def open_workspace(space: Reads):
    """The open workspace with its members, and for an owner its open invitations."""
    return {"success": True, **_auth_errors(lambda: workspaces.about(space))}


@app.post("/workspace/rename")
def rename_workspace(req: TeamName, space: Reads):
    return _team_route(space, "team_renamed", lambda: workspaces.rename(space, req.name))


@app.post("/workspace/invite")
def invite_member(req: Invitation, space: Reads):
    return _team_route(space, "member_invited", lambda: workspaces.invite(space, req.email, req.role), role=req.role)


@app.post("/workspace/withdraw")
def withdraw_invitation(req: InvitationId, space: Reads):
    return _team_route(space, "invitation_withdrawn", lambda: workspaces.withdraw(space, req.id))


@app.post("/workspace/role")
def change_role(req: MemberRole, space: Reads):
    return _team_route(space, "member_role_changed", lambda: workspaces.set_role(space, req.person, req.role), role=req.role)


class PrivacyPolicy(BaseModel):
    level: Literal["standard", "strict", "no_ai"]
    backup: Literal["always", "not_high", "never"]
    highRisk: Literal["refuse", "ask", "allow"]
    viewersDownload: bool


class PrivacyItem(BaseModel):
    fileUrl: str = Field(default="", max_length=2000)       # a dataset
    filename: str = Field(default="", max_length=1000)
    docId: str = Field(default="", max_length=64)           # or a document
    join: bool = False                                      # what a join question sends about the dataset


class OutsideSwitch(BaseModel):
    outside: Literal["off", "figures", "figures_and_text"]


class NewOutsideToken(BaseModel):
    name: str = Field(max_length=200)
    rights: list[Literal["read", "compute", "documents"]] = Field(max_length=3)
    days: int = outside_tokens.DAYS


class OutsideTokenId(BaseModel):
    id: str = Field(max_length=64)


class PrivateColumn(PrivacyItem):
    column: str = Field(min_length=1, max_length=500)
    private: bool


def _privacy_route(work) -> dict:
    def tried():
        try:
            return work()
        except policy.NotAllowed as e:
            return {"success": False, "error": str(e)}
    return _dataset_route(tried)


@app.get("/privacy")
def privacy_policy(space: Reads):
    """What this workspace allows to be sent to the AI. Every member may see it."""
    def work():
        now = policy.read(space)
        return {"success": True, "level": now.level, "backup": now.backup, "highRisk": now.high_risk, "viewersDownload": now.viewers_download,
                "outside": now.outside, "mayChange": space.role == "owner", "team": space.team, "backupConfigured": llm_provider.fallback_configured()}
    return _privacy_route(work)


@app.post("/privacy")
def change_privacy_policy(req: PrivacyPolicy, space: Reads):
    def work():
        _limit("light", space.person)
        policy.write(space, policy.WorkspacePolicy(req.level, req.backup, req.highRisk, req.viewersDownload))
        audit_log.record("privacy_changed", kind=req.level)
        return {"success": True}
    return _privacy_route(work)


@app.post("/privacy/outside")
def change_outside_switch(req: OutsideSwitch, space: Reads):
    """What AI programs outside of the app may get from this workspace. For its owners. Off ends every access token for it."""
    def work():
        _limit("light", space.person)
        policy.write_outside(space, req.outside)
        audit_log.record("outside_changed", kind=req.outside)
        return {"success": True}
    return _privacy_route(work)


@app.get("/outside-tokens")
def my_outside_tokens(space: Reads):
    """The person's own access tokens, for all their workspaces, and what the open one allows."""
    def work():
        now = policy.read(space)
        return {"success": True, "items": outside_tokens.mine(space.person), "outside": now.outside, "level": now.level, "mayCompute": space.may_change, "mostDays": outside_tokens.LONGEST_DAYS}
    return _privacy_route(work)


@app.post("/outside-tokens")
def make_outside_token(req: NewOutsideToken, space: Reads):
    """A token for the open workspace. This answer is the only one that holds its text."""
    def work():
        _limit("light", f"{space.person}:outside-token")
        try:
            return {"success": True, **outside_tokens.make(space, req.name, req.rights, req.days)}
        except outside_tokens.Refused as e:
            return {"success": False, "error": str(e)}
    return _privacy_route(work)


@app.post("/outside-tokens/end")
def end_outside_token(req: OutsideTokenId, user: SignedIn):
    def work():
        ended = outside_tokens.end(Person(user.id), req.id)
        return {"success": ended, **({} if ended else {"error": "There is no such access token. Reload the page to see your list."})}
    return _auth_errors(work)


class _Outside(BaseModel):
    """What an outside program sends. A field that is not named here is refused, so it cannot name a workspace or a person."""
    model_config = ConfigDict(extra="forbid")


class OutsideSearch(_Outside):
    search: str = Field(default="", max_length=200)


class OutsideDataset(_Outside):
    dataset_id: str = Field(max_length=64)


class OutsideCalculation(_Outside):
    dataset_id: str = Field(max_length=64)
    plan: dict[str, Any]


class OutsidePassages(_Outside):
    document_id: str = Field(max_length=64)
    question: str = Field(min_length=1, max_length=1000)


class OutsideAnswers(_Outside):
    kind: Literal["all", "questions", "auto_analyze", "joins", "documents", "outside"] = "all"
    page_number: int = Field(default=1, ge=1, le=100_000)


class OutsideAnswer(_Outside):
    type: Literal["answer", "result"]
    id: str = Field(max_length=64)


def _outside(who: outside_tokens.Caller, tool: str, right: str, work) -> dict:
    try:
        return scrub_result(outside_calls.answer(who, tool, right, work))
    except outside_tokens.NotAccepted as e:
        raise HTTPException(status_code=401, detail=str(e)) from None
    except Exception as e:
        return _server_error(e)


@app.post("/outside/list-data")
def outside_list_data(req: OutsideSearch, who: Outside):
    return _outside(who, "list_data", outside_tokens.READ, lambda: outside_files.list_data(who.space, req.search))


@app.post("/outside/describe-dataset")
def outside_describe_dataset(req: OutsideDataset, who: Outside):
    return _outside(who, "describe_dataset", outside_tokens.READ, lambda: outside_files.describe(who.space, req.dataset_id))


@app.post("/outside/calculate")
def outside_calculation(req: OutsideCalculation, who: Outside):
    return _outside(who, "calculate", outside_tokens.COMPUTE, lambda: outside_calculate.calculate(who, req.dataset_id, req.plan))


@app.post("/outside/search-document")
def outside_search_document(req: OutsidePassages, who: Outside):
    return _outside(who, "search_document", outside_tokens.DOCUMENTS, lambda: outside_passages.search(who.space, req.document_id, req.question))


@app.post("/outside/list-answers")
def outside_list_answers(req: OutsideAnswers, who: Outside):
    return _outside(who, "list_answers", outside_tokens.READ, lambda: outside_answers.list_answers(who.space, req.kind, req.page_number))


@app.post("/outside/get-answer")
def outside_get_answer(req: OutsideAnswer, who: Outside):
    return _outside(who, "get_answer", outside_tokens.READ, lambda: outside_answers.get_answer(who.space, req.type, req.id))


def _about_item(space, req: PrivacyItem) -> tuple:
    """(the document, the open dataset, an answer for the page when there is neither)."""
    if req.docId:
        doc = documents.get(space, req.docId)
        return doc, None, None if doc else NO_SUCH_DOCUMENT
    if not local_store.is_local_url(req.fileUrl) or not local_store.exists(req.fileUrl, space):
        return None, None, _no_file(req.fileUrl)
    this = _Open(req, space)
    return None, this, None if this.dataset else _no_file(req.fileUrl)


@app.post("/privacy/preview")
def privacy_preview(req: PrivacyItem, space: Reads):
    """What goes to the AI for this dataset or document, made from the text that is really sent. Asks no AI."""
    def work():
        _limit("light", space.person, req.filename)
        doc, this, none = _about_item(space, req)
        if none:
            return none
        if doc is not None:
            return privacy.preview_document(space, doc)
        content, err = _fetch_blob(req.fileUrl, space, req.filename)
        return err or {**privacy.preview(space, this, content, req.join), "mayMark": space.may_change, "mayClear": space.role == "owner"}
    return _privacy_route(work)


@app.post("/privacy/column")
def privacy_column(req: PrivateColumn, space: Changes):
    def work():
        _limit("light", space.person, req.filename)
        _, this, none = _about_item(space, PrivacyItem(fileUrl=req.fileUrl, filename=req.filename))
        if none:
            return none
        policy.mark_column(space, this.dataset.id, sending.key(req.column), req.private)
        audit_log.record("column_marked", kind="private" if req.private else "not_private")
        return {"success": True}
    return _privacy_route(work)


@app.post("/privacy/allow")
def privacy_allow(req: PrivacyItem, space: Changes):
    """This person says yes to the AI steps for one file whose report says high."""
    def work():
        _limit("light", space.person, req.filename)
        doc, this, none = _about_item(space, req)
        if none or not policy.confirm(space, doc.id if doc else this.dataset.id):
            return none or NO_SUCH_DATASET
        audit_log.record("ai_allowed", kind="document" if doc else "dataset")
        return {"success": True}
    return _privacy_route(work)


@app.get("/workspace/deletion")
def team_deletion(space: Reads):
    """What deleting the open team removes. For its owners."""
    return _dataset_route(lambda: _goes_with(goes_with.team(space), {"success": False, "error": "Only an owner of this team can delete it."}))


@app.post("/workspace/delete")
def delete_team(req: TeamName, space: Reads):
    """The team with everything in it, for everybody. The page asks for its name; it is compared here, as it is in the database."""
    def work():
        _limit("light", f"{space.person}:delete")
        try:
            finished = erase.team(space, req.name, own_requests=1)
        except erase.NotTheTeam as e:
            return {"success": False, "error": str(e)}
        audit_log.record("team_deleted")
        return {"success": True, "finished": finished}
    return _dataset_route(work)


@app.post("/workspace/remove")
def remove_member(req: Member, space: Reads):
    left = req.person.strip().lower() == str(space.person)
    return _team_route(space, "team_left" if left else "member_removed", lambda: workspaces.remove(space, req.person))


def _names(cached, content, filename: str) -> list:
    """The columns of the table a question was about, to find them in the code of its answer."""
    if cached is not None:
        return list(cached.cleaned_df.columns)
    if should_use_large_csv_path(content, filename):
        return []
    return list(read_table(content, filename).columns)              # in memory: the question has just read it


@app.post("/analyze")
def analyze(req: AnalyzeRequest, space: Changes):
    _limit("medium", space.person, req.filename)

    # The working table: what cleaning left, or the rule-cleaned file of a moment ago (storage/working_table.py). With one,
    # the file is neither read nor parsed again. A cold cache is never an error: the file is read and cleaned as before.
    try:
        this = _Open(req, space)
        cached = working_table.get(this.owner, this.key)
        content, err = (None, None) if cached is not None else _fetch_blob(req.fileUrl, space, req.filename)
        if err is not None:
            return {**err, "resultType": "error", "resultData": None}
        with privacy.about(space, [this]):
            memory = remembered.for_question(space, this.dataset.id, req.query, not req.withoutRules) if this.dataset is not None else None
            question = memory.question if memory else req.query             # with the names of metrics for the words that mean them
            meant = in_questions.named(space, this.dataset.id, question) if this.dataset is not None else None
            out = run_analysis(content, req.filename, question, this.owner, file_url=this.key, metrics=meant, memory=memory) if cached is None else \
                run_analysis_from_cleaned_df(cached.cleaned_df, question, this.owner, metrics=meant, memory=memory)
            out = meant.said(out) if meant else out
            out = memory.said(out) if memory else out
        if this.dataset is not None and isinstance(out, dict):      # which data the answer was computed from
            now = this.dataset.version
            out["datasetVersion"] = {"datasetId": str(this.dataset.id), "versionId": str(now.id) if now else None, "versionNo": now.number if now else 1}
            if out.get("success"):
                out["cleaning"] = this.cleaning(out, names=_names(cached, content, req.filename))
        return _keep_answer(this, req.query, scrub_result(out))
    except values.NotVerified:                      # the rows that a rule leaves out
        return {"success": False, "resultType": "error", "resultData": None, "error": catalogue.NOT_VERIFIED}
    except Exception as e:
        # Last-resort catch-all — analysis_service.py has its own internal
        # guards, but a public endpoint should never return a raw 500
        # regardless. If this ever fires, it means something slipped past
        # those internal guards and is worth investigating directly.
        return _server_error(e, resultType="error", resultData=None)


# ── long work on a dataset, done by a worker (storage/job_queue.py, jobs/dataset_jobs.py) ──
JOB_GONE = {"success": False, "status": "lost", "error": "This is not there any more. Start it again if you still need it."}
STOPPED_WORK = {
    job_queue.REPORT: "Auto-Analyze was interrupted because the app was stopped. It was not started again by itself, so that no AI call is made twice.",
    job_queue.AGENT: "The Data Quality Agent was interrupted because the app was stopped. It was not started again by itself, so that no AI call is made twice.",
}
STOPPED_WORK[job_queue.INVESTIGATE] = "The investigation was interrupted because the app was stopped. It was not started again by itself, so that no AI call is made twice."
CANCELLED_WORK = {job_queue.INVESTIGATE: "The investigation was cancelled.", job_queue.REPORT: "Auto-Analyze was cancelled. Your data was not changed.", job_queue.AGENT: "The Data Quality Agent was cancelled. Your data was not changed."}


class JobRequest(BaseModel):
    jobId: str = Field(max_length=64)


def _start_job(kind: str, req, space) -> dict:
    """Returns at once with an id to ask about. Asked for twice, it is one job."""
    _limit("heavy", space.person, req.filename)
    try:
        if not local_store.is_local_url(req.fileUrl) or not local_store.exists(req.fileUrl, space):
            return _no_file(req.fileUrl)
        this = _Open(req, space)
        if this.dataset is None:
            return _no_file(req.fileUrl)
        job_id, _ = job_queue.start(space, kind, this.dataset.id)
        return {"success": True, "jobId": str(job_id)}
    except job_queue.TooMany as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)


def _job_answer(space, job: job_queue.Found) -> tuple[dict | None, bool]:
    """(what the page shows for it, whether the data has changed since). None: it was deleted."""
    if job.result_id is not None:
        report = saved.get_result(space, str(job.result_id))
        return (None, True) if report is None else (
            {**report.body, "redosUsed": report.redos, "saved": {"type": "result", "id": str(report.id)}}, any(u.changed for u in report.used))
    if job.response is None:
        return None, True
    head, body = saved.unpack(job.response)
    dataset = datasets.get(space, str(job.dataset_id)) if job.dataset_id else None
    now = str(dataset.version.id) if dataset and dataset.version and not dataset.version.is_original else None
    return body, head.get("version") != now


def _job_state(space, job: job_queue.Found | None) -> dict:
    """waiting (how many jobs come first, and whether a worker runs), running (its stage, and how many AI calls it has made), done,
    interrupted (with a way to run it again), or lost."""
    if job is None:         # never existed or another user's: the answer is the same
        return JOB_GONE
    state = job.state
    about = {"jobId": str(job.id), "kind": job.kind, "status": state.status, "elapsed": state.elapsed}
    if state.status == "waiting":
        return {"success": True, **about, "before": state.before or 0, "worker": job_queue.worker_is_running()}
    if state.status == "running":
        return {"success": True, **about, "stage": state.stage or "reading", **({"aiCalls": state.done} if state.done else {})}
    if state.status in ("interrupted", "cancelled"):
        words = STOPPED_WORK if state.status == "interrupted" else CANCELLED_WORK
        return {"success": False, **about, "status": "interrupted", "cancelled": state.status == "cancelled", "canRunAgain": True, "error": words.get(job.kind, "This was stopped before it was finished.")}
    answer, changed = _job_answer(space, job)
    if answer is None:
        return JOB_GONE
    return {"success": True, **about, "status": "done", "result": answer, "changed": changed,
            "endedAt": job.ended_at.isoformat(timespec="seconds") if job.ended_at else None}


@app.post("/auto-analyze/start")
def auto_analyze_start(req: AutoAnalyzeRequest, space: Changes):
    return _start_job(job_queue.REPORT, req, space)


@app.post("/jobs/status")
def job_status(req: JobRequest, space: Reads):
    _limit("poll", space.person)
    try:
        return _job_state(space, job_queue.get(space, req.jobId))
    except Exception as e:
        return _server_error(e)


@app.post("/jobs/cancel")
def job_cancel(req: JobRequest, space: Changes):
    """Takes a job out of the queue, or stops it before its next AI call. Too late once it is saving its result."""
    _limit("light", space.person)
    try:
        job = job_queue.get(space, req.jobId)
        if job is None:
            return JOB_GONE
        dataset = datasets.get(space, str(job.dataset_id)) if job.dataset_id else None
        if dataset is not None:
            audit_log.bind(filename=dataset.name[:80], dataset_id=str(dataset.id))
        return {"success": True, "cancelled": job_queue.cancel_job(space, job.id)}
    except Exception as e:
        return _server_error(e)


@app.post("/jobs/latest")
def jobs_latest(req: AutoAnalyzeRequest, space: Reads):
    """For a page that is opened again: what is running for this dataset, and what was finished while the page was closed. An
    answer about data that has changed since is left out; a saved report stays in the history."""
    _limit("light", _file_key(space, req.fileUrl), req.filename)
    try:
        this = _Open(req, space)
        if this.dataset is None:
            return _no_file(req.fileUrl)
        states = [_job_state(space, job) for job in job_queue.latest(space, this.dataset.id) if job.state.status != "cancelled"]
        return {"success": True, "jobs": {s["kind"]: s for s in states if s["status"] != "lost" and not s.get("changed")}}
    except Exception as e:
        return _server_error(e)


# ── documents (storage/documents.py) ─────────────────────────────────────────
# A document is indexed once per user and file: its row in the database records the job and then the finished index, the
# personal-data report and the tables found in it. The index is in files in the user's own folder and outlives a restart.
NO_SUCH_DOCUMENT = {"success": False, "error": "This document is not available. Reload the page to see your list."}
ALREADY_INDEXING = "This document is being indexed already. Try again in a moment."
_DOC_ANSWER_FIELDS = ("success", "answer", "insights", "sources", "figureCheck", "llmFallbackUsed")
_TABLE_FIELDS = ("title", "page", "row_count", "col_count", "preview")
INSIGHTS_TITLE = "Key insights"


def _doc_result(doc: documents.Document, reused: bool) -> dict:
    """What indexing answers with, for a document that is indexed: the same before and after a restart."""
    return {"success": True, "doc_id": str(doc.id), "documentId": str(doc.id), "filename": doc.name, "piiReport": doc.pii_report,
            "char_count": doc.char_count, "chunk_count": doc.chunk_count, "word_count": doc.word_count, "tables": doc.tables or [],
            **({"reused": True} if reused else {})}


def _doc_problem(doc: documents.Document) -> dict:
    """Why a document of this user cannot be asked about, in words, and that it can be indexed again."""
    status = doc.status
    if status == "indexing":
        return {"success": False, "status": "indexing", "documentId": str(doc.id), "error": ALREADY_INDEXING}
    error = doc.error or (documents.INTERRUPTED if status == "interrupted" else documents.FAILED)
    return {"success": False, "status": status, "documentId": str(doc.id), "canIndexAgain": True, "error": error}


def _claim(space, req: RagIndexRequest, here: bool = False):
    """(document, its new job or None, an error for the page or None). None and no error: it is ready, or being indexed already."""
    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return None, None, err
    sha = hashlib.sha256(content).hexdigest()
    try:
        doc, job = documents.claim(space, sha, req.filename, req.again, here)
        audit_log.bind(document_id=str(doc.id))         # not kept: an entry written after the document was deleted gets no name
        doc = doc if job else old_chroma.for_document(space, doc)
        if not job and doc.status == "ready" and not has_index(doc.index, space):
            doc, job = documents.claim(space, sha, req.filename, True, here)         # its index went missing: build it again
    except job_queue.TooMany as e:
        return None, None, {"success": False, "error": str(e)}
    return doc, job, None


@app.post("/rag/index")
def rag_index(req: RagIndexRequest, space: Changes):
    """Indexes in this request, without a worker. The page does not use it: see /rag/index/start."""
    _limit("light", space.person, req.filename)
    try:
        doc, job, err = _claim(space, req, here=True)
        if err is not None:
            return err
        if job is None:
            return _doc_result(doc, reused=True) if doc.status == "ready" else _doc_problem(doc)
        try:
            with Lease(job) as lease:
                done = indexing.run(job, lease)
        except Lost:
            done = None
        except Exception as e:
            documents.fail(job, documents.FAILED)
            return {**_server_error(e), "documentId": str(doc.id), "canIndexAgain": True}
        return _doc_result(done, reused=False) if done else _not_indexed(documents.get(space, doc.id) or doc)
    except Exception as e:
        return _server_error(e)


@app.post("/rag/index/start")
def rag_index_start(req: RagIndexRequest, space: Changes):
    """Puts the document into the queue for a worker (jobs/worker.py) and returns the id to ask about, which is the document's. A
    document that is ready is answered with at once."""
    _limit("light", space.person, req.filename)
    try:
        doc, job, err = _claim(space, req)
        if err is not None:
            return err
        done = {"result": _doc_result(doc, reused=True)} if job is None and doc.status == "ready" else {}
        return {"success": True, "jobId": str(doc.id), **done}
    except Exception as e:
        return _server_error(e)


LOST_JOB = {"success": False, "status": "lost", "error": "This document is not there any more. Please upload it again."}


def _not_indexed(doc: documents.Document) -> dict:
    """Why its last job did not end well. The document may still be ready, with the index it had before."""
    earlier = doc.index_id is not None
    return {"success": False, "documentId": str(doc.id), "canIndexAgain": True,
            "error": (doc.error or documents.FAILED) + (" Until then you can use it as it was indexed before: open it from My datasets." if earlier else "")}


@app.post("/rag/index/status")
def rag_index_status(req: RagIndexJobRequest, space: Reads):
    """waiting (how many jobs come first, and whether a worker runs), running (its stage), done, interrupted, or lost."""
    _limit("poll", space.person)
    try:
        doc = documents.get(space, req.jobId)
        job = job_queue.of_document(space, doc.id) if doc else None
        if job is not None and not job.open:
            doc = documents.get(space, doc.id)            # as that job left it
        if doc is None:     # never existed or another user's: the answer is the same
            return LOST_JOB
        if job is not None and job.status == "waiting":
            return {"success": True, "status": "waiting", "before": job.before or 0, "elapsed": job.elapsed, "worker": job_queue.worker_is_running()}
        if doc.status == "indexing":
            job = job if job is not None and job.open else None         # another one has just begun
            return {"success": True, "status": "running", "stage": job and job.stage or "reading", "elapsed": job.elapsed if job else 0,
                    **({"done": job.done or 0, "total": job.total} if job and job.total else {})}
        if doc.status == "ready" and (job is None or job.status == "done"):
            return {"success": True, "status": "done", "stage": "checking", "elapsed": job.elapsed if job else 0, "result": _doc_result(doc, reused=False)}
        if doc.status == "interrupted" or (job is not None and job.status in ("interrupted", "cancelled")):
            return {**(_not_indexed(doc) if doc.index_id else _doc_problem(doc)), "status": "interrupted"}
        return {"success": True, "status": "done", "stage": "checking", "elapsed": job.elapsed if job else 0, "result": _not_indexed(doc)}
    except Exception as e:
        return _server_error(e)


@app.post("/rag/index/cancel")
def rag_index_cancel(req: RagIndexJobRequest, space: Changes):
    """Takes the document's job out of the queue, or stops it. A document that was indexed before stays as it was."""
    _limit("light", space.person)
    try:
        doc = documents.get(space, req.jobId)
        if doc is None:
            return LOST_JOB
        audit_log.bind(filename=doc.name[:80], document_id=str(doc.id))
        return {"success": True, "cancelled": documents.cancel(space, doc.id)}
    except Exception as e:
        return _server_error(e)


def _ready_document(space, doc_id: str) -> tuple[documents.Document | None, dict | None]:
    doc = documents.get(space, doc_id)
    if doc is None:             # the entry has neither its name nor its id: that would tell whether it is there for somebody else
        audit_log.bind(filename="")
        return None, {"success": False, "error": DOCUMENT_GONE}
    audit_log.bind(document_id=str(doc.id))
    if not _can_be_asked(doc):
        return None, _doc_problem(doc)
    doc = old_chroma.for_document(space, doc)
    if not has_index(doc.index, space):
        return None, _no_index(doc)
    return doc, None


def _can_be_asked(doc: documents.Document) -> bool:
    """Also while it is indexed again: with its earlier index."""
    return doc.status == "ready" or doc.index_id is not None


def _no_index(doc: documents.Document) -> dict:
    return {"success": False, "status": "missing", "documentId": str(doc.id), "canIndexAgain": True,
            "error": "The index of this document is missing. Index it again to ask about it."}


def _about(space, doc: documents.Document, ask) -> tuple[documents.Document, dict]:
    """ask(the name of the index), and the document as it was asked about. Asked once more when the document was indexed again just
    before its files were read. No model was called by then."""
    out = ask(doc.index)
    if out.get("error") == DOCUMENT_GONE:
        now = documents.get(space, doc.id)
        if now is not None and now.index != doc.index:
            return now, ask(now.index)
    return doc, out


def _keep_document_answer(space, doc: documents.Document, kind: str, question: str, out: dict) -> dict:
    """An answer about a document, with the passages and the figure check as they were shown. A technical failure is not saved."""
    if not out.get("success"):
        return out

    def work():
        body = _only(out, _DOC_ANSWER_FIELDS)
        item = saved.save_document_answer(space, kind, doc.id, doc.indexed_at, _plain(question, 4000), _text(body))
        return {"type": "answer", "id": str(item)}
    return _keep(space, out, work)


@app.post("/rag/query")
def rag_query(req: RagQueryRequest, space: Changes):
    _limit("medium", space.person, req.filename)

    try:
        doc, problem = _ready_document(space, req.docId)
        if problem is not None:
            return problem
        with privacy.about_document(space, doc):
            doc, out = _about(space, doc, lambda index: _model_request(lambda: answer_question(index, req.query, req.filename, space)))
        out = scrub_result(out)
    except Exception as e:
        return _server_error(e)
    return _keep_document_answer(space, doc, "document_question", req.query, out)


@app.post("/rag/insights")
def rag_insights(req: RagInsightsRequest, space: Changes):
    _limit("medium", space.person, req.filename)

    try:
        doc, problem = _ready_document(space, req.docId)
        if problem is not None:
            return problem
        with privacy.about_document(space, doc):
            doc, out = _about(space, doc, lambda index: _model_request(lambda: get_insights(index, req.filename, space)))
        out = scrub_result(out)
    except Exception as e:
        return _server_error(e)
    return _keep_document_answer(space, doc, "document_insights", INSIGHTS_TITLE, out)


@app.post("/profile")
def profile(req: ProfileRequest, space: Reads):
    _limit("light", _file_key(space, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        out = cache_layer.cached_result("profile", content, lambda: get_profile(content, req.filename, **this.with_table()),
                                        extra=f"{req.filename}|{this.version.id if this.version else ''}")
        if out.get("success"):
            this.was_read(out)
            out = {**out, **this.facts(), "cleaning": this.cleaning(), **({"datasetId": str(this.dataset.id)} if this.dataset else {})}
    except versions.Damaged as e:           # the page offers its earlier versions
        return {"success": False, "error": str(e), "datasetId": str(this.dataset.id)}
    except Exception as e:
        return _server_error(e)
    _audit_pii_scan("spreadsheet", out)
    return scrub_result(out)


@app.post("/pii/scan")
def pii_scan(req: PiiScanRequest, space: Reads):
    """Personal-data report for one dataset (Join Datasets tab). Counts and percentages only, never
    a value; the audit log gets the risk level and how many columns were flagged."""
    _limit("light", _file_key(space, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        out = cache_layer.cached_result("pii_scan", content, lambda: get_pii_scan(content, req.filename),
                                        extra=req.filename)
        _Open(req, space).was_read(out)
    except Exception as e:
        return _server_error(e)
    _audit_pii_scan("join", out)
    return scrub_result(out)


@app.post("/clean")
def clean(req: CleanRequest, space: Reads):
    _limit("light", _file_key(space, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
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
def data_checks_route(req: CleanRequest, space: Reads):
    _limit("light", _file_key(space, req.fileUrl), req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    return scrub_result(_data_checks_response(content, req.filename, _Open(req, space)))


@app.post("/clean/fill")
def clean_fill(req: FillRequest, space: Changes):
    # Explicitly user-triggered: fills the remaining blank cells from the data itself (the column median for numbers,
    # "Unknown" for text; never dates, true/false flags or identifiers) and keeps the result as this user's working
    # table, so the questions that follow use it. No model is involved, so nothing can be invented.
    _limit("light", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        if refused := _may_clean(space, this):
            return refused
        return scrub_result(run_fill(content, req.filename, space, this.key, unknown=req.unknown,
                                  unknown_columns=req.unknownColumns))
    except Exception as e:
        return _server_error(e)


@app.post("/clean/scale")
def clean_scale(req: ScaleRequest, space: Changes):
    # The user's "yes" to the x1000 question: divides the values that are exactly 1000x too large by 1000 in the working
    # table. Explicit click only; no model is involved.
    _limit("light", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        if refused := _may_clean(space, this):
            return refused
        return scrub_result(scale_service.run_scale_fix(content, req.filename, space, this.key, req.columns))
    except Exception as e:
        return _server_error(e)


@app.post("/clean/audit")
def clean_audit(req: AuditRequest, space: Reads):
    # The audit trail: every change the pipeline made, with its row, column, before and after. Read-only.
    _limit("light", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        return scrub_result(audit_service.audit_response(
            content, req.filename, this.owner, this.key, ops=_made_by(space, this), agent_day=this.agent_day, scope=req.scope, offset=req.offset, limit=req.limit,
            rule=req.rule, column=req.column, action=req.action, q=req.q, force=req.refresh))
    except audit_service.TooLarge as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)


@app.post("/clean/audit/csv")
def clean_audit_csv(req: AuditRequest, space: Downloads):
    _limit("light", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        from fastapi.responses import PlainTextResponse
        this = _Open(req, space)
        return PlainTextResponse(audit_service.audit_csv(content, req.filename, this.owner, this.key, req.scope, agent_day=this.agent_day, ops=_made_by(space, this)),
                                 media_type="text/csv")
    except audit_service.TooLarge as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)


@app.post("/clean/duplicates")
def clean_duplicates(req: FileRequest, space: Changes):
    # The user's answer to "keep or remove the identical rows": drops the repeats from the working table.
    _limit("light", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        if refused := _may_clean(space, this):
            return refused
        return scrub_result(audit_service.remove_duplicates(content, req.filename, space, this.key))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze")
def auto_analyze(req: AutoAnalyzeRequest, space: Changes):
    # Separate, explicitly user-triggered endpoint — costs several LLM
    # calls (insights + chart plan + up to 3 chart code-gens), see
    # auto_analyze_service.py's docstring for why this is never automatic.
    # It runs in this request, without a worker. The page does not use it: see /auto-analyze/start.
    _limit("heavy", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        with privacy.about(space, [this]):
            out = _model_request(lambda: run_auto_analyze(content, req.filename, space, **this.with_table()), "auto_analyze")
        return _keep_report(this, _with_cleaning(this, scrub_result(out)))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze/chart")
def auto_analyze_chart(req: ChartRedoRequest, space: Changes):
    # "Redo analysis" on one chart that could not be drawn: draws that chart only. Its model calls count against the
    # daily cap and run inside the normal request deadline (_model_request); at most two redos per chart.
    _limit("medium", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        with privacy.about(space, [this]):
            return _keep_chart(this, req, _redo_counted(this, req, lambda used: scrub_result(_model_request(lambda: redo_chart(
                content, req.filename, space, req.title, req.spec, req.why, file_key=this.key, used=used, **this.with_table())))))
    except Exception as e:
        return _server_error(e)


@app.post("/auto-analyze/follow-up")
def auto_analyze_followup(req: FollowUpRequest, space: Changes):
    _limit("medium", space.person, req.filename)

    content, err = _fetch_blob(req.fileUrl, space, req.filename)
    if err is not None:
        return err

    try:
        this = _Open(req, space)
        with privacy.about(space, [this]):
            out = scrub_result(_model_request(lambda: answer_followup(
                content, req.filename,
                [i.model_dump() for i in req.insights],
                req.question,
                [qa.model_dump() for qa in req.priorQa],
                space,
                **this.with_table(),
            )))
        return _keep_followup(this, req, _with_cleaning(this, out))
    except Exception as e:
        return _server_error(e)


@app.post("/multi-table/query")
def multi_table_query(req: MultiTableQueryRequest, space: Changes):
    _limit("medium", space.person)

    if len(req.datasets) < 2:
        return {"success": False, "error": "Add at least 2 datasets to ask a question across them."}

    def refused(ds, err):
        return {"success": False, "error": f"Could not fetch '{ds.filename}': {err['error']}"}

    for ds in req.datasets:         # every one of them is this user's, before any of them is read
        if not local_store.exists(ds.fileUrl, space):
            return refused(ds, _no_file(ds.fileUrl))
    tables, opened = [], []
    for ds in req.datasets:
        content, err = _fetch_blob(ds.fileUrl, space)
        if err is not None:
            return refused(ds, err)
        try:
            opened.append(_Open(ds, space))
            tables.append({"alias": ds.alias, "csv_bytes": content, "filename": ds.filename, **opened[-1].with_table()})
        except versions.Damaged as e:
            return refused(ds, {"error": str(e)})
    audit_log.bind(dataset_ids=[str(this.dataset.id) for this in opened if this.dataset])

    try:
        with privacy.about(space, opened):
            out = scrub_result(_model_request(lambda: run_multi_table_query(tables, req.query, space)))
        if out.get("success"):
            out["cleaning"] = [n for this, ds in zip(opened, req.datasets) for n in this.cleaning(name=ds.filename)]
        return _keep_join(opened, [ds.alias for ds in req.datasets], req.query, out)
    except Exception as e:
        return _server_error(e)


@app.post("/multi-table/result")
def multi_table_result(req: JoinResultRequest, space: Downloads):
    """A join result this user made, as a file or as a new dataset. No model is called and no query is run again."""
    _limit("light", space.person)
    try:
        out = export_result(space, req.resultId, req.kind, lambda sources: not all(outside_files.is_plain(space, i) for i in sources))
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


def _grouped(space, search: str) -> tuple[list[dict], list[datasets.Dataset]]:
    """(the tables taken from documents, by document, and the ones whose document is not there). A group is listed when its
    document's name or one of its tables matches the search; a search names which tables to show and opens the group.
    A table belongs to the newest document that lists it, so it is listed once."""
    wanted = search.strip().lower()
    tables, _ = datasets.list_all(space, "", "only")
    taken: set = set()
    groups = []
    docs = documents.list_all(space)[0]
    listed = documents.match_tables(docs, tables)
    for doc in docs:
        members = [d for d in listed[doc.id] if d.id not in taken]
        taken |= {d.id for d in members}
        shown = members if not wanted or wanted in doc.name.lower() else [d for d in members if wanted in d.name.lower()]
        if shown:
            groups.append({"documentId": str(doc.id), "documentName": doc.name, "total": len(members), "open": bool(wanted),
                           "tables": [_listed(d) for d in shown]})
    return groups, [d for d in tables if d.id not in taken and wanted in d.name.lower()]


def _with_names(space: Space, place: str, items: list[dict]) -> list[dict]:
    """In a team each item says who added it. In a personal workspace nobody else could have."""
    if space.team and items:
        makers, people = added_by.who(space, place, [i["id"] for i in items]), workspaces.names(space)
        for i in items:
            i["addedBy"] = people.get(makers.get(i["id"]) or "", workspaces.FORMER)
    return items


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
def list_datasets(space: Reads, search: str = ""):
    """The user's own tables, the last changed first."""
    def work():
        found, total = datasets.list_all(space, search, "exclude")
        groups, loose = _grouped(space, search)
        own = sorted([*found, *loose], key=lambda d: (d.version.created_at if d.version else d.created_at), reverse=True)
        rows = [_listed(d) for d in own]
        _with_names(space, "datasets", rows + [t for g in groups for t in g["tables"]])
        return {"success": True, "datasets": rows, "total": total + len(loose), "groups": groups}
    return _dataset_route(work)


@app.get("/datasets/{dataset_id}")
def one_dataset(dataset_id: str, space: Reads):
    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        return {"success": True, "dataset": _with_names(space, "datasets", [_listed(d)])[0], "versions": [
            {"versionNo": v.number, "madeBy": v.words, "rows": v.rows, "columns": v.columns, "createdAt": v.created_at.isoformat(timespec="seconds"),
             "current": d.version is not None and v.id == d.version.id} for v in versions.history(space, d.id)]}
    return _dataset_route(work)


@app.patch("/datasets/{dataset_id}")
def rename_dataset(dataset_id: str, req: RenameRequest, space: Changes):
    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        try:
            name = datasets.rename(space, d, req.name)
        except datasets.RenameRefused as e:
            return {"success": False, "error": str(e)}
        audit_log.bind(dataset_id=str(d.id), filename=name[:80])
        audit_log.record("dataset_renamed")
        return {"success": True, "name": name}
    return _dataset_route(work)


@app.post("/datasets/{dataset_id}/open")
def open_dataset(dataset_id: str, space: Reads):
    """What an upload answers with, for a dataset that is there already. Its current version is read now, so that a file
    that was altered is reported here and the first question does not wait for it."""
    _limit("light", f"{space.person}:open")

    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        if local_store.load(d.url, space) is None:
            return {"success": False, "error": "The stored file of this dataset is missing or was changed outside the app. Upload it again."}
        working_table.get(space, working_table.key(d.url, d.id))
        audit_log.bind(dataset_id=str(d.id), filename=d.name[:80])
        audit_log.record("dataset_opened", version=d.version.number if d.version else 1)
        return {"success": True, "url": d.url, "filename": d.name, "versionNo": d.version.number if d.version else 1}
    return _dataset_route(work)


class CleaningAnswer(BaseModel):
    question: str = Field(max_length=200)
    choice: str = Field(max_length=300)
    seen: str = Field(max_length=64)


class CleaningBack(BaseModel):
    version: int = Field(ge=1, le=1_000_000)
    instead: int = Field(ge=1, le=1_000_000)          # the one in use when the page was opened


class CleaningAnswers(BaseModel):
    answers: list[CleaningAnswer] = Field(max_length=clean_review.MOST_ANSWERS)
    agree: bool = False


def _cleaning_page(space: Space, d: datasets.Dataset) -> dict:
    page = clean_review.page(space, d)
    who = ""
    if space.team:
        maker = added_by.who(space, "datasets", [str(d.id)]).get(str(d.id))
        who = workspaces.names(space).get(maker or "", workspaces.FORMER)
    return {"success": True, "name": d.name, "versionNo": d.version.number if d.version else 1, "who": who, "you": str(page["right"]) != "", **page}


@app.get("/datasets/{dataset_id}/cleaning")
def cleaning_page(dataset_id: str, space: Reads, again: bool = False):
    """`again`: a large file is looked at once more after that failed. What waits for a decision about the cleaning of a dataset, what was decided, and the automatic steps. A viewer sees it and decides nothing."""
    _limit("light", f"{space.person}:cleaning")

    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        try:
            if again:
                clean_review.look_again(space, d)
            return _cleaning_page(space, d)
        except (clean_review.Refused, job_queue.TooMany) as e:
            return {"success": False, "error": str(e)}
    return _dataset_route(work)


@app.post("/datasets/{dataset_id}/cleaning")
def cleaning_apply(dataset_id: str, req: CleaningAnswers, space: Changes):
    """One press of Apply: one version, or nothing. The database checks once more who decides, and that each card is the newest one."""
    _limit("light", f"{space.person}:cleaning")

    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        audit_log.bind(dataset_id=str(d.id), filename=d.name[:80])
        try:
            done = clean_review.apply(space, d, [a.model_dump() for a in req.answers], req.agree)
        except clean_review.Changed as e:
            return {"success": False, "changed": True, "error": str(e), "page": _cleaning_page(space, datasets.get(space, dataset_id))}
        except (clean_review.Refused, clean_versions.NotSaved, versions.Gone, job_queue.TooMany) as e:
            return {"success": False, "error": str(e)}
        if done.get("working"):                  # a large file: a job applies it, and writes the audit entry
            return {"success": True, "applied": 0, "feeds": [], "page": _cleaning_page(space, d)}
        audit_log.record("cleaning_decided", decisions=done["applied"], waiting=done["waiting"])
        again = [{"name": name, "state": o.state, "reasons": bi_routes.reasons(o.reasons)} for name, o in arrivals.decided(space, datasets.get(space, dataset_id)) if o is not None]
        return {"success": True, "applied": done["applied"], "feeds": again, "page": _cleaning_page(space, datasets.get(space, dataset_id))}
    return _dataset_route(work)


@app.post("/datasets/{dataset_id}/cleaning/help")
def cleaning_help_route(dataset_id: str, space: Changes):
    """The one AI call about the open questions of a layout. It suggests; nothing is applied or ticked."""
    _limit("medium", space.person)

    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        audit_log.bind(dataset_id=str(d.id), filename=d.name[:80])

        def call(text, first):
            with ai_calls.asking(first):
                return llm_provider.llm_chat_call(gate.says(text, *text.contains), temperature=0.0, max_tokens=1500)      # as clean_ai.packet declared it
        try:
            with privacy.about(space, [dataset_work.Open(space, d.url, d.name, d)]):
                resilience.run_with_deadline(lambda: clean_review.ask_ai(space, d, call), "default")
        except (clean_review.Refused, resilience.UserFacingError) as e:
            return {"success": False, "error": str(e)}
        audit_log.record("cleaning_help_asked")
        return {"success": True, "page": _cleaning_page(space, datasets.get(space, dataset_id))}
    return _dataset_route(work)


def _made_by(space: Space, this: _Open) -> list | None:
    """The operations that made the table in use, when the new cleaning did."""
    return clean_versions.list_of(space, this.dataset) if this.dataset is not None and this.version is not None and this.version.kind == clean_versions.KIND else None


@app.post("/datasets/{dataset_id}/cleaning/back")
def cleaning_back(dataset_id: str, req: CleaningBack, space: Changes):
    """An earlier version becomes the one in use again. Nothing is deleted, and the way forward stays open."""
    _limit("light", f"{space.person}:cleaning")

    def work():
        d = datasets.get(space, dataset_id)
        if d is None:
            return NO_SUCH_DATASET
        try:
            clean_review.back(space, d, req.version, req.instead)
        except clean_review.Refused as e:
            return {"success": False, "error": str(e)}
        audit_log.bind(dataset_id=str(d.id), filename=d.name[:80])
        audit_log.record("cleaning_went_back", version=req.version)
        arrivals.decided(space, datasets.get(space, dataset_id))              # the next file does not repeat what was taken back
        return {"success": True, "page": _cleaning_page(space, datasets.get(space, dataset_id))}
    return _dataset_route(work)


def _may_clean(space: Space, this: _Open) -> dict | None:
    """The answer for somebody who may not decide about the cleaning of this data, or None. The database holds the same rule.
    The tools from before start from their own cleaning, so on a table of the new one they would throw its decisions away."""
    if this.dataset is None:
        return None
    if cleaning_decisions.right(None, space, this.dataset.id):
        return {"success": False, "error": "This data is cleaned with the new rules. Open “Look at the cleaning” to decide about it."} if _made_by(space, this) is not None else None
    return {"success": False, "error": "Only the person who added this data decides about its cleaning. If that person is not there, an owner of the workspace can."}


def _doc_row(doc: documents.Document) -> dict:
    """One row of the documents on My datasets."""
    return {"id": str(doc.id), "name": doc.name, "fileType": doc.file_type, "status": doc.status, "passages": doc.chunk_count,
            "personalData": doc.personal_data, "tables": len(doc.tables or []), "createdAt": doc.created_at.isoformat(timespec="seconds"),
            "indexedAt": doc.indexed_at.isoformat(timespec="seconds") if doc.indexed_at else None}


@app.get("/documents")
def list_documents(space: Reads, search: str = ""):
    """The user's indexed documents, the newest first."""
    def work():
        found, total = documents.list_all(space, search)
        return {"success": True, "documents": _with_names(space, "documents", [_doc_row(d) for d in found]), "total": total}
    return _dataset_route(work)


@app.get("/documents/{document_id}")
def one_document(document_id: str, space: Reads):
    """The document as it was indexed: its personal-data report and its tables are the stored ones, nothing is scanned."""
    def work():
        doc = documents.get(space, document_id)
        if doc is None:
            return NO_SUCH_DOCUMENT
        return {"success": True, "document": _with_names(space, "documents", [_doc_row(doc)])[0], "fileUrl": doc.url, "piiReport": doc.pii_report, "tables": doc.tables or []}
    return _dataset_route(work)


@app.post("/documents/{document_id}/open")
def open_document(document_id: str, space: Reads):
    """What indexing answers with, for a document that is indexed already: its index is used as it is, not built again."""
    _limit("light", f"{space.person}:open")

    def work():
        doc = documents.get(space, document_id)
        if doc is None:
            return NO_SUCH_DOCUMENT
        if not _can_be_asked(doc):
            return {**_doc_problem(doc), "fileUrl": doc.url, "filename": doc.name}
        doc = old_chroma.for_document(space, doc)
        if not has_index(doc.index, space):
            return {**_no_index(doc), "fileUrl": doc.url, "filename": doc.name}
        audit_log.bind(filename=doc.name[:80], document_id=str(doc.id))
        audit_log.record("document_opened")
        return {**_doc_result(doc, reused=True), "fileUrl": doc.url}
    return _dataset_route(work)


NO_SUCH_ITEM = {"success": False, "error": "This saved answer is not available. Reload the page to see your list."}


def _item(s: saved.Saved) -> dict:
    """One row of the history. `status` says how far the answer was checked, as it was said when it was given."""
    return {"id": str(s.id), "type": "answer" if s.where == "history" else "result", "kind": s.kind, "title": s.title, **s.marks,
            "datasets": s.names, "versionNo": s.used[0].version_no if len(s.used) == 1 else None,
            "savedAt": s.created_at.isoformat(timespec="seconds")}


def _item_page(space, kind: str, search: str, page: int, results_only: bool) -> dict:
    found, total = saved.list_items(space, kind if kind in saved.TABS else "all", search, page, results_only)
    items = [_item(s) for s in found]
    _name_answers(space, items)
    return {"success": True, "items": items, "total": total, "page": page, "pages": max(math.ceil(total / saved.PAGE), 1)}


def _name_answers(space: Space, items: list[dict]) -> None:
    """In a team: who asked."""
    for kind, place in (("answer", "history"), ("result", "results")):
        _with_names(space, place, [i for i in items if i["type"] == kind])


def _cleaning_since(space: Space, s: saved.Saved, then: list[dict]) -> str:
    said = []
    for u in s.used:
        now = notice.of_id(space, u.dataset_id)
        if now is None:
            continue
        before = next((n for n in then if n.get("name", u.name) == u.name), None)
        if text := notice.since(before, now):
            said.append((f"{u.name}: " if len(s.used) > 1 else "") + text)
    return " ".join(said)


def _opened_item(space: Space, s: saved.Saved | None) -> dict:
    """The saved answer as it was, with the datasets it came from, then and now. Nothing is computed and no model is asked."""
    if s is None:
        return NO_SUCH_ITEM
    body = dict(s.body)
    aliases = body.pop("aliases", {})
    if s.kind == saved.JOIN:
        body["resultId"] = str(s.id) if s.has_file else None
    since = _cleaning_since(space, s, body["cleaning"]) if isinstance(body.get("cleaning"), list) else ""       # beside the answer, which stays what it was
    d, item = s.document, _item(s)
    _name_answers(space, [item])
    return {"success": True, "item": item, "response": body, "cleaningSince": since, "redosUsed": s.redos, "question": body.pop("question", s.title), "sources": [
        {"id": str(u.dataset_id), "name": u.name, "url": local_store.SCHEME + local_store.content_id(u.file_sha256), "alias": aliases.get(str(u.dataset_id)),
         "versionNo": u.version_no, "currentVersionNo": u.current_no, "changed": u.changed} for u in s.used],
        **({"document": {"id": str(d.document_id), "name": d.name, "url": local_store.SCHEME + local_store.content_id(d.file_sha256),
                         "indexedAt": d.indexed_then, "currentIndexedAt": d.indexed_now, "ready": d.status == "ready", "changed": d.changed}} if d else {})}


PageNumber = Annotated[int, Query(ge=1, le=100_000)]


@app.get("/history")
def list_history(space: Reads, kind: str = "all", search: str = "", page: PageNumber = 1):
    """Everything this user was answered, the newest first: questions, follow-ups, Auto-Analyze reports and joins."""
    return _dataset_route(lambda: _item_page(space, kind, search, page, False))


@app.get("/history/{item_id}")
def one_answer(item_id: str, space: Reads):
    return _dataset_route(lambda: _opened_item(space, saved.get_answer(space, item_id)))


@app.get("/results")
def list_results(space: Reads, kind: str = "all", search: str = "", page: PageNumber = 1):
    """The same list with the Auto-Analyze reports and join results only."""
    return _dataset_route(lambda: _item_page(space, kind, search, page, True))


@app.get("/results/{item_id}")
def one_result(item_id: str, space: Reads):
    return _dataset_route(lambda: _opened_item(space, saved.get_result(space, item_id)))


# ── deleting (erasure/) ──────────────────────────────────────────────────────
# Each kind has two routes: GET .../deletion says in words what goes with the item, DELETE does it. The page shows the first
# before it asks for the second.
def _goes_with(found: dict | None, none: dict) -> dict:
    return none if found is None else {"success": True, **found}


def _deleted(space, event: str, none: dict, work, **about) -> dict:
    _limit("light", f"{space.person}:delete")
    if not work():
        return none
    audit_log.record(event, **about)
    return {"success": True}


@app.get("/datasets/{dataset_id}/deletion")
def dataset_deletion(dataset_id: str, space: Changes):
    return _dataset_route(lambda: _goes_with(goes_with.for_everybody(space, goes_with.dataset(space, dataset_id), "datasets", dataset_id), NO_SUCH_DATASET))


@app.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: str, space: Changes):
    """The dataset with its versions, answers and reports, and every join result made from it."""
    return _dataset_route(lambda: _deleted(space, "dataset_deleted", NO_SUCH_DATASET, lambda: erase.dataset(space, dataset_id)))


bi_routes.add(app, SimpleNamespace(Reads=Reads, Changes=Changes, limit=_limit, route=_dataset_route, goes_with=_goes_with, deleted=_deleted))


@app.get("/documents/{document_id}/deletion")
def document_deletion(document_id: str, space: Changes):
    return _dataset_route(lambda: _goes_with(goes_with.for_everybody(space, goes_with.document(space, document_id), "documents", document_id), NO_SUCH_DOCUMENT))


@app.delete("/documents/{document_id}")
def delete_document(document_id: str, space: Changes):
    """The document with its index, upload, answers and tables, and older documents of the same name."""
    return _dataset_route(lambda: _deleted(space, "document_deleted", NO_SUCH_DOCUMENT, lambda: erase.document(space, document_id)))


@app.get("/history/{item_id}/deletion")
def answer_deletion(item_id: str, space: Changes):
    return _dataset_route(lambda: _goes_with(goes_with.for_everybody(space, goes_with.answer(space, item_id), "history", item_id), NO_SUCH_ITEM))


@app.delete("/history/{item_id}")
def delete_answer(item_id: str, space: Changes):
    return _dataset_route(lambda: _deleted(space, "answer_deleted", NO_SUCH_ITEM, lambda: erase.answer(space, item_id)))


@app.get("/results/{item_id}/deletion")
def result_deletion(item_id: str, space: Changes):
    return _dataset_route(lambda: _goes_with(goes_with.for_everybody(space, goes_with.result(space, item_id), "results", item_id), NO_SUCH_ITEM))


@app.delete("/results/{item_id}")
def delete_result(item_id: str, space: Changes):
    return _dataset_route(lambda: _deleted(space, "result_deleted", NO_SUCH_ITEM, lambda: erase.result(space, item_id)))


class DeleteAccountRequest(BaseModel):
    confirm: str = Field(default="", max_length=20)
    teams: dict[Annotated[str, Field(max_length=64)], Annotated[str, Field(max_length=64)]] = Field(default={}, max_length=200)      # accounts.start_erasing()


@app.get("/me/deletion")
def account_deletion(user: SignedIn):
    """What "Delete my data" removes, counted now."""
    return _dataset_route(lambda: {"success": True, **goes_with.everything(user.id)})


@app.post("/me/delete")
def delete_account(req: DeleteAccountRequest, user: SignedIn):
    """The account and everything in it. The page asks for the word; it is checked here too, so that no request can do this by
    accident. "finished" is False when a file is still in use: it is tried again until it is gone."""
    def work():
        if req.confirm != "DELETE":
            return {"success": False, "error": "Type DELETE to confirm. Nothing was deleted."}
        try:
            finished = erase.everything(user.id, own_requests=1, teams=req.teams)
        except erase.ChooseFirst as e:
            return {"success": False, "error": str(e)}
        audit_log.record("account_deleted")
        return {"success": True, "finished": finished}
    return _dataset_route(work)


@app.get("/my-activity")
def my_activity(user: SignedIn, search: Annotated[str, Query(max_length=200)] = "", page: PageNumber = 1):
    """The signed-in user's own audit entries in plain words, the newest first."""
    return _dataset_route(lambda: {"success": True, **activity.page(Person(user.id), search, page)})


@app.get("/admin/stats")
def admin_stats(user: SignedIn):
    """Operational view for an administrator: cache hit rates, rate-limiter
    counters, and whether the audit log's hash chain is still intact.
    Totals only, never anyone's data. Who is an administrator is decided on
    the machine (auth/make_admin.py), never in the app."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only an administrator can see this.")
    return {
        "process": os.getpid(),         # the figures of caches and circuit breakers are those of this backend process alone
        "cache": cache_layer.stats(),
        "rateLimiter": {"enabled": rate_limiter.enabled(), **rate_limiter.limiter.stats()},
        "audit": audit_log.status(),
        "sandboxMemoryCap": _SANDBOX_HAS_MEMORY_CAP,
        "llmUsage": llm_usage_stats(),
        "circuitBreakers": _breaker_stats(),
    }


def _breaker_stats() -> dict:
    return resilience.breaker_stats()


def _for_administrator(user, work) -> dict:
    """Checked here and again by the database (storage/migrations/0018)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail=str(administration.NotAdministrator()))
    _limit("light", str(user.id))
    try:
        return {"success": True, **work(Person(user.id))}
    except administration.NotAdministrator as e:
        raise HTTPException(status_code=403, detail=str(e)) from None
    except administration.NotDone as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return _server_error(e)


_LOOK_AGAIN_S = 600
_slow_figures: dict = {"at": 0.0}
_slow_lock = threading.Lock()


def _checked_now_and_then() -> dict:
    """Checking the whole chain and measuring the folders take time, so each process does it at most every ten minutes."""
    with _slow_lock:
        if time.time() - _slow_figures["at"] > _LOOK_AGAIN_S:
            chain = audit_log.status()["chain"]
            _slow_figures.update(at=time.time(), auditFine=chain["ok"], auditEntries=chain["records"], filesBytes=local_store.bytes_of())
        return {k: v for k, v in _slow_figures.items() if k != "at"} | {
            "checkedAt": datetime.fromtimestamp(_slow_figures["at"], timezone.utc).isoformat(timespec="seconds")}


@app.get("/admin/service")
def admin_service(user: SignedIn):
    """Now, today and the last 30 days. Totals of all users together."""
    return _for_administrator(user, lambda me: {
        "processes": administration.processes(me), "days": administration.days(me), "databaseBytes": administration.database_bytes(me),
        "freeBytes": shutil.disk_usage(local_store.data_dir() if os.path.isdir(local_store.data_dir()) else os.getcwd()).free,
        "cap": llm_provider.daily_cap(), **_checked_now_and_then()})


@app.get("/admin/people")
def admin_people(user: SignedIn, search: Annotated[str, Query(max_length=200)] = "", page: PageNumber = 1):
    def work(me):
        items, total = administration.people(me, search, page)
        for i in items:
            i["bytes"] = local_store.bytes_of(personal(Person(i["id"])))
        return {"items": items, "page": page, "pages": max(1, math.ceil(total / administration.PAGE)), "total": total}
    return _for_administrator(user, work)


class PersonLimitRequest(BaseModel):
    person: uuid.UUID
    limit: int | None = Field(default=None, ge=0, le=1_000_000)       # none: the usual one again


class PersonPauseRequest(BaseModel):
    person: uuid.UUID
    paused: bool


def _administered(whom: uuid.UUID, event: str, kind: str, **fields) -> dict:
    """Two entries: one the person finds in their own activity, and one for the administrator, which names nobody."""
    audit_log.record(event, actor=auth_service.audit_actor(str(whom)), **fields)
    audit_log.record("administered", kind=kind)
    return {}


@app.post("/admin/limit")
def admin_limit(req: PersonLimitRequest, user: SignedIn):
    def work(me):
        administration.set_limit(me, req.person, req.limit)
        return _administered(req.person, "limit_changed", "limit", call_limit=req.limit)
    return _for_administrator(user, work)


@app.post("/admin/pause")
def admin_pause(req: PersonPauseRequest, user: SignedIn):
    def work(me):
        administration.pause(me, req.person, req.paused)
        return _administered(req.person, "account_paused" if req.paused else "account_resumed", "pause" if req.paused else "resume")
    return _for_administrator(user, work)


@app.get("/admin/jobs")
def admin_jobs(user: SignedIn):
    return _for_administrator(user, lambda me: {"items": administration.jobs(me)})
