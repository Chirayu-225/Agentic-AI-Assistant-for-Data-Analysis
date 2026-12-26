"""
stage0_bridge.py — the Stage 0 reader's STRUCTURE repairs, handed to the app's normal reader as repaired CSV bytes.

The experiment (eval_results/exp) found that structural file defects (junk lines above the header, footer notes, a
"Total" row, rows with an extra field) break the old reader silently, and that the Stage 0 reader (clean_read.py) closes
most of that gap. Stage 0 also cleans VALUES, and the app's own cleaner does that already; running both double-cleaned
the table. This bridge takes only the structure: it returns the file the way a careful person would fix it by hand, as
plain CSV text with every value untouched, and the normal reader and cleaner carry on from there.

Rules, all of them conservative:
  * a file with no structural defect is returned as None (the caller keeps the original bytes), so a clean file is
    read byte-for-byte as before;
  * a cheap pre-screen (one pass over the field counts, the first row and the last rows) rules out files that are
    plainly fine, so the full reader (about 1.8 s per MB) only runs for files that look suspicious;
  * the reader must be sure (status ok and no open questions), and any exception means "leave the file alone";
  * files above STAGE0_BRIDGE_MAX_BYTES (5 MB by default) are left alone: the reader needs about 28x the file size;
  * no value is ever dropped. A row with ONE extra field at the end stays when every other field has the shape (empty, date,
    number or text) of its column, and the extra value gets a column of its own. When the comma may be part of a value (30,1,200
    can be 1,200) or has shifted the row, the whole row is set aside and said: nobody but the user can tell;
  * the repaired text is re-parsed before it is returned; a mismatch means "leave the file alone".
Everything it did is returned as plain-English notes for the cleaning report. What it did not do is said too: info["findings"] has
a line when the file was too large to look at, when the reader failed, and when the reader could not decide.

Switch off with AST_STAGE0_BRIDGE=0. Used by file_reader.read_tabular_file (the app's "safe" read) only: the legacy
path, the scorer and the experiment harness do not call it.
"""
from __future__ import annotations

import collections
import csv
import io
import os
import re

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
MIN_CLASS_SHARE = 0.05      # a cell class must cover this share of a column's filled cells to count as "normal" there
EXTRA = "extra_value"       # the column for the values that stood behind the last one
_ASKS = {"header": "Two lines fit as the header, or none does: check the names of the columns",
         "ragged_breaker": "Many rows have more or fewer values than the header: check that the columns are right",
         "headerless": "No line looks like a header: check the names of the columns",
         "quotes": "Whole lines of the file stand inside one value, because of a single quotation mark: they are not counted as rows",
         "encoding": "The file is not UTF-8: check letters with accents. Lines that are not data were not looked for",
         "": "The structure of the file has two readings: check the names and the columns"}


def enabled() -> bool:
    return os.environ.get("AST_STAGE0_BRIDGE", "1") != "0"


def max_bytes() -> int:
    try:
        return max(int(os.environ.get("STAGE0_BRIDGE_MAX_BYTES", DEFAULT_MAX_BYTES)), 0)
    except ValueError:
        return DEFAULT_MAX_BYTES


def _plural(n: int, one: str, many: str = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _normal_classes(rows: list, width: int) -> list:
    """For each column, the set of cell classes that are normal there (empty cells are always fine)."""
    from data_cleaning.clean_read import _cls
    out = []
    for j in range(width):
        counts = collections.Counter(c for c in (_cls(f[j]) for _, f in rows) if c)
        total = sum(counts.values())
        out.append({c for c, n in counts.items() if total and n / total >= MIN_CLASS_SHARE})
    return out


def _only_extra(fields: list, normal: list) -> bool:
    """Whether the last field is simply one too many: the others fit their columns, and no comma can belong to a number."""
    from data_cleaning.clean_read import _cls
    if any((c := _cls(v)) is not None and c not in normal[j] for j, v in enumerate(fields[:-1])):
        return False
    return not any(_LEFT.fullmatch(a.strip()) and _RIGHT.fullmatch(b.strip()) for a, b in zip(fields, fields[1:]))


_LEFT, _RIGHT = re.compile(r"(?:[^\w\s]{1,2}|[A-Za-z]{2,3}\.?\s?)?\d{1,3}"), re.compile(r"\d{1,3}(?:\.\d+)?[^\d]{0,4}")     # 1 | 200 may be 1,200, and 12 | 5 may be 12,5


def _finding(result, words, count=0, waits=False):
    from data_cleaning.findings import Finding
    return Finding("structure", result, "", count, words, waits)


def repair(data: bytes):
    """-> (repaired CSV bytes or None, notes [str], info {}). None means: leave the file exactly as it is."""
    info: dict = {"changed": False, "reason": ""}
    if not enabled():
        info["reason"] = "switched off"
        return None, [], info
    if len(data) > max_bytes():
        info["reason"] = "file larger than the bridge limit"
        words = f"The file is over {max_bytes() / 1024 ** 2:g} MB, so lines above the header, notes and total rows were not looked for"
        info["findings"] = [_finding("skipped", words)]
        return None, [f"⚠ {words}"], info
    try:
        return _repair(data, info)
    except Exception as e:  # noqa: BLE001  never let a structure repair break a file that would have read
        info["reason"] = f"reader error: {type(e).__name__}"
        words = "The check for lines that are not data could not run"
        info["findings"] = [_finding("failed", words)]
        return None, [f"⚠ {words}"], info


def _looks_clean(data: bytes) -> bool:
    """A cheap pre-screen: True only if the file is plainly a well-formed table, so the full reader can be skipped.
    Clean means: comma-separated with at least 2 columns, every row the same width, a label-like first row, no row that
    begins with a label such as Total or East Total, and a tail whose rows are mostly filled. Anything else goes to the reader."""
    from data_cleaning.clean_read import _Raw, _cls, _parse, between_quotes
    from data_cleaning.total_rows import label_column
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    widths = collections.Counter()
    first, spans, before = None, False, ()
    tail = collections.deque(maxlen=8)
    for row in csv.reader(io.StringIO(text)):
        if not row or (len(row) == 1 and not row[0].strip()):
            continue                                         # a blank line
        if first is None:
            first = row
        widths[len(row)] += 1
        spans = spans or any("\n" in c for c in row)
        if label_column(row, before) is not None:
            return False
        before = row
        tail.append(row)
    if first is None or len(widths) != 1:
        return False
    if spans:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if between_quotes(_parse(text, ",")[0], ",", _Raw(text)):
            return False
    width = next(iter(widths))
    if width < 2:
        return False                                         # a single column: probably another delimiter, let the reader look
    if any(_cls(c) in ("number", "date") for c in first) or sum(1 for c in first if c.strip()) < width / 2:
        return False                                         # the first row looks like data, or is mostly empty
    return all(sum(1 for c in r if c.strip()) >= width / 2 for r in tail)


def _repair(data: bytes, info: dict):
    from data_cleaning.clean_read import read

    if _looks_clean(data):
        info["reason"] = "no structural defect"
        return None, [], info

    res = read(data)
    info["delimiter"] = ((res.get("structure") or {}).get("delimiter") or {}).get("value")
    if res.get("status") != "ok" or res.get("asks"):
        info["reason"] = "the reader was not sure"
        words = _ASKS.get(res["asks"][0]["kind"], _ASKS[""]) if res.get("asks") else "The structure of the file could not be read"
        info["findings"] = [_finding("found", words, 1, True)]
        return None, [f"⚠ {words}"], info
    st = res["structure"]
    header_line = st.get("header_line") or 1
    excluded = res.get("excluded", [])
    unsure = [f for f in res.get("flags", []) if f["reason"] in ("possible_shift", "note_or_record")]
    found, notes = [], []
    if unsure:
        words = f"{_plural(len(unsure), 'line')} may not be data, or may have moved under the wrong names: kept"
        found.append(_finding("found", words, len(unsure), True))
        notes.append(f"⚠ {words}; check {'it' if len(unsure) == 1 else 'them'} (line {', '.join(str(f['line']) for f in unsure[:5])}).")
    if header_line == 1 and not excluded:
        info["reason"] = "no structural defect"
        info["findings"] = found
        return None, notes, info

    names = [c["name"] for c in res["columns"]]
    width = len(names)
    rows = list(res["rows"])                                   # [(line, fields)]
    normal = _normal_classes(rows, width)
    extras, left_out = {}, []
    for x in [x for x in excluded if x["reason"] == "extra_field"]:
        fields = next(csv.reader([x["raw"]], delimiter=info["delimiter"] or ","), [])
        if len(fields) == width + 1 and _only_extra(fields, normal):
            rows.append((x["line"], fields[:width]))
            extras[x["line"]] = fields[width]
        else:
            left_out.append(x)
    if extras:
        column = EXTRA
        while column in names:
            column += "_"
        names, width = names + [column], width + 1
        rows = [(line, fields + [extras.get(line, "")]) for line, fields in rows]
    rows.sort(key=lambda r: r[0])

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(names)
    for _, fields in rows:
        w.writerow(fields)
    text = out.getvalue()

    # verify: what we are about to hand over must parse back to exactly these rows
    back = list(csv.reader(io.StringIO(text)))
    if len(back) != len(rows) + 1 or any(len(r) != width for r in back):
        raise ValueError("the repaired text did not parse back cleanly")

    if header_line > 1:
        notes.append(f"Skipped {_plural(header_line - 1, 'line')} above the header: the table starts on line {header_line}.")
    set_aside = collections.Counter(x["reason"] for x in excluded if x["reason"] != "extra_field")
    if left_out:
        set_aside["extra_field"] = len(left_out)
    if extras:
        words = f"{_plural(len(extras), 'row')} had one extra trailing value: kept, with the value in the column “{names[-1]}”"
        notes.append(f"⚠ {words}.")
        found.append(_finding("found", words, len(extras), True))
    doubtful = {r: set_aside[r] for r in ("extra_field", "possible_shift") if set_aside[r]}
    labels = {"footer_note": "footer note line", "total_row": "total row"}
    bits = [_plural(n, labels.get(r, r.replace("_", " ") + " line")) for r, n in sorted(set_aside.items()) if r not in doubtful]
    if bits:
        notes.append("Set aside " + ", ".join(bits) + ": not data, so not counted.")
    odd = sum(1 for x in excluded if x["reason"] == "total_row" and "does_not_add_up" in x["tags"])
    if odd:
        notes.append(f"⚠ {_plural(odd, 'total row')} set aside {'is' if odd == 1 else 'are'} not the exact sum of the rows above.")
    if set_aside["extra_field"]:
        words = f"Left out {_plural(set_aside['extra_field'], 'row')} with one value too many, because the values may have moved under the wrong names"
        notes.append(f"⚠ {words}. No part of {'it' if set_aside['extra_field'] == 1 else 'them'} is counted.")
        found.append(_finding("found", words, set_aside["extra_field"], True))
    if set_aside["possible_shift"]:
        words = f"Left out {_plural(set_aside['possible_shift'], 'row')} with too few values, because the values may have moved under the wrong names"
        notes.append(f"⚠ {words}.")
        found.append(_finding("found", words, set_aside["possible_shift"], True))
    info.update(lines=[line for line, _ in rows], aside=[(x["line"], x["reason"]) for x in excluded if x["line"] not in extras], blanks=res["blanks"])
    info.update(changed=True, reason="repaired", header_line=header_line, set_aside={r: n for r, n in set_aside.items() if r != "extra_field"},
                restored=len(extras), left_out=set_aside["extra_field"], findings=found)
    return text.encode("utf-8"), notes, info


def bridge_bytes(data: bytes) -> bytes:
    """The repaired file, or the original bytes when there is nothing to repair (what the experiment arm scores)."""
    new, _notes, _info = repair(data)
    return new if new is not None else data
