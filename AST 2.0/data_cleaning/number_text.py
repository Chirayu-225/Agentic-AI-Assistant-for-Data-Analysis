"""
number_text.py - reads numbers written as text, and says so when a column can be read in two ways.

One cell is taken apart into a sign, a currency, a percent sign, a word such as "lakh", and a body of digits and separators. The
body has at most two readings: with the full stop as decimal sign, or with the comma. A grouping counts only when its groups are
right (1,200 and 1,20,000, not 1,2 or 12,50), so a separator is never just taken out.

    read_cell(text)          a Cell, or None when the text is not one number. Values are exact (Decimal)
    read_column(texts)       which decimal sign explains every number of the column: "." or ",", or a question and its reason
    looks_like_codes(texts)  whether digits are a code and not a quantity: 00123, 1E5, 16 digits or more

Standard library only.
"""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Iterable, NamedTuple, Optional

# Signs that name one currency. "$" alone says only "dollar": it is not USD, and is never joined with A$ or S$.
_SIGNS = {"US$": "USD", "A$": "AUD", "AU$": "AUD", "C$": "CAD", "CA$": "CAD", "S$": "SGD", "HK$": "HKD", "NZ$": "NZD", "R$": "BRL",
          "NT$": "TWD", "$": "$", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "¥", "₩": "KRW", "₺": "TRY", "₽": "RUB", "₦": "NGN", "฿": "THB",
          "₫": "VND", "₱": "PHP", "₪": "ILS", "RS.": "INR", "RS": "INR"}
_CODES = frozenset("""AED ARS AUD BDT BGN BHD BRL CAD CHF CLP CNY COP CZK DKK EGP EUR GBP GHS HKD HRK HUF IDR ILS INR ISK JOD JPY KES KRW KWD
KZT LKR MAD MXN MYR NGN NOK NPR NZD OMR PEN PHP PKR PLN QAR RON RSD RUB SAR SEK SGD THB TND TRY TWD TZS UAH UGX USD UYU VND XAF XOF ZAR""".split())
_MARK = "|".join(re.escape(s) for s in sorted(_SIGNS, key=len, reverse=True)) + r"|[A-Z]{3}(?![A-Za-z])"
_FRONT = re.compile(rf"^({_MARK})\s*", re.I)
_BACK = re.compile(rf"\s*(?<![A-Za-z])({_MARK})$", re.I)
SCALES = {"thousand": 10 ** 3, "lakh": 10 ** 5, "lakhs": 10 ** 5, "lac": 10 ** 5, "lacs": 10 ** 5, "crore": 10 ** 7, "crores": 10 ** 7,
          "million": 10 ** 6, "millions": 10 ** 6, "mn": 10 ** 6, "billion": 10 ** 9, "billions": 10 ** 9, "bn": 10 ** 9}
_SCALE = re.compile(r"\s*(?<![A-Za-z])(" + "|".join(sorted(SCALES, key=len, reverse=True)) + r")\.?$", re.I)
_SPACES = "\u00a0\u202f\u2009"


def _body(decimal: str, groups: str):
    g = f"[{groups}]"
    whole = rf"[1-9]\d{{0,2}}(?:({g})\d{{3}})(?:\1\d{{3}})*|[1-9]\d?(?:({g})\d{{2}})(?:\2\d{{2}})*\2\d{{3}}|\d+"
    return re.compile(rf"(?:{whole})(?:{re.escape(decimal)}\d+)?|{re.escape(decimal)}\d+", re.A)


_POINT, _COMMA = _body(".", ",' "), _body(",", ".' ")
_CODE = re.compile(r"0\d[\d.,]*|\d{16,}", re.A)          # 0101.21 is a heading of a customs list, not a hundred and one
_PHONE = re.compile(r"\+\d{1,3}[ \u00a0]\d[\d \u00a0]*", re.A)
_PLAIN = re.compile(r"-?\d{1,15}(?:\.(?:\d\d?|\d{4,15}))?", re.A)          # not 1.200, which can be read in two ways
_EXPONENT = re.compile(r"\d+[eE]\d+", re.A)
_SCIENTIFIC = re.compile(r"\d+\.\d+[eE][+-]?\d{1,2}", re.A)          # 1.5E5. Without the point, 1E5 is more often a code


class Cell(NamedTuple):
    body: str
    negative: bool
    currency: str               # "" when none is written
    percent: bool
    scale: int
    point: Optional[Decimal]    # the value when "." is the decimal sign, or None when the body cannot be read so
    comma: Optional[Decimal]    # ... and when "," is

    def value(self, decimal: str) -> Optional[Decimal]:
        return self.point if decimal == "." else self.comma


def _number(body: str, decimal: str) -> Optional[Decimal]:
    if decimal == "." and _SCIENTIFIC.fullmatch(body):
        return Decimal(body)
    if not (_POINT if decimal == "." else _COMMA).fullmatch(body):
        return None
    whole, _, rest = body.partition(decimal)
    try:
        return Decimal(re.sub(r"[^0-9]", "", whole) or "0") + (Decimal("0." + rest) if rest else 0)
    except InvalidOperation:
        return None


def _currency(mark: str) -> Optional[str]:
    mark = mark.upper()
    return _SIGNS.get(mark) or (mark if mark in _CODES else None)


def read_cell(text) -> Optional[Cell]:
    t = str(text).strip()
    if _PLAIN.fullmatch(t):                         # most numbers of a large file: the same answer, in a tenth of the time
        value, negative = Decimal(t), t[0] == "-"
        return Cell(t[negative:], negative, "", False, 1, value, value if "." not in t else None)
    for s in _SPACES:
        t = t.replace(s, " ")
    t = t.replace("\u2212", "-").replace("\u2019", "'")
    if not t or len(t) > 60 or not any("0" <= c <= "9" for c in t):
        return None
    signs, plus, currencies, percent, scale = 0, 0, [], False, 1
    for _ in range(4):                              # from the outside in: a currency, a sign, a percent sign, a word
        before = t
        if (m := _FRONT.match(t)) and (c := _currency(m.group(1))):
            currencies.append(c)
            t = t[m.end():]
        elif (m := _BACK.search(t)) and (c := _currency(m.group(1))):
            currencies.append(c)
            t = t[:m.start()]
        elif t[:1] == "(" and t[-1:] == ")":
            signs, t = signs + 1, t[1:-1].strip()
        elif t[:1] in "+-" and t[:1]:
            signs, plus = signs + (t[0] == "-"), plus + (t[0] == "+")
            if t[1:2] in ("+", "-"):
                return None
            t = t[1:].lstrip()
        elif t.endswith("-"):
            signs, t = signs + 1, t[:-1].rstrip()
        elif t.endswith("%") and not percent:
            percent, t = True, t[:-1].rstrip()
        elif scale == 1 and (m := _SCALE.search(t)):
            scale, t = SCALES[m.group(1).lower()], t[:m.start()]
        if t == before:
            break
    if signs + plus > 1 or len(set(currencies)) > 1:
        return None
    point, comma = _number(t, "."), _number(t, ",")
    if point is None and comma is None:
        return None
    factor = Decimal(-scale if signs else scale)
    return Cell(t, bool(signs), currencies[0] if currencies else "", percent, scale,
                None if point is None else point * factor, None if comma is None else comma * factor)


class Column(NamedTuple):
    decimal: Optional[str]          # "." or ",", or None: a person has to say it
    question: str                   # "" | "decimal" (1,200 or 1.2) | "list" (1,2 may be two numbers) | "mixed" (12.5 beside 12,5)
    cells: dict                     # text -> Cell, for the texts that are numbers
    currencies: Counter             # over the texts given, "" for a number without one
    note: str = ""


def read_column(texts: Iterable[str], comma_elsewhere: bool = False, known: Optional[dict] = None) -> Column:
    """`comma_elsewhere`: something else in the file speaks for a comma as decimal sign (semicolons, another column).
    `known`: {text: read_cell(text)} for all of them, when they were read before."""
    counts = texts if isinstance(texts, Counter) else Counter(map(str, texts))
    cells = {t: c for t in counts if (c := read_cell(t) if known is None else known[t]) is not None}
    currencies = Counter()
    for t, c in cells.items():
        currencies[c.currency] += counts[t]
    only_point = [c for c in cells.values() if c.comma is None]
    only_comma = [c for c in cells.values() if c.point is None]
    differ = [c for c in cells.values() if c.point is not None and c.comma is not None and c.point != c.comma]
    answer = lambda decimal, question="", note="": Column(decimal, question, cells, currencies, note)
    if only_point and only_comma:
        return answer(None, "mixed")
    if only_point:
        return answer(".")
    if only_comma:
        single = all(re.fullmatch(r"\d,\d", c.body, re.A) and not c.currency and not c.percent for c in cells.values() if "," in c.body)
        return answer(None, "list") if single else answer(",")
    if not differ:
        return answer(".")
    euro = "EUR" in currencies
    if comma_elsewhere or euro:
        return answer(None, "decimal")
    return answer(".", note="thousands" if any("," in c.body for c in differ) else "decimals")


def _too_long(t: str) -> bool:
    """-1234567890123456789 and 1,234,567,890,123,456,789: with 16 digits before the decimal sign two different ones can become one number."""
    c = read_cell(t)
    if c is None or c.scale != 1 or "e" in c.body.lower():
        return False
    return any(v is not None and abs(v) >= 10 ** 15 for v in (c.point, c.comma))


def looks_like_codes(texts: Iterable[str]) -> str:
    """Why these digits are a code, in words, or "". A single one is enough: as a number it would lose what it was."""
    exponent = plain = False
    for t in texts:
        t = str(t).strip()
        if _CODE.fullmatch(t):
            return "zeros in front" if t[0] == "0" else "16 digits or more"
        if _PHONE.fullmatch(t):
            return "a plus sign and groups, as telephone numbers have"
        if len(t) >= 16 and _too_long(t):
            return "16 digits or more"
        exponent = exponent or bool(_EXPONENT.fullmatch(t))
        plain = plain or "." in t
    return "a letter E between digits" if exponent and not plain else ""
