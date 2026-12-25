"""
llm_provider.py — Centralised LLM call layer.

Single source of truth for all model inference. Every other module calls
llm_code_call / llm_chat_call / llm_uncached_code_call from here.

Every text says what it contains (llm/gate.py). One that does not, or that the workspace does not allow, is not sent.

PRIMARY: Groq (GROQ_API_KEY)
    CODE slot  → openai/gpt-oss-20b   (fast pandas/SQL generation)
    CHAT slot  → openai/gpt-oss-120b  (insights, RAG answers, follow-ups)
    Override with GROQ_CODE_MODEL / GROQ_CHAT_MODEL without a code change.

FALLBACK (optional): any OpenAI-compatible /chat/completions endpoint.
    Groq has retired this app's models twice (llama-3.1-8b-instant and
    llama-3.3-70b-versatile were shut down 2026-08-16; every request then
    404'd). A single provider is a single point of failure, so if the
    primary call fails and these are set, the same prompt is retried on
    the fallback:
        FALLBACK_LLM_BASE_URL   e.g. https://api.openai.com/v1
        FALLBACK_LLM_API_KEY
        FALLBACK_CODE_MODEL     model for the CODE slot
        FALLBACK_CHAT_MODEL     model for the CHAT slot (defaults to CODE)
    Uses plain HTTP via `requests`, so no extra SDK is needed.

    GEMINI PRESET: setting only GEMINI_API_KEY (free key from Google AI
    Studio) makes Gemini the fallback through Google's OpenAI-compatible
    endpoint. Optional: GEMINI_MODEL (or GEMINI_CODE_MODEL / GEMINI_CHAT_MODEL),
    GEMINI_BASE_URL. Explicit FALLBACK_* settings win over the preset.

RESILIENCE (llm/resilience.py): a circuit breaker per provider skips one that
keeps failing, and every call respects the request's deadline. The Groq
client's own hidden retries are off: each of its 3 attempts would get the full
timeout again, so a hung server could hold a request for 3x its deadline.
_groq_request retries instead, and only while the request has time left.

DAILY CAP: LLM_DAILY_CALL_LIMIT (default 400) caps real model calls per
UTC day across ALL users, so a public demo can pause but can never drain
the Groq quota. Cached answers don't count. Set the limit to 0 to
disable the cap (not recommended for anything public).

EACH MODEL has its own limit on top: LLM_MODEL_DAILY_LIMIT (default 90), since
the provider counts each model by itself. What is counted is what was sent to
the model; a call it turned down with a 429 is given back. When the main model
has none left, the backup answers, or the user is told. The backup's calls are
counted under its own model name, without a limit.

EACH USER'S OWN LIMIT comes before that cap. This package knows no users and
no database, so api.py hands in a counter with set_counter(): it counts both
in the database, for every process of the app together. A call that the
backup answers after the main provider failed is one call, for both counts.
Without a counter (tools run by hand, such as evaluation/) only the cap
applies, counted in logs/llm_usage.json. The app reads that file once a day,
before its first call, so calls made there earlier that day are included.

No Streamlit dependency: this module used to import streamlit for
st.cache_data and st.error, which made a UI library load-bearing inside
the FastAPI service. The code-generation cache is now a small in-process
TTL + LRU cache below, keyed on (model, prompt, temperature, session_id)
so one session's generated code is never returned to another session.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from llm import gate, resilience

_CODE_MODEL = os.environ.get("GROQ_CODE_MODEL", "openai/gpt-oss-20b")
_CHAT_MODEL = os.environ.get("GROQ_CHAT_MODEL", "openai/gpt-oss-120b")

_client = None

# Whether the most recent model call on this thread stopped because it hit
# its token budget (finish_reason == "length"). A cut-off answer must never
# be cached: code generation that ran out of room is missing its closing
# lines, and caching it made "try again" return the same broken answer.
_tls = threading.local()

# Provider-reported token use for every successful model call in this process. The daily cap counts CALLS,
# but the provider's quota is in TOKENS, so capacity can only be planned from measured tokens per call.
_token_lock = threading.Lock()
_tokens = {"calls": 0, "prompt": 0, "completion": 0, "unreported": 0}


def _record_tokens(prompt_tokens, completion_tokens) -> None:
    with _token_lock:
        if prompt_tokens is None and completion_tokens is None:
            _tokens["unreported"] += 1
            return
        _tokens["calls"] += 1
        _tokens["prompt"] += int(prompt_tokens or 0)
        _tokens["completion"] += int(completion_tokens or 0)


def last_rate_limit():
    """{"retry_after": seconds or None, "daily": bool} for the most recent call this thread gave up on, else None.
    The provider's quota is a continuously refilling bucket, so retry_after is how long until the request fits."""
    return getattr(_tls, "last_rate_limit", None)


def clear_last_rate_limit() -> None:
    _tls.last_rate_limit = None


def token_stats() -> dict:
    """Snapshot of provider-reported tokens since process start (diff two snapshots to measure one task)."""
    with _token_lock:
        return dict(_tokens)


def last_call_truncated() -> bool:
    return bool(getattr(_tls, "truncated", False))


def _get_client():
    """Return a cached Groq client. Raises a clear error if the key is missing."""
    global _client
    if _client is not None:
        return _client
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "GROQ_API_KEY is not set. Add it to the backend's .env "
            "(see .env.example). Get a key at https://console.groq.com"
        )
    from groq import Groq
    _client = Groq(api_key=api_key, max_retries=0)   # retries are ours, see _groq_request
    return _client


_GROQ_RETRIES = 2


def _groq_transient(exc: Exception) -> bool:
    """A short outage worth another try. A timeout is not: the time it took is gone, and the backup needs the rest."""
    if "timeout" in type(exc).__name__.lower():
        return False
    return getattr(exc, "status_code", None) in (500, 502, 503, 504) or type(exc).__name__ == "APIConnectionError"


def _groq_request(client, **kwargs):
    """One completion, with at most _GROQ_RETRIES retries. Every attempt gets only the time the request has left,
    and none is started that could not finish inside it."""
    attempt = 0
    while True:
        try:
            return client.chat.completions.create(timeout=resilience.call_timeout(90), **kwargs)
        except Exception as exc:
            wait = 0.5 * 2 ** attempt + random.uniform(0.0, 0.25)
            if attempt >= _GROQ_RETRIES or not _groq_transient(exc) or wait + 1.0 >= resilience.remaining():
                raise
            attempt += 1
            print(f"[llm] Groq: {type(exc).__name__}; retry {attempt}/{_GROQ_RETRIES} in {wait:.1f}s", flush=True)
            time.sleep(wait)


def _call_groq(prompt: str, temperature: float, model: str, max_tokens: int) -> str:
    client = _get_client()
    kwargs = {}
    if model.startswith("openai/gpt-oss"):
        # gpt-oss are reasoning models: hidden reasoning tokens count against
        # max_tokens, so a small budget can be fully spent on reasoning and
        # leave an EMPTY answer. Ask for low effort (via extra_body so older
        # groq SDKs don't reject the argument).
        kwargs["extra_body"] = {"reasoning_effort": "low"}
    resp = _groq_request(
        client,
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
        **kwargs,
    )
    choice = resp.choices[0]
    text = choice.message.content or ""
    usage = getattr(resp, "usage", None)
    _record_tokens(getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))
    _tls.truncated = choice.finish_reason == "length"
    if _tls.truncated:
        print(f"[llm] answer from {model} hit max_tokens={max_tokens} and was cut off", flush=True)
    if not text.strip():
        print(f"[llm] empty answer from {model} (finish_reason={choice.finish_reason}, "
              f"max_tokens={max_tokens})", flush=True)
        raise RuntimeError(
            f"Model returned an empty answer (finish_reason={choice.finish_reason}) — try again."
        )
    return text


def _fallback_model(slot: str) -> str | None:
    code = os.environ.get("FALLBACK_CODE_MODEL", "")
    if slot == "chat":
        return os.environ.get("FALLBACK_CHAT_MODEL", "") or code or None
    return code or None


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_DEFAULT_MODEL = "gemini-3.8-flash"


def _fallback_config(slot: str) -> tuple[str, str, str] | None:
    """(base URL, API key, model) of the second provider for this slot, or
    None. Explicit FALLBACK_* settings first, then the Gemini preset."""
    base = os.environ.get("FALLBACK_LLM_BASE_URL", "").rstrip("/")
    key = os.environ.get("FALLBACK_LLM_API_KEY", "")
    model = _fallback_model(slot)
    if base and key and model:
        return base, key, model
    gkey = os.environ.get("GEMINI_API_KEY", "")
    if gkey:
        default = os.environ.get("GEMINI_MODEL", "") or GEMINI_DEFAULT_MODEL
        gmodel = os.environ.get("GEMINI_CHAT_MODEL" if slot == "chat" else "GEMINI_CODE_MODEL", "") or default
        return (os.environ.get("GEMINI_BASE_URL", "") or GEMINI_BASE_URL).rstrip("/"), gkey, gmodel
    return None


_FALLBACK_RETRIES = 1            # one short retry, never more
_FALLBACK_SHORT_429_S = 5.0      # a 429 is retried only when the provider asks for a wait this small
_FALLBACK_RETRY_STATUSES = (502, 503, 504)


def _fallback_timeout() -> float:
    """Seconds one fallback call may take (FALLBACK_TIMEOUT_S, default 60). It is always cut down to what the
    request has left, so a hung provider can never hold a request past its deadline."""
    try:
        return max(5.0, float(os.environ.get("FALLBACK_TIMEOUT_S", "60")))
    except ValueError:
        return 60.0


def _fallback_retry_wait(resp) -> float | None:
    """How long to wait before the one retry, or None when this response must not be retried.
    502/503/504: a transient provider hiccup, wait about a second. 429: only when the provider itself asks for
    a short wait (Retry-After header or Google's retryDelay). Every other status, 4xx included, is final."""
    jitter = random.uniform(0.0, 0.5)
    if resp.status_code in _FALLBACK_RETRY_STATUSES:
        return 1.0 + jitter
    if resp.status_code == 429:
        asked = None
        try:
            header = resp.headers.get("retry-after")
            if header:
                asked = float(header)
        except (TypeError, ValueError):
            pass
        if asked is None:
            m = re.search(r'"retryDelay"\s*:\s*"([0-9.]+)s"', getattr(resp, "text", "") or "")
            asked = float(m.group(1)) if m else None
        if asked is not None and asked <= _FALLBACK_SHORT_429_S:
            return asked + jitter
    return None


def _call_fallback(prompt: str, temperature: float, slot: str, max_tokens: int) -> str:
    import requests
    base, key, model = _fallback_config(slot)  # type: ignore[misc]
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature, "max_tokens": max_tokens}
    if model.startswith("gemini"):
        # Gemini models think before answering and the hidden thinking counts
        # against max_tokens; keep it low so the answer is not crowded out.
        effort = os.environ.get("GEMINI_REASONING_EFFORT", "low")
        if effort:
            body["reasoning_effort"] = effort
    attempt = 0
    while True:
        resp = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=body,
            timeout=resilience.call_timeout(_fallback_timeout()),
        )
        wait = _fallback_retry_wait(resp) if resp.status_code >= 400 else None
        # One short retry only, and only if the wait still fits inside the request's deadline.
        if wait is None or attempt >= _FALLBACK_RETRIES or wait + 1.0 >= resilience.remaining():
            break
        attempt += 1
        print(f"[llm] fallback returned HTTP {resp.status_code}; retrying once in {wait:.1f}s", flush=True)
        time.sleep(wait)
    resp.raise_for_status()
    body = resp.json()
    usage = body.get("usage") or {}
    _record_tokens(usage.get("prompt_tokens"), usage.get("completion_tokens"))
    choice = body["choices"][0]
    _tls.truncated = choice.get("finish_reason") == "length"
    text = (choice["message"].get("content") or "")
    if not text.strip():
        raise RuntimeError(f"Fallback model {model} returned an empty answer.")
    return text


def fallback_configured() -> bool:
    return _fallback_config("code") is not None


# ── Daily usage cap ───────────────────────────────────────────────────────────

class DailyLimitReached(resilience.UserFacingError):
    """Raised when today's LLM call budget is spent."""


class CannotCount(resilience.UserFacingError):
    """The user's calls cannot be counted right now, so none is made. The message says why."""


class ProvidersFailed(resilience.UserFacingError):
    """No provider answered; the message names each one's real cause in plain words."""


class _Skipped(RuntimeError):
    """A provider that was not called because its circuit is open. `kind` is what made it open."""

    def __init__(self, kind: str | None):
        super().__init__("skipped: its circuit is open after " + (kind or "repeated failures"))
        self.kind = kind


class ProviderRateLimited(resilience.UserFacingError):
    """The model provider refused a call with its own rate limit (HTTP 429).

    `daily` is True for a per-day quota (retrying today is pointless); otherwise
    it is a short per-minute limit. The message is safe to show to users: it
    never includes the provider's response body, which carries the account's
    organisation id."""

    def __init__(self, message: str, daily: bool = False, retry_after: float | None = None):
        super().__init__(message)
        self.daily = daily
        self.retry_after = retry_after


_usage_lock = threading.Lock()
_usage_path = os.environ.get(
    "LLM_USAGE_PATH",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "llm_usage.json"),
)
# calls: every model call counted against the daily cap, whichever provider answered it.
# fallbackCalls / fallbackFailures: how many of today's calls the backup provider answered / failed to answer.
# models: how many were sent to each model.
_usage = {"day": "", "calls": 0, "fallbackCalls": 0, "fallbackFailures": 0, "models": {}}


CAP_REACHED = "The daily AI usage limit for this demo has been reached. It resets at 00:00 UTC (05:30 IST)."
MODEL_USED_UP = "This AI model has answered as many questions as it may today. It can be used again after 00:00 UTC (05:30 IST)."
_counter = None


def set_counter(counter) -> None:
    """Where the app counts its calls (api.py). None: tools run by hand, which count in a file.
        take(day, cap, before)   counts one call and returns a function that gives it back. Raises DailyLimitReached or
                                 CannotCount to refuse it. before() is what the file says was counted that day.
        take_model(day, model, cap, before)     counts one call to a model; False when it has none left (cap 0: no limit)
        give_back_model(day, model)     the model turned it down
        models(day)              {model: calls}
        note_backup(day, answered)      the backup provider was asked
        read(day)                {"calls", "fallbackCalls", "fallbackFailures"} of all users"""
    global _counter
    _counter = counter


def _daily_limit() -> int:
    try:
        return max(0, int(os.environ.get("LLM_DAILY_CALL_LIMIT", "400")))
    except ValueError:
        return 400


def daily_cap() -> int:
    """The AI calls of all users together for one day; 0 is no cap."""
    return _daily_limit()


def model_cap() -> int:
    """The calls to one main model for one day; 0 is no limit."""
    try:
        return max(0, int(os.environ.get("LLM_MODEL_DAILY_LIMIT", "90")))
    except ValueError:
        return 90


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _read_file() -> dict:
    """What the file says, or {} when it is missing or unreadable: then counting starts from zero."""
    try:
        with open(_usage_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("calls"), int):
            models = data.get("models") if isinstance(data.get("models"), dict) else {}
            return {"day": str(data.get("day", "")), "models": {str(m): n for m, n in models.items() if isinstance(n, int) and n >= 0},
                    **{k: max(int(data.get(k) or 0), 0) for k in ("calls", "fallbackCalls", "fallbackFailures")}}
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _load_usage() -> None:
    _usage.update(_read_file())


def _save_usage() -> None:
    try:
        os.makedirs(os.path.dirname(_usage_path), exist_ok=True)
        tmp = _usage_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_usage, f)
        os.replace(tmp, _usage_path)
    except OSError:
        pass  # counting still works in memory if the disk is read-only


class _Place:
    """One counted call: its day, and how to give it back (None: it is counted in the file)."""

    def __init__(self, day: str, give_back):
        self.day, self.give_back = day, give_back


def _new_day() -> str:
    """Today, with the counts of an earlier day put away. Called with _usage_lock held."""
    if not _usage["day"]:
        _load_usage()
    today = _today()
    if _usage["day"] != today:
        _usage.update(day=today, calls=0, fallbackCalls=0, fallbackFailures=0, models={})
    return today


def _of_today() -> dict:
    found = _read_file()
    return found if found.get("day") == _today() else {}


def _take_model(model: str, cap: int) -> str | None:
    """Counts one call that is about to be sent to this model. Returns the day it is counted on, or None when it has none left."""
    if _counter is not None:
        day = _today()
        return day if _counter.take_model(day, model, cap, lambda: _of_today().get("models", {}).get(model, 0)) else None
    with _usage_lock:
        day = _new_day()
        if cap and _usage["models"].get(model, 0) >= cap:
            return None
        _usage["models"][model] = _usage["models"].get(model, 0) + 1
        _save_usage()
        return day


def _turned_down(day: str, model: str) -> None:
    """The model refused it without answering: it does not count. For the day it was counted on, which may be yesterday by now."""
    if _counter is not None:
        try:
            _counter.give_back_model(day, model)
        except Exception as e:  # noqa: BLE001 - one call of today is lost; the request goes on
            print(f"[llm] a call of a model could not be given back: {type(e).__name__}", flush=True)
        return
    with _usage_lock:
        if _usage["day"] == day and _usage["models"].get(model, 0) > 0:
            _usage["models"][model] -= 1
            _save_usage()


def _models_today() -> dict[str, int]:
    if _counter is not None:
        return _counter.models(_today())
    with _usage_lock:
        if not _usage["day"]:
            _load_usage()
        return dict(_usage["models"]) if _usage["day"] == _today() else {}


def calls_left(slot: str) -> int | None:
    """How many calls the main model for "chat" or "code" has left today. None: no limit."""
    cap = model_cap()
    return max(cap - _models_today().get(_CHAT_MODEL if slot == "chat" else _CODE_MODEL, 0), 0) if cap else None


def _reserve_call() -> _Place:
    """Counts one model call: against the user's own limit first, then against the cap for everybody. Or refuses it."""
    if _counter is None:
        return _Place(_reserve_in_file(), None)
    day = _today()
    return _Place(day, _counter.take(day, _daily_limit(), _of_today))


def _reserve_in_file() -> str:
    """The cap alone, for tools run by hand. Returns the day the call is counted on."""
    limit = _daily_limit()
    with _usage_lock:
        today = _new_day()
        if limit and _usage["calls"] >= limit:
            raise DailyLimitReached(CAP_REACHED)
        _usage["calls"] += 1
        _save_usage()
        return today


def _refund_call(place: _Place) -> None:
    """Gives back a reservation when the provider rejected the call outright
    (nothing was spent, so it must not eat the daily budget). A call counted
    before midnight is never taken off the new day's count."""
    if place.give_back:
        try:
            place.give_back()
        except Exception as e:  # noqa: BLE001 - one call of today is lost; the request goes on
            print(f"[llm] a call could not be given back: {type(e).__name__}", flush=True)
        return
    with _usage_lock:
        if _usage["day"] == place.day and _usage["calls"] > 0:
            _usage["calls"] -= 1
            _save_usage()


def _count_fallback(answered: bool) -> None:
    """Counts one backup-provider call for /admin/stats: answered, or failed."""
    if _counter is not None:
        try:
            _counter.note_backup(_today(), answered)
        except Exception as e:  # noqa: BLE001 - a figure for the administrator must not cost the user the answer
            print(f"[llm] a call of the backup could not be noted: {type(e).__name__}", flush=True)
        return
    with _usage_lock:
        if _usage["day"] == _today():
            key = "fallbackCalls" if answered else "fallbackFailures"
            _usage[key] = int(_usage.get(key, 0)) + 1
            _save_usage()


def usage_stats() -> dict:
    """For /admin/stats. `calls` is every counted call (both providers); `fallbackCalls` is how many of
    them the backup provider answered, `fallbackFailures` how many times it was tried and failed."""
    if _counter is not None:
        now = _counter.read(_today())
    else:
        with _usage_lock:
            if not _usage["day"]:
                _load_usage()
            now = dict(_usage) if _usage["day"] == _today() else {}
    calls, fb, fb_failed = (now.get(k, 0) for k in ("calls", "fallbackCalls", "fallbackFailures"))
    limit = _daily_limit()
    return {"day": _today(), "calls": calls, "limit": limit or None,
            "remaining": (limit - calls) if limit else None,
            "fallbackCalls": fb, "fallbackFailures": fb_failed, "models": _models_today(), "modelLimit": model_cap() or None}


# ── Provider rate limits (HTTP 429) ───────────────────────────────────────────
# Short limits (per-minute tokens/requests) clear in seconds: wait and retry.
# Long ones (the per-day token quota) will not clear while a user waits: fail
# fast with a readable message instead of a raw provider error.

_MAX_RETRY_WAIT_S = 20.0
_MAX_RATE_RETRIES = 2
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)(?![a-z])")


def _is_rate_limit(exc: Exception) -> bool:
    if getattr(exc, "status_code", None) == 429:
        return True
    text = str(exc).lower()
    return "error code: 429" in text or "rate limit reached" in text or "rate_limit_exceeded" in text


def _retry_after_seconds(exc: Exception) -> float | None:
    """Seconds the provider asks us to wait: the Retry-After header, else its
    'Please try again in 1m23.4s' text. None when neither is present."""
    try:
        header = exc.response.headers.get("retry-after")  # type: ignore[attr-defined]
        if header:
            return float(header)
    except Exception:
        pass
    m = re.search(r"try again in ([0-9hms. ]+)", str(exc), re.IGNORECASE)
    if not m:
        return None
    units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    found = _DURATION_RE.findall(m.group(1))
    return sum(float(num) * units[unit] for num, unit in found) if found else None


def _human_wait(seconds: float) -> str:
    if seconds >= 3600:
        return f"about {math.ceil(seconds / 3600)} hour(s)"
    if seconds >= 120:
        return f"about {math.ceil(seconds / 60)} minutes"
    return f"about {math.ceil(seconds)} seconds"


def _rate_limit_message(daily: bool, wait: float | None) -> str:
    if daily and (wait is None or wait > 120):
        return ("The AI provider's daily usage quota has been used up, so this can't be "
                "answered right now. The quota refills over the day - please try again later.")
    if wait:
        return f"The AI provider is rate-limiting requests. Please try again in {_human_wait(wait)}."
    return "The AI provider is rate-limiting requests. Please try again shortly."


_URL_RE = re.compile(r"https?://\S+")
_ERROR_BODY_RE = re.compile(r"Error code:\s*(\d{3})\s*-\s*[\{\[].*", re.DOTALL)


def scrub_provider_text(text: object) -> str:
    """Text safe to show a user: no URLs and no provider response body (which can carry an organisation id).
    The full technical detail is printed to the server log, never returned."""
    s = _ERROR_BODY_RE.sub(lambda m: f"HTTP {m.group(1)}", str(text))
    s = re.sub(r"\bfor url:?\s*", "", s)
    return _URL_RE.sub("", s).strip()


def _limit_kind(text: str) -> str:
    """"quota" (used up for the day) or "rate" (wait a little). Gemini's free tier says "You exceeded your current
    quota" for both, so the word alone proves nothing: the limit it names decides (GenerateRequestsPerDay... or
    ...PerMinute...), then whether it asks for a short wait."""
    if re.search(r"per ?day", text):
        return "quota"
    if re.search(r"per ?minute|retrydelay|retry in \d", text):
        return "rate"
    return "quota" if "quota" in text else "rate"


def _failure_kind(exc: BaseException) -> str:
    """Which real cause a provider error stands for: quota, rate, busy, timeout, network, auth, rejected,
    skipped or other. Decided from the exception type and status code, never from user-visible wording."""
    if isinstance(exc, ProviderRateLimited):
        return "quota" if exc.daily else "rate"
    if isinstance(exc, _Skipped):
        return exc.kind or "skipped"
    text = str(exc).lower()
    if "is not set" in text:
        return "auth"
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None) or getattr(exc, "status_code", None)
    if status == 429:
        return _limit_kind(text + " " + str(getattr(resp, "text", "")).lower())
    if status in (500, 502, 503, 504, 529):
        return "busy"
    if status in (401, 403):
        return "auth"
    if status in (400, 404, 422):
        return "rejected"
    name = type(exc).__name__.lower()
    if "timeout" in name or "timed out" in text or "timeout" in text:
        return "timeout"
    if "connection" in name or "connect" in text:
        return "network"
    return "other"


_FAILURE_PHRASE = {
    "quota": "has used up its daily quota",
    "rate": "is rate-limiting requests",
    "busy": "is busy or temporarily unavailable",
    "timeout": "took too long to respond",
    "network": "could not be reached",
    "auth": "is not set up correctly",
    "rejected": "could not process this request",
    "skipped": "was skipped because it kept failing",
    "other": "ran into an error",
}


def _when_again(*errors: BaseException) -> str:
    """A daily quota does not come back within a minute, so a minute is not promised when one is used up."""
    return "later" if any(_failure_kind(e) == "quota" for e in errors) else "in a minute"


def _main_failed_message(error: BaseException) -> str:
    """The same sentence when no backup provider is set up."""
    return ("The AI service could not answer right now: the model "
            f"{_FAILURE_PHRASE[_failure_kind(error)]}. Please try again {_when_again(error)}.")


def _both_failed_message(primary_error: BaseException, fallback_error: BaseException) -> str:
    """One short plain sentence that names the real cause for each provider. Groq's quota wording is used
    only for Groq; the backup provider's own failure is described as its own."""
    return ("The AI service could not answer right now: the main model "
            f"{_FAILURE_PHRASE[_failure_kind(primary_error)]}, and the backup model "
            f"{_FAILURE_PHRASE[_failure_kind(fallback_error)]}. Please try again {_when_again(primary_error, fallback_error)}.")


def _call_primary(prompt: str, temperature: float, model: str, max_tokens: int) -> str:
    """The primary provider with bounded retry on short 429s. Any other error
    is re-raised untouched; a 429 that will not clear soon becomes
    ProviderRateLimited."""
    attempt = 0
    while True:
        try:
            return _call_groq(prompt, temperature, model, max_tokens)
        except Exception as exc:
            if not _is_rate_limit(exc):
                raise
            wait = _retry_after_seconds(exc)
            if (wait is not None and wait <= _MAX_RETRY_WAIT_S and attempt < _MAX_RATE_RETRIES
                    and wait + 0.5 < resilience.remaining()):   # never sleep past the request's deadline
                attempt += 1
                print(f"[llm] rate limited on {model}; waiting {wait:.1f}s "
                      f"(retry {attempt}/{_MAX_RATE_RETRIES})", flush=True)
                time.sleep(wait + 0.5)
                continue
            daily = bool(re.search(r"per day|\(tpd\)|\(rpd\)", str(exc).lower()))
            print(f"[llm] rate limit on {model}, giving up (daily={daily}, retry_after={wait}): "
                  f"{str(exc)[:300]}", flush=True)
            _tls.last_rate_limit = {"retry_after": wait, "daily": daily}
            raise ProviderRateLimited(_rate_limit_message(daily, wait), daily=daily, retry_after=wait) from exc


def _count_or_refund(place: _Place, model: str, cap: int, breaker) -> str | None:
    """_take_model. When it cannot be counted, nothing is sent and the user's own count is given back. Without a call nothing was
    learned about the provider, so a trial that the breaker allowed is free for the next one."""
    counted_on = None
    try:
        counted_on = _take_model(model, cap)
        return counted_on
    except BaseException:
        _refund_call(place)
        raise
    finally:
        if counted_on is None:
            breaker.release_trial()


def _call(prompt: str, temperature: float, model: str, max_tokens: int = 2048) -> str:
    """Primary call, then the optional fallback provider. Raises only if
    every configured provider failed — callers handle that."""
    resilience.check_deadline()          # an expired request starts no new model call
    declared = prompt
    prompt, policy = gate.passed(declared)       # what may be sent, and to whom. Raises when it may not
    backup = policy.backup and fallback_configured()
    place = _reserve_call()              # kept when the backup takes over: one question to the models is one call
    rejected = False                     # whether the main provider turned it down without spending anything
    slot = "chat" if model == _CHAT_MODEL else "code"
    primary = resilience.breaker("primary")
    primary_error: Exception
    if not primary.allow():
        # The primary has failed repeatedly: do not spend this request's time on it.
        if not backup:
            _refund_call(place)
            raise resilience.ProviderUnavailable(
                "The AI provider is temporarily unavailable. Please try again in "
                f"{_human_wait(max(primary.retry_in(), 1))}.")
        primary_error = _Skipped(primary.reason)
    elif (counted_on := _count_or_refund(place, model, model_cap(), primary)) is None:
        if not backup:
            _refund_call(place)
            raise DailyLimitReached(MODEL_USED_UP)
        primary_error = _Skipped("quota")
    else:
        # A call squeezed by an almost-spent deadline says nothing about the provider's health.
        squeezed = resilience.call_timeout(90) < 15
        gate.note(declared, "main")
        try:
            text = _call_primary(prompt, temperature, model, max_tokens)
            primary.record_success()
            return text
        except resilience.DeadlineExceeded:
            raise
        except Exception as e:
            primary_error = e
            if isinstance(e, ProviderRateLimited):
                rejected = True
                _turned_down(counted_on, model)
                primary.record_failure(cooldown=max(e.retry_after or 900.0, 60.0) if e.daily else None,
                                       reason=_failure_kind(e))
            elif squeezed:
                primary.release_trial()   # neither a success nor a failure
            else:
                primary.record_failure(reason=_failure_kind(e))
            if not backup:
                if rejected:
                    _refund_call(place)
                raise
    print(f"[llm] primary ({model}) failed: {primary_error} — trying fallback provider", flush=True)
    try:
        resilience.check_deadline()
    except resilience.DeadlineExceeded:
        if rejected:
            _refund_call(place)
        raise
    secondary = resilience.breaker("fallback")
    if not secondary.allow():
        _refund_call(place)
        skipped = _Skipped(secondary.reason)
        print(f"[llm] both providers unavailable: primary: {scrub_provider_text(primary_error)}; fallback: skipped (circuit open)",
              flush=True)
        raise ProvidersFailed(_both_failed_message(primary_error, skipped))
    _count_or_refund(place, (_fallback_config(slot) or ("", "", "backup"))[2], 0, secondary)
    gate.note(declared, "backup")
    try:
        text = _call_fallback(prompt, temperature, slot, max_tokens)
    except resilience.DeadlineExceeded:
        _refund_call(place)
        raise
    except Exception as fallback_error:
        secondary.record_failure(reason=_failure_kind(fallback_error))
        _refund_call(place)    # nothing was answered, so nothing is spent
        _count_fallback(answered=False)
        print(f"[llm] both providers failed: primary: {scrub_provider_text(primary_error)}; "
              f"fallback: {type(fallback_error).__name__}: {scrub_provider_text(fallback_error)}", flush=True)
        raise ProvidersFailed(_both_failed_message(primary_error, fallback_error)) from fallback_error
    secondary.record_success()
    _count_fallback(answered=True)
    resilience.note_fallback_used()
    return text


# ── Code-generation cache (replaces st.cache_data) ────────────────────────────

_CACHE_TTL_SECONDS = 3600
_CACHE_MAX_ENTRIES = 512
_cache: "OrderedDict[tuple[str, str], tuple[float, str]]" = OrderedDict()       # (user, hash of the call): the answer
_cache_lock = threading.Lock()


def _cache_key(model: str, prompt: str, temperature: float, session_id: str, max_tokens: int = 2048) -> str:
    h = hashlib.sha256()
    for part in (model, f"{temperature:.3f}", session_id, str(max_tokens), prompt):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def forget(session_id: str) -> None:
    """Drops the kept answers of this user."""
    with _cache_lock:
        for key in [k for k in _cache if k[0] == session_id]:
            del _cache[key]


def cached_llm_call(model: str, prompt_text: str, temperature: float, session_id: str = "",
                    max_tokens: int = 2048) -> str:
    """Identical (model, prompt, temperature, session_id) returns the cached
    answer for up to an hour. session_id is part of the key so two users
    asking the same question on identically-shaped data never receive each
    other's generated code. Set CACHE_ENABLED=0 to bypass."""
    if os.environ.get("CACHE_ENABLED", "1") == "0" or not session_id:      # no user: nothing is shared
        return _call(prompt_text, temperature, model, max_tokens)
    key = session_id, _cache_key(model, prompt_text, temperature, session_id, max_tokens)
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL_SECONDS:
            _cache.move_to_end(key)
            gate.allowed(prompt_text)           # nothing is sent, but what is not allowed is not answered either
            return hit[1]
    _tls.truncated = False
    text = _call(prompt_text, temperature, model, max_tokens)
    if last_call_truncated():
        return text  # never cache an answer that was cut off
    with _cache_lock:
        _cache[key] = (now, text)
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX_ENTRIES:
            _cache.popitem(last=False)
    return text


def _plain_failure(e: Exception) -> ProvidersFailed:
    """What the caller gets when the only provider failed: the detail goes to the log, a plain sentence to the user."""
    print(f"[llm] call failed: {type(e).__name__}: {scrub_provider_text(e)}", flush=True)
    return ProvidersFailed(_main_failed_message(e))


def llm_code_call(prompt_text: str, temperature: float = 0.1, session_id: str = "",
                  max_tokens: int = 2048) -> str:
    """Code generation (analysis, cleaning, retry). Cached per session."""
    try:
        return cached_llm_call(_CODE_MODEL, prompt_text, temperature, session_id, max_tokens)
    except resilience.UserFacingError:
        raise   # already a clear, user-safe message
    except Exception as e:
        raise _plain_failure(e) from e


def llm_chat_call(prompt_text: str, temperature: float = 0.3, max_tokens: int = 4096) -> str:
    """Natural-language work (insights, explanations, RAG answers). Never cached."""
    try:
        return _call(prompt_text, temperature, _CHAT_MODEL, max_tokens=max_tokens)
    except resilience.UserFacingError:
        raise
    except Exception as e:
        raise _plain_failure(e) from e


def llm_with_fallback(prompt_text: str, temperature: float = 0.1,
                      primary: str = "openai/gpt-oss-20b", session_id: str = "",
                      max_tokens: int = 2048) -> str:
    """The code-model call every pipeline uses (cached per session; the fallback provider,
    circuit breaker and request deadline all apply inside llm_code_call). `primary` is kept
    for older callers and ignored.

    Tests and the eval gate replace this by assigning to the module attribute of the module
    that calls it: analysis code calls it through analysis.query_engine, the cleaning agent
    through llm.llm_provider."""
    return llm_code_call(prompt_text, temperature, session_id=session_id, max_tokens=max_tokens)


def llm_uncached_code_call(prompt_text: str, temperature: float = 0.0, max_tokens: int = 2048) -> str:
    """One-shot code calls that must NOT be cached (cleaning retry, error retry)."""
    try:
        return _call(prompt_text, temperature, _CODE_MODEL, max_tokens)
    except resilience.UserFacingError:
        raise
    except Exception as e:
        raise _plain_failure(e) from e


def _clear_code_cache() -> None:
    with _cache_lock:
        _cache.clear()


# Same call shape st.cache_data exposed, so existing callers/tests that do
# cached_llm_call.clear() keep working.
cached_llm_call.clear = _clear_code_cache  # type: ignore[attr-defined]
