"""
secret_text.py - takes secrets out of text before it is saved for good.

People paste things into a question box that do not belong there, and a model can repeat them. An answer is shown once; saved,
it stays. So keys, tokens, passwords and the server's own secrets are replaced by a mark before an answer is written to the
database. Only shapes that are clearly secrets are touched: a wrong hit would change a saved answer.

    without_secrets(text) -> str      works on JSON text too: a mark never breaks a string
"""
from __future__ import annotations

import os
import re

MARK = "[hidden]"
_SHAPES = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    r"\b(?:gsk|sk|pk|rk)[-_][A-Za-z0-9_\-]{16,}",                          # Groq, OpenAI, Stripe and others
    r"\bAIza[A-Za-z0-9_\-]{30,}",                                           # Google API key
    r"\b(?:ya29\.|1//)[A-Za-z0-9_\-.]{20,}",                                # Google access and refresh tokens
    r"\bGOCSPX-[A-Za-z0-9_\-]{10,}",                                        # Google client secret
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})",
    r"\bast_out_[A-Za-z0-9_\-]{16,}",                                         # an access token of this app
    r"\bAKIA[A-Z0-9]{16}\b",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*",        # a signed token
    r"(?i:\bbearer\s+[A-Za-z0-9_\-.=+/]{16,})",
]
_ANY = re.compile("|".join(f"(?:{s})" for s in _SHAPES), re.S)
_LOGIN = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]{1,20}://[^\s:/@\"'\\]{1,100}:)[^\s@\"'\\]{1,200}@")      # postgres://user:password@host
_NAMED = re.compile(r"(?i)\b(pass(?:word|wd|phrase)?|pwd|secret|api[ _-]?key|access[ _-]?token|client[ _-]?secret)(\s*(?:=|:(?!//)|\bis\b)\s*)(?:\\?[\"'])?"
                    r"(?=[^\s\"'\\,;]*[0-9!@#$%^&*])[^\s\"'\\,;]{6,200}")
_OWN = re.compile(r"(?i)(secret|password|api_key|apikey|token|database_url)$")
_MIN_OWN = 12


def _own_secrets() -> list[str]:
    """The values this server was started with, whatever they look like. Never logged, only looked for."""
    return sorted({v for k, v in os.environ.items() if _OWN.search(k) and len(v) >= _MIN_OWN}, key=len, reverse=True)


def without_secrets(text: str) -> str:
    for value in _own_secrets():
        text = text.replace(value, MARK)
    text = _ANY.sub(MARK, text)
    text = _LOGIN.sub(lambda m: m[1] + MARK + "@", text)
    return _NAMED.sub(lambda m: m[1] + m[2] + MARK, text)
