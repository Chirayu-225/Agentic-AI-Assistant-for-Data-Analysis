"""
question_mask.py - personal data in a question a person typed, kept away from the AI and put back on this computer.

    mask = QuestionMask("orders for priya@example.com", {"": df})
    mask.question            the text for the AI: "orders for MASKED_EMAIL_1", and a note that says what the name stands for
    mask.restore_code(code)  the code the AI wrote, with the real value: this is what runs
    mask.restore_text(text)  the same for a sentence shown to the user
    mask.hide(text)          any other text for the AI (an error, an earlier answer), with the known values taken out again

THE SAME RULES AS FOR THE DATA (pii_redaction.py)
    1. what looks like an email address, a phone, card or identity number
    2. a value of a column that is withheld from the AI because of its name. "Orders of Priya Sharma" is masked when
       Priya Sharma stands in the column customer_name. For columns of names one word of the value is enough.
    3. names found by the optional name detector
    A question without any of these is sent exactly as it was typed.

WHY NUMBERED NAMES
    The data is masked as [REDACTED_EMAIL], always the same text. A question needs to say WHICH one, so every value gets a name
    of its own, and the same value always gets the same name within one request. The names live only as long as the request.
    A kept reply of the AI therefore holds names only. When it is used for another question, that question's value is put back.

FINDING THE VALUE IN THE DATA
    The AI cannot see that the column is written "98765 43210" or holds a number. So the way the value is written in the
    data is looked up here, and that is what is put back. When it is not in the data, the typed text is.
"""
from __future__ import annotations

import io
import re
import tokenize
from dataclasses import dataclass, field
from typing import Iterable, Optional

import pandas as pd

from security import pii_redaction

_B = r"(?:(?<![A-Za-z0-9_])|(?<=\\b))"         # not in the middle of a word; \b of a regular expression is not a letter
_TOKEN = re.compile(_B + r"MASKED_([A-Z_]+)_(\d+)(?![A-Za-z0-9_])", re.I)
_WORD = re.compile(r"\w+")
_MAX_WORDS = 8                                  # the longest value looked for in a question
_SHOWN_VALUES = 15                              # a column with at most this many values is described to the AI with them

_KINDS = {"EMAIL": "an email address", "UPI_ID": "a payment address", "CREDIT_CARD": "a card number", "AADHAAR": "an identity number",
          "SSN": "an identity number", "PAN": "an identity number", "INDIAN_MOBILE": "a phone number", "PHONE": "a phone number",
          "NAME": "a name", "ADDRESS": "an address", "PERSONAL": "a personal value"}
_NUMBERS = {"CREDIT_CARD", "AADHAAR", "SSN", "INDIAN_MOBILE", "PHONE", "PERSONAL"}

# Words that mean something in a question before they are anybody's name.
_ORDINARY = set("""
january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec
monday tuesday wednesday thursday friday saturday sunday mon tue wed thu fri sat sun today yesterday quarter month week year day
the and for with from per each all any total sum average mean median count number minimum maximum highest lowest largest smallest top
bottom best worst first last new old show list give what which who whose how many much when where why are was were has have had will can
could should would does did not only sales orders order revenue amount price cost profit customer customers client clients employee
employees user users people person name names address email phone row rows column columns table chart plot graph bar line pie value values
unknown none null yes true false north south east west global other others group trend compare between above below over under
""".split())
# A word in small letters counts as part of a name only after one of these.
_CUE = re.compile(r"\b(?:for|by|from|to|of|with|named|called|is|are|was|did|does|has|and|or|vs|versus|about|customers?|clients?|employees?|"
                  r"patients?|students?|users?|mr|mrs|ms|dr)\.?\s*$", re.I)


@dataclass
class _Value:
    name: str
    label: str
    typed: str
    part: bool = False                                      # one word of a value, not the whole of it
    found: dict = field(default_factory=dict)               # (table, column) -> the ways it is written there

    def forms(self) -> list:
        return [f for spellings in self.found.values() for f in spellings]

    def local(self):
        """What takes the place of the name in code, where the column is not known."""
        forms = self.forms()
        return self.typed if self.typed in forms or not forms else next((f for f in forms if isinstance(f, str)), forms[0])


def _key(text) -> str:
    return " ".join(re.sub(r"^\W+|\W+$", "", str(text)).casefold().split())


def _digits(label: str, text) -> str:
    d = re.sub(r"\D", "", str(text))
    return d[-10:] if label == "INDIAN_MOBILE" else d


def _is_text(s: pd.Series) -> bool:
    return pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s) or isinstance(s.dtype, pd.CategoricalDtype)


def _is_number(s: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)


def _texts(s: pd.Series) -> list[str]:
    """The different values of a column as text. Whole numbers without ".0"."""
    values = s.dropna().unique()
    if _is_number(s):
        return [str(int(v)) for v in values if float(v).is_integer()]
    return [str(v) for v in values] if _is_text(s) else []


def _columns(df: pd.DataFrame) -> Iterable[tuple[str, pd.Series]]:
    for i, c in enumerate(df.columns):
        yield str(c), df.iloc[:, i]


class QuestionMask:
    def __init__(self, question: str, tables: Optional[dict] = None, earlier: Iterable[str] = (), for_text: bool = False):
        """`tables`: name -> DataFrame, to find withheld values and how they are written. `earlier`: other texts the person
        typed that go to the AI too. `for_text`: the AI answers in sentences, not in code."""
        self._tables, self._for_text = dict(tables or {}), for_text
        self._values: dict[str, _Value] = {}
        self._withheld = self._withheld_values()
        self.typed = str(question or "")
        for t in earlier:
            self.text(t)
        self._masked = self.text(self.typed)
        if self:
            self._tell()

    def __bool__(self) -> bool:
        return bool(self._values)

    # ── finding ──────────────────────────────────────────────────────────────
    def text(self, text: str) -> str:
        """`text` with every personal value in it masked."""
        text = str(text or "")
        masked, _ = pii_redaction.redact_with(self.hide(text), lambda label, value: self._name(label, value, text))
        return self._mask_withheld(masked, text)

    def _name(self, label: str, typed: str, text: str, part: bool = False) -> str:
        for v in self._values.values():
            if v.typed == typed or (label in _NUMBERS and v.label == label and _digits(label, v.typed) == _digits(label, typed)):
                return v.name
        n = 1
        while f"MASKED_{label}_{n}" in self._values or f"masked_{label}_{n}".lower() in text.lower():
            n += 1
        v = _Value(f"MASKED_{label}_{n}", label, typed, part)
        self._look_up(v)
        self._values[v.name] = v
        return v.name

    def _look_up(self, v: _Value) -> None:
        for table, df in self._tables.items():
            for col, s in _columns(df):
                if v.part:
                    if any(_key(v.typed) in _key(x).split() for x in self._withheld.get((table, col), ())):
                        v.found[(table, col)] = [v.typed]
                    continue
                spellings = self._spellings(v, s)
                if spellings:
                    v.found[(table, col)] = spellings

    @staticmethod
    def _spellings(v: _Value, s: pd.Series) -> list:
        digits = _digits(v.label, v.typed) if v.label in _NUMBERS else ""
        if _is_number(s):
            wanted = [int(d) for d in {digits, re.sub(r"\D", "", v.typed)} if len(d) >= 5]
            return [w for w in wanted if bool((s == w).any())]
        if not _is_text(s):
            return []
        s = s.dropna()
        if bool((s == v.typed).any()):
            return [v.typed]
        text = s.astype(str)
        same = text.str.strip().str.casefold() == v.typed.strip().casefold()
        if len(digits) >= 5 and not same.any():
            plain = text.str.replace(r"\D", "", regex=True)
            same = (plain.str[-10:] if v.label == "INDIAN_MOBILE" else plain) == digits
        return sorted(text[same].unique())

    def _withheld_values(self) -> dict:
        return {(t, c): _texts(s) for t, df in self._tables.items()
                for held in [set(map(str, pii_redaction.withheld_columns(df.columns)))] for c, s in _columns(df) if c in held}

    def _ordinary(self) -> set:
        """Words and values that are no secret: column names, and the values that the AI is shown anyway."""
        out = set(_ORDINARY)
        for table, df in self._tables.items():
            for col, s in _columns(df):
                out |= {w for w in re.split(r"[\W_]+", col.lower()) if w}
                if (table, col) not in self._withheld and _is_text(s) and s.nunique() <= _SHOWN_VALUES:
                    out |= {_key(v) for v in _texts(s)}
        return out

    def _mask_withheld(self, masked: str, original: str) -> str:
        if not any(self._withheld.values()):
            return masked
        words = [m for m in _WORD.finditer(masked) if not _TOKEN.fullmatch(m.group())]
        spans = {}
        for i, first in enumerate(words):
            for last in words[i:i + _MAX_WORDS]:
                piece = masked[first.start():last.end()]
                if _TOKEN.search(piece):
                    break
                spans.setdefault(_key(piece), []).append((first.start(), last.end()))
        whole, part = {}, {}
        for (_, col), values in self._withheld.items():
            toks = "".join(re.split(r"[\W_]+", col.lower()))
            label = "NAME" if "name" in toks else "ADDRESS" if "address" in toks else "PERSONAL"
            for v in values:
                k = _key(v)
                if k in spans and len(k) >= (5 if k.isdigit() else 3):
                    whole.setdefault(k, label)
                if label == "NAME" and " " in k:
                    part.update((w, label) for w in k.split() if w in spans and len(w) >= 3 and w.isalpha())
        if not whole and not part:
            return masked
        ordinary = self._ordinary()
        found = [(a, b, label, False) for k, label in whole.items() if k not in ordinary for a, b in spans[k]]
        found += [(a, b, label, True) for k, label in part.items() if k not in ordinary and k not in whole for a, b in spans[k]
                  if masked[a].isupper() or _CUE.search(masked[:a])]
        out, at = [], 0
        for a, b, label, is_part in sorted(found, key=lambda f: (f[0], -f[1])):       # the longest one at each place
            if a < at:
                continue
            out += [masked[at:a], self._name(label, masked[a:b], original, is_part)]
            at = b
        return "".join(out) + masked[at:]

    # ── what the AI gets ─────────────────────────────────────────────────────
    @property
    def question(self) -> str:
        return f"{self._masked}\n\n{self.note()}" if self else self.typed

    def note(self) -> str:
        if self._for_text:
            lines = ["(Names that start with MASKED_ stand for personal data. The same name is the same value everywhere in this text. "
                     "Write such a name exactly as it is given, and never guess what is behind it."]
        else:
            lines = ["(Names that start with MASKED_ stand for personal values the user typed. The real value is put back before anything "
                     "is calculated, written the way the data writes it. Use each name as a text value, in quotes, exactly as given: "
                     "no change of case, no splitting, no guessing. They count as listed values; [REDACTED_...] never does."]
        for v in self._values.values():
            cols = " or ".join(dict.fromkeys(f"{t}.{c}" if t else c for t, c in v.found))
            what = _KINDS.get(v.label, "a personal value")
            how = "" if self._for_text else (f"; one word of a value in {cols}: use contains, ignoring case" if v.part and cols
                                              else f", in column {cols}: use =" if cols else "")
            lines.append(f"- {v.name}: {what}{how}")
        return "\n".join(lines) + ")"

    def hide(self, text: str) -> str:
        """The values known so far, taken out of a text that goes to the AI."""
        text = str(text or "")
        known = {str(f): v.name for v in self._values.values() for f in [v.typed, *v.forms()]}
        for form in sorted(known, key=len, reverse=True):
            text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", known[form], text, flags=re.I)
        return text

    def safe(self, text: str) -> str:
        """For text that may also hold values of the data, such as an error: the known values by name, any other masked."""
        return pii_redaction.redact_pii(self.hide(text))[0]

    # ── what stays on this computer ──────────────────────────────────────────
    def names_in(self, text: str) -> list[str]:
        return [m.group().upper() for m in _TOKEN.finditer(str(text or "")) if m.group().upper() in self._values]

    def in_question(self) -> list[str]:
        """The names that stand in the question itself."""
        return list(dict.fromkeys(self.names_in(self._masked)))

    def restore_text(self, text: str) -> str:
        return _TOKEN.sub(lambda m: v.typed if (v := self._values.get(m.group().upper())) else m.group(), str(text or ""))

    def for_column(self, name: str, column: str, number: bool) -> Optional[list]:
        """The ways the value is written in this column; the typed text when it is not there. None for an unknown name."""
        v = self._values.get(str(name).upper())
        if v is None:
            return None
        spellings = next((f for (_, c), f in v.found.items() if c == column), [v.typed])
        if number and not any(isinstance(s, (int, float)) for s in spellings):
            digits = re.sub(r"\D", "", v.typed)
            return [int(digits)] if digits else [v.typed]
        return spellings

    def unusable(self, code: str) -> Optional[str]:
        """Why code for a masked question cannot be right: it looks for a masked text that is nowhere in the data."""
        if not self:
            return None
        if "[REDACTED_" in code:
            return "[REDACTED_...] is not a value in the data. Use the MASKED_ names exactly as given in the question."
        unknown = [m.group() for m in _TOKEN.finditer(code) if m.group().upper() not in self._values]
        return f"{unknown[0]} is not one of the names given in the question." if unknown else None

    def restore_code(self, code: str, sql: bool = False) -> str:
        """The code that runs: every name replaced by the real value, written so that it stays one value and never becomes code."""
        if not self or not _TOKEN.search(code or ""):
            return code
        code = self._quote_bare_names(code)
        out, at = [], 0
        for m in _TOKEN.finditer(code):
            v = self._values.get(m.group().upper())
            if v is None:
                continue
            before, after, value = code[:m.start()], code[m.end():], v.local()
            if not isinstance(value, str):
                # The whole text is this value, and it is compared with a number, not with a number turned into text.
                if before[-1:] in ("'", '"') and after[:1] == before[-1:] and not (_AS_TEXT.search(before) or _PATTERN_CALL.search(before)):
                    out += [code[at:m.start() - 1], str(value)]
                    at = m.end() + 1
                    continue
                value = str(value)
            if m.group().islower() or _LOWERED.search(before):
                value = value.lower()
            elif _RAISED.search(before):
                value = value.upper()
            pattern = None if sql else _PATTERN_CALL.search(before)
            raw = bool(pattern and "r" in pattern.group(1).lower())
            if pattern and not re.match(r"[^\n)]*\bregex\s*=\s*False", after):
                value = re.escape(value)
            out += [code[at:m.start()], _escaped(value, sql, raw)]
            at = m.end()
        return "".join(out) + code[at:]

    def _quote_bare_names(self, code: str) -> str:
        """MASKED_EMAIL_1 without quotes, as if it were a variable, becomes a text."""
        try:
            bare = [t.start for t in tokenize.generate_tokens(io.StringIO(code).readline)
                    if t.type == tokenize.NAME and t.string.upper() in self._values]
        except (tokenize.TokenError, SyntaxError, IndentationError):
            return code
        lines = code.splitlines(keepends=True)
        for row, col in reversed(bare):
            line = lines[row - 1]
            end = _TOKEN.match(line, col).end()
            lines[row - 1] = f"{line[:col]}'{line[col:end]}'{line[end:]}"
        return "".join(lines)

    def _tell(self) -> None:
        """An audit entry with kinds and counts, and no later entry of this request holds a value."""
        counts: dict[str, int] = {}
        for v in self._values.values():
            counts[v.label] = counts.get(v.label, 0) + 1
        try:
            from audit import audit_log
            audit_log.hide_with(self.hide)
            audit_log.record("pii_redacted", context="typed question", counts=counts)
        except Exception:
            pass                    # audit must never break masking


_COMPARE = r"\s*(?:==|!=|=|<>|\.eq\(|\.ne\(|\.isin\(\s*\[|\.str\.\w+\(|\bi?like\b|\bin\s*\()\s*[rf]?['\"%(\s]*$"
_LOWERED = re.compile(r"(?:\.(?:lower|casefold)\(\)|\blower\([^()]*\))" + _COMPARE, re.I)
_RAISED = re.compile(r"(?:\.upper\(\)|\bupper\([^()]*\))" + _COMPARE, re.I)
_AS_TEXT = re.compile(r"\.astype\(\s*['\"]?\w+['\"]?\s*\)(?:\.str\.\w+\(\))*" + _COMPARE, re.I)
_PATTERN_CALL = re.compile(r"\.str\.(?:contains|match|fullmatch|count)\(\s*(?:pat\s*=\s*)?([rRfF]*)['\"][^'\"]*$")


def _escaped(value: str, sql: bool, raw: bool) -> str:
    if raw:
        return re.sub(r"['\"\n]", ".", value)           # in a raw text nothing can be escaped; "." matches the character
    value = value.replace("\\", "\\\\").replace("\r", " ").replace("\n", "\\n").replace('"', '\\"')
    return value.replace("'", "''" if sql else "\\'")
