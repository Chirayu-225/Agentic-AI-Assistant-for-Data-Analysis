"""
text_files.py - a CSV or text file in the form the rest of the app reads: UTF-8.

Excel writes "Unicode text" as UTF-16 with a byte order mark. Read byte by byte that gives columns of nonsense, so such a
file is turned into UTF-8 when it comes in. A file whose first line holds empty bytes is no text the app can read (UTF-16
without the mark, or not text at all): it is refused.
"""
from __future__ import annotations

import codecs

UNREADABLE = 'This file is not text that can be read. In Excel, save it as "CSV UTF-8" and add it again.'
HEAD = 64 * 1024                    # as far as the first line is looked for
_MARKS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def is_text_name(name: str) -> bool:
    return str(name).lower().endswith((".csv", ".txt"))


def is_utf16(start: bytes) -> bool:
    return start.startswith(_MARKS)


def refuse_no_text(start: bytes) -> None:
    """`start`: the first bytes of the file, as UTF-8."""
    if b"\x00" in start[:HEAD].split(b"\n", 1)[0]:
        raise ValueError(UNREADABLE)


def utf8_chunks(chunks):
    """The bytes of a UTF-16 file as UTF-8, piece by piece."""
    decoder = codecs.getincrementaldecoder("utf-16")()
    try:
        for chunk in chunks:
            yield decoder.decode(chunk).encode("utf-8")
        yield decoder.decode(b"", True).encode("utf-8")
    except UnicodeError:
        raise ValueError(UNREADABLE) from None


def as_utf8(data: bytes) -> bytes:
    if is_utf16(data):
        data = b"".join(utf8_chunks([data]))
    refuse_no_text(data[:HEAD])
    return data
