"""
clean_text.py - text from files, made fit to leave for an AI program outside of this app.

    clean(text)          one line of a file: a name, a cell, a title. Secrets, web addresses and personal data are taken out
    clean(text, LONG)    the same for a longer text, with its line breaks
    fenced(text)         a passage between two marks with a random number, which the text cannot know
    looks_like_orders(text)   a signal only, never a protection

What stands in a file may be written by a stranger to steer the AI that reads it, and that AI may have other tools. So what could
carry something away (addresses) or hide something (invisible characters, a forged end of the fence) is removed.
"""
from __future__ import annotations

import re
import secrets
import unicodedata

from security.pii_redaction import redact_pii
from security.prompt_injection_guard import scan_for_injection
from security.secret_text import without_secrets

CELL, LONG = 200, 8000          # characters
LINK = "[link]"
_MARK = "text from a file"
# With a scheme, with www, or a host name followed by a path. A name such as "Acme.com" alone is left: it cannot carry anything.
_LINKS = re.compile(r"""(?ix) (?: \b[a-z][a-z0-9+.-]{1,30}://\S* | \bwww\.\S+ | \b(?:javascript|mailto|vbscript):\S+ | \bdata:[a-z]+/\S+ | \\\\[\w.-]+\\\S*
    | (?://)? \b (?: [\w-]{1,63} \. )+ [^\W\d_]{2,24} (?::\d+)? [/?\#] \S* | \b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?/\S* )""")
_FORGED = re.compile(r"[=\-*_#<>\[\]\s]*\b(?:BEGIN|END|START|STOP)\s+(?:OF\s+)?(?:UNTRUSTED\s+DATA|TEXT\s+FROM\s+A\s+FILE)[^\n]*", re.I)
# Letters that nobody sees, besides those Unicode calls format characters.
_UNSEEN = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0\u2800\ufffc")


def _seen(ch: str, breaks: bool) -> bool:
    if ch in "\n\t":
        return breaks
    kind = unicodedata.category(ch)
    return not (kind in ("Cf", "Cc", "Co", "Cn", "Cs", "Zl", "Zp") or ch in _UNSEEN or "\ufe00" <= ch <= "\ufe0f" or "\U000e0100" <= ch <= "\U000e01ef")


def _without_harm(text: str) -> tuple[str, int]:
    text = _FORGED.sub(" [mark removed] ", text)
    text = _LINKS.sub(LINK, without_secrets(text))
    text, found = redact_pii(text)
    return text, sum(found.values())


def clean(text, most: int = CELL) -> tuple[str, int]:
    """(the text, how many personal values were masked)."""
    breaks = most > CELL
    text = "".join(c if _seen(c, breaks) else " " if c in "\n\t\r\u2028\u2029" else "" for c in str(text)[:most * 50])[:most * 4]          # far beyond the final cut, so that nothing is cut in two before it is recognised
    out, masked = _without_harm(text)
    # Letters of another width look the same to a reader and not to a pattern. Only a text that hides something that way is rewritten.
    plain = unicodedata.normalize("NFKC", text)
    if plain != text:
        other, more = _without_harm(plain)
        if other != plain:
            out, masked = other, more
    out = out.strip() if breaks else " ".join(out.split())
    return (out if len(out) <= most else out[:most - 1].rstrip() + "…"), masked


def fenced(text: str) -> str:
    """For a text that is clean already."""
    number = secrets.token_hex(8)
    return f"=== begin {_MARK} {number} ===\n{text}\n=== end {_MARK} {number} ==="


def looks_like_orders(text: str) -> bool:
    return bool(scan_for_injection(unicodedata.normalize("NFKC", text)))
