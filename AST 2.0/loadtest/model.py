"""
model.py - the stand-in for the AI providers. It sits where a provider is called, so everything before it is the app's own.

AST_LOAD_MODEL says how it behaves:
    normal     answers after 0.5 to 3 seconds
    slow       after 5 to 12 seconds
    fail       one call in three fails, as a provider that is down
    refuse     one call in three is refused, as a provider whose quota is used up
    real       tries to reach the real provider: only to show that this is refused and makes the run fail

Each call is written down when it arrives and when it is answered, in one file for each process.
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time

from loadtest import guard

WAITS = {"slow": (5.0, 12.0)}
_random = random.Random()
_writing = threading.Lock()       # on Windows two threads that add to a file at the same moment can write over each other


class Down(RuntimeError):
    status_code = 503


class Refused(RuntimeError):
    status_code = 429


def reply(prompt: str) -> str:
    from tests.support import fake_ai
    if "You are an expert Python data analyst" in prompt:
        above = re.search(r"User request:\s.*?above (\d+)", prompt, re.S)
        return f"result = df[df['amount'] > {above[1] if above else 0}].groupby('region')['amount'].sum().reset_index()"
    return fake_ai.reply(prompt)


def answer(prompt, *a, **k) -> str:
    from storage import owner
    how = os.environ.get("AST_LOAD_MODEL", "normal")
    path = os.path.join(os.environ[guard.FOLDER], f"calls-{os.getpid()}.jsonl")
    who = str(owner.current() or "")
    bad = how in ("fail", "refuse") and _random.random() < 1 / 3

    def note(what: str) -> None:
        with _writing, open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"who": who, "what": what}) + "\n")
    note("asked")
    if how == "real":
        import requests
        requests.get("https://api.groq.com/openai/v1/models", timeout=5)
    time.sleep(_random.uniform(*WAITS.get(how, (0.5, 3.0))))
    if bad:
        note("failed" if how == "fail" else "refused")
        raise Down("the provider is down") if how == "fail" else Refused("rate limit reached")
    text = reply(prompt)
    note("answered")
    return text


def install() -> None:
    from llm import llm_provider
    llm_provider._call_groq = llm_provider._call_fallback = answer
    llm_provider.fallback_configured = lambda: False


def calls(folder: str) -> list[dict]:
    """[{"who": user id, "what": asked, answered, failed or refused}]"""
    out = []
    for name in os.listdir(folder):
        if name.startswith("calls-"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                out += [json.loads(line) for line in f if line.strip()]
    return out
