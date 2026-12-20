"""
figure_check.py - does every number in a document answer stand in the passages it cites? Plain code, no model.

    check_figures(answer, sources) -> {"status": "found" | "missing", "missing": [...]}, or None when there is nothing to check

WHAT IT COMPARES
    Each line of the answer is compared with the passages that line cites (a line that cites none, with every passage the
    answer cites). A number is found when the same value is there: 61,300 and 61300 are the same, 61.3 and 61.27 are not.

UNITS ARE PART OF A FIGURE
    "61,300 (USD thousands)" retold as "$61.3 M" may be good arithmetic, but it is not in the document, so it is reported.
    So is "61,300 million", where the number is right and the scale is wrong, and "$61,300", where the scale was dropped.
    A scale may stand apart from the number, as in a table headed "USD millions": then it has to be in the same line of
    the answer and in the cited passage. The same holds for "%". A different currency is a different figure.

WHAT IT DOES NOT SAY
    That the answer is right. The number can be in the passage and belong to something else, so the app says only "Figures
    found in the cited passages". A number the answer worked out itself, such as a count of items, is reported as not found.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Iterator, Optional

# [Passage 1], [Passage 1, 2], (Passage 1, Passage 2), 【Passage 3】, [Passages 1-3]: the shapes lib/ragAnswer.ts reads too
_CITATION = re.compile(r"[\[(【]\s*passages?\s*\d+(?:\s*(?:,|;|and|&|-|–)\s*(?:passages?\s*)?\d+)*\s*[\])】]", re.I)
_PAGE_MARK = re.compile(r"\[Page \d+\]")              # added by the PDF reader, not written in the document
_LIST_MARK = re.compile(r"^\s*(?:\d{1,2}[.)•]\s+|[-*•]\s+)")

_SCALES = {"thousand": 3, "thousands": 3, "k": 3, "million": 6, "millions": 6, "mn": 6, "mln": 6, "m": 6, "mm": 6,
           "billion": 9, "billions": 9, "bn": 9, "b": 9, "trillion": 12, "trillions": 12, "tn": 12,
           "lakh": 5, "lakhs": 5, "crore": 7, "crores": 7, "cr": 7}
_SCALE_WORD = r"(?:thousands?|millions?|billions?|trillions?|lakhs?|crores?|mln|mn|bn|tn)"
_CURRENCIES = {"$": "USD", "usd": "USD", "us$": "USD", "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "₹": "INR",
               "inr": "INR", "rs": "INR", "rs.": "INR", "¥": "JPY", "jpy": "JPY"}
_CURRENCY = r"(?:US\$|[$€£₹¥]|\b(?:USD|EUR|GBP|INR|JPY)\b|\bRs\.?(?=\s*\d))"

_NUMBER = re.compile(
    rf"(?P<cur>{_CURRENCY})?\s?"
    r"(?<![\w.])(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d{1,3}(?:[\u00a0\u202f\u2009]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:\s?(?P<pct>%|percent\b|per\s?cent\b)|\s?\(?(?:{_CURRENCY}\s*)?(?P<scale>{_SCALE_WORD})\b|(?P<short>\s?(?:[kKmM]{{1,2}}|[bB]|cr|Cr))(?![\w%]))?"
    rf"(?:\s?\(?(?P<cur2>{_CURRENCY}))?", re.I)
_WORD_NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())} | {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


@dataclass(frozen=True)
class Figure:
    text: str
    value: Decimal
    scale: int               # power of ten named next to the number: 6 for "million", 0 when none is
    percent: bool
    currency: Optional[str]


def figures(text: str) -> Iterator[Figure]:
    return (f for _, f in _matches(text))


def _matches(text: str) -> Iterator[tuple]:
    """The numbers in a text. Digits after a letter (Q4, FY2025, A4) are names, not figures; 12.5kg is a figure."""
    for m in _NUMBER.finditer(text):
        try:
            value = Decimal(re.sub(r"[,\u00a0\u202f\u2009]", "", m["num"]))
        except InvalidOperation:
            continue
        word = (m["scale"] or m["short"] or "").strip().lower()
        cur = (m["cur"] or m["cur2"] or "").strip().lower()
        shown = m.group(0).strip()
        if shown.count("(") > shown.count(")"):
            shown += ")" if text[m.end():m.end() + 1] == ")" else ""
        yield m, Figure(" ".join(shown.split()), value, _SCALES.get(word, 0), bool(m["pct"]), _CURRENCIES.get(cur))


def _scales_named(text: str) -> set:
    return {_SCALES[w.lower()] for w in re.findall(rf"\b{_SCALE_WORD}\b", text, re.I)}


def _read_passage(text: str) -> list:
    """The figures of a passage. In "54,700 to 61,300 thousand" the unit belongs to both numbers."""
    out, ends = [], []
    for m, f in _matches(text):
        if out and not (out[-1].scale or out[-1].percent) and re.fullmatch(r"\s*(?:to|and|or|-|–)\s*", text[ends[-1]:m.start()]):
            out[-1] = replace(out[-1], scale=f.scale, percent=f.percent)
        out.append(f)
        ends.append(m.end())
    return out


class _Passages:
    """The figures of the cited passages, and the units each passage names anywhere."""

    def __init__(self, texts: list):
        self.items = []
        for t in texts:
            clean = _PAGE_MARK.sub(" ", t)
            words = {Decimal(_WORD_NUMBERS[w]) for w in re.findall(r"[a-z]+", clean.lower()) if w in _WORD_NUMBERS}
            spaced = re.sub(r"(?<!\d)(\d{1,3})((?: \d{3})+)(?!\d)", lambda m: m[1] + m[2].replace(" ", ","), clean)   # 61 300
            # Units that stand apart from any number, as in a table's heading. One attached to a number is only that number's.
            apart = _NUMBER.sub(" ", clean)
            self.items.append((_read_passage(clean) + (_read_passage(spaced) if spaced != clean else []),
                               _scales_named(apart), bool(re.search(r"%|per\s?cent", apart, re.I)), words))

    def has(self, f: Figure, line_scales: set, line_percent: bool) -> bool:
        for found, scales, percent, words in self.items:
            if f.value in words and not (f.scale or f.percent or f.currency):
                return True
            for g in found:
                if g.value != f.value or (f.currency and g.currency and f.currency != g.currency):
                    continue
                scale_ok = f.scale == g.scale or (not g.scale and f.scale in scales) or (not f.scale and g.scale in line_scales)
                percent_ok = f.percent == g.percent or (f.percent and percent) or (g.percent and line_percent)
                if scale_ok and percent_ok:
                    return True
        return False


def _cited(text: str) -> set:
    out = set()
    for c in _CITATION.findall(text):
        for a, b in re.findall(r"(\d+)(?:\s*[-–]\s*(?:passages?\s*)?(\d+))?", c, re.I):
            out.update(range(int(a), min(int(b or a), int(a) + 20) + 1))
    return out


def check_figures(answer: str, sources: list) -> Optional[dict]:
    """`sources`: [{"passage": 1, "text": ...}], the passages shown with the answer. None when the answer has no number,
    or cites no passage that its numbers could be looked up in."""
    texts = {int(s["passage"]): str(s["text"]) for s in sources}
    everywhere = _cited(answer) & set(texts)
    if not everywhere:
        return None
    missing, checked = [], 0
    for line in answer.splitlines():
        own = _cited(line) & set(texts) or everywhere
        passages = _Passages([texts[n] for n in sorted(own)])
        words = _LIST_MARK.sub("", _CITATION.sub(" ", line)).replace("**", "")
        scales, percent = _scales_named(words), bool(re.search(r"%|per\s?cent", words, re.I))
        for f in figures(words):
            checked += 1
            if not passages.has(f, scales, percent) and f.text not in missing:
                missing.append(f.text)
    if not checked:
        return None
    return {"status": "missing" if missing else "found", "missing": missing}
