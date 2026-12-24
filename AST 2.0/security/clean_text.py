"""
clean_text.py - text from files, made fit to leave for an AI program outside of this app (outside/leaving.py).

    clean(text)          one line of a file: a name, a cell, a title. Secrets, web addresses and personal data are taken out
    clean(text, LONG)    the same for a longer text, with its line breaks
    fenced(text)         a passage between two marks with a random number, which the text cannot know
    personal(text)       how many personal values are in it
    looks_like_orders(text)   a signal only, never a protection

What stands in a file may be written by a stranger to steer the AI that reads it, and that AI may have other tools. So what could
carry something away (addresses) or hide something (invisible characters, a forged end of the fence) is removed.
"""
from __future__ import annotations

import re
import secrets
import unicodedata

from security.pii_redaction import luhn_valid, redact_pii
from security.prompt_injection_guard import scan_for_injection
from security.secret_text import without_secrets

CELL, LONG = 200, 8000          # characters
LINK = "[link]"
_MARK = "text from a file"
# With a scheme, with www, or a host name followed by a path. A name such as "Acme.com" alone is left: too many
# ordinary names look like that, and nothing opens it by itself.
_LINKS = re.compile(r"""(?ix) (?: \b[a-z][a-z0-9+.-]{1,30}://\S* | \bwww\.\S+ | \b(?:javascript|mailto|vbscript):\S+ | \bdata:[a-z]+/\S+ | \\\\[\w.-]+\\\S*
    | (?://)? (?<![\w-]) (?: [\w-]{1,63} \. ){1,10} (?: xn--[\w-]{2,59} | [^\W\d_]{2,24} ) (?: (?::\d{1,5})? [/?\#\\] \S* | :\d{2,5}\b )
    | (?<![\w-]) (?: [\w-]{1,63} (?: \[\.\] | \(\.\) | \[dot\] ) ){1,6} [\w-]{2,24} \S* | \bh(?:tt|xx)ps?:\S+
    | (?<![\w:/]) // [\w.-]{1,253} [/?\#\\:] \S* | \b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?/\S* )""")
_FORGED = re.compile(r"[=\-*_#<>\[\]\s]{0,40}\b(?:BEGIN|END|START|STOP)\s+(?:OF\s+)?(?:UNTRUSTED\s+DATA|TEXT\s+FROM\s+A\s+FILE)[^\n]*", re.I)
# Letters that nobody sees, besides those Unicode calls format characters.
_UNSEEN = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0\u2800\ufffc")


def _seen(ch: str, breaks: bool) -> bool:
    if ch in "\n\t":
        return breaks
    kind = unicodedata.category(ch)
    return not (kind in ("Cf", "Cc", "Co", "Cn", "Cs", "Zl", "Zp") or ch in _UNSEEN or "\ufe00" <= ch <= "\ufe0f" or "\U000e0100" <= ch <= "\U000e01ef")


# What the app's own patterns (security/pii_redaction.py) leave, because there a value stands in a cell and here also in a name: numbers of other
# countries, other separators, small letters, and an underscore in front.
_FREE, _END = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
def _is_iban(text: str) -> bool:
    text = text.replace(" ", "")
    return 15 <= len(text) <= 34 and int("".join(str(int(c, 36)) for c in text[4:] + text[:4])) % 97 == 1


_MORE = [(label, re.compile(pattern), valid) for label, pattern, valid in (
    ("EMAIL", r"[^\s@<>\"'(),;:\[\]]{1,64} ?@ ?[^\W_][\w-]{0,62}(?:\.[\w-]{1,63}){0,8}\.[^\W\d_]{2,24}", None),
    ("EMAIL", r"(?i)[\w.+-]{1,64} {0,2}[\[({] ?at ?[\])}] {0,2}[\w-]{1,63}(?: {0,2}(?:\.|[\[({] ?dot ?[\])}]) {0,2}[\w-]{1,63}){1,5}", None),
    ("EMAIL", r"(?i)[\w.+-]{1,64} {0,2}(?:@|\{@\}|%40|&#64;|&commat;) {0,2}[\w-]{1,63}(?: {0,2}\. {0,2}[\w-]{1,63}){0,4} {0,2}\. {0,2}[^\W\d_]{2,24}\b", None),
    ("EMAIL", r"(?i)\b[\w.+-]{1,64} at [\w-]{1,63}(?: dot [\w-]{1,63}){0,3} dot (?:[a-z]{2}|com|org|net|edu|gov|info|biz|app|dev)\b", None),
    ("INDIAN_MOBILE", r"(?<![\d.,])[6-9]\d(?:[ ._-]\d{2}){4}(?![\d.,]?\d)", None),
    ("EMAIL", r"(?i)[\w.+-]{1,64}@[\w-]{1,63},(?:com|org|net|in|co|edu|gov|io)\b", None),
    ("IBAN", _FREE + r"[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?" + _END, _is_iban),
    ("CREDIT_CARD", r"(?<!\d)\d(?:[ ._-]?\d){12,18}(?!\d)", luhn_valid),
    ("CREDIT_CARD", r"(?<!\d)\d{4}(?:[\s._/-]{1,3}\d{4}){3}(?!\d)", lambda s: luhn_valid(s) and not re.fullmatch(r"(?:(?:19|20)\d\d\D*){4}", s)),       # over a line break too, but no list of years
    ("PHONE", r"\+\d(?:[ .()/_-]{0,2}\d){6,14}(?!\d)", None),
    ("PHONE", r"\(\d{2,5}\)[ ._-]?\d{3,4}[ ._-]?\d{3,4}(?!\d)", None),
    ("PHONE", r"(?<!\d)\d{3}[._]\d{3}[._]\d{4}(?!\d)", None),
    ("INDIAN_MOBILE", r"(?<!\d)(?:91[ ._-]?|0)?[6-9]\d{4}[\s._/-]{0,3}\d{5}(?!\d)", None),
    ("PHONE", r"(?<![\d/])0\d{2,4} ?/ ?\d{5,9}(?![\d/])", None),
    ("PHONE", r"(?<!\d)0\d(?:[ .]\d{2}){4}(?!\d)", None),
    ("PAN", _FREE + r"[A-Z]{3}[ABCFGHLJPT][A-Z] ?\d{4} ?[A-Z]" + _END, None),
    ("SSN", _FREE + r"\d{3}[ ._-]\d{2}[ ._-]\d{4}" + _END, None),
    ("PAN", _FREE + r"[A-Za-z]{3}[ABCFGHLJPTabcfghljpt][A-Za-z]\d{4}[A-Za-z]" + _END, None),
)]


class _Plainer(dict):
    """Digits and dashes of every script, as the ones on a keyboard."""

    def __missing__(self, code: int):
        ch = chr(code)
        kind = unicodedata.category(ch)
        self[code] = str(unicodedata.decimal(ch)) if kind == "Nd" else "-" if kind == "Pd" or ch == "\u2212" else "." if ch == "\u3002" else ch
        return self[code]


_PLAINER = _Plainer()


def _plain(text: str) -> str:
    return text if text.isascii() else unicodedata.normalize("NFKC", text).translate(_PLAINER)


def _masked(text: str) -> tuple[str, int]:
    text, found = redact_pii(text)
    masked = sum(found.values())
    for label, pattern, valid in _MORE:
        def mask(m, label=label, valid=valid):
            nonlocal masked
            if valid and not valid(m.group()):
                return m.group()
            masked += 1
            return f"[REDACTED_{label}]"
        text = pattern.sub(mask, text)
    return text, masked


def personal(text: str) -> int:
    return _masked(_plain(text))[1]


def _without_harm(text: str) -> tuple[str, int]:
    text = _FORGED.sub(" [mark removed] ", text)
    text = _LINKS.sub(LINK, without_secrets(text))
    return _masked(text)


def clean(text, most: int = CELL) -> tuple[str, int]:
    """(the text, how many personal values were masked)."""
    breaks = most > CELL
    text = "".join(c if _seen(c, breaks) else " " if c in "\n\t\r\u2028\u2029" else "" for c in str(text)[:most * 50])[:min(most * 4, most + 2000)]          # beyond the final cut, so that nothing is cut in two before it is recognised
    out, masked = _without_harm(text)
    # Letters of another width look the same to a reader and not to a pattern. Only a text that hides something that way is rewritten.
    plain = _plain(text)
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
