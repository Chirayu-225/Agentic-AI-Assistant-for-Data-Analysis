"""
clean_versions.py - keeps what clean_engine.py made as a version of a dataset, and takes an operation back (section 8 of docs/design/cleaning-engine.md).

    save(space, dataset, cleaned) -> version id      one version for one press of Apply. NotSaved when the check did not say "verified"
    list_of(space, dataset) -> [Op]                  what made the current version, or None
    without(data, filename, ops, op id) -> Undone    the list without it, replayed from the raw file, and what depended on it
    undo(space, dataset, op id, also)                the same, saved as the current version

Undo never reverses a value. It takes the operation off the list and does the rest again from the raw file. The digest of the list is part of the
stored table, so the same file and the same list give the same SHA-256, and a version that exists is used again.
"""
from __future__ import annotations

import re
import uuid
from typing import NamedTuple

from data_cleaning import clean_apply, clean_engine, clean_ops, text_table
from data_cleaning.clean_engine import Cleaned
from security import sending
from security.private_columns import names_hash
from storage import cleaning_lists, given_outside, local_store, policy, versions

KIND = "cleaning"
_RENAME = re.compile(r"rename:(.+?)(?:@#[0-9a-f]{8})?", re.DOTALL)


class NotSaved(RuntimeError):
    """The version before stays as it is. str(e) is written for the user."""


class Needed(RuntimeError):
    """Other operations depend on the one to undo. str(e) is written for the user, `ops` are they."""

    def __init__(self, ops: list):
        super().__init__("Other steps depend on this one: " + " ".join(clean_ops.sentence(o) for o in ops[:5]))
        self.ops = ops


class Undone(NamedTuple):
    cleaned: Cleaned
    also: list                  # operations that could not stay without it


def problem_of(cleaned: Cleaned, file_sha256: str) -> str:
    """Why this may not become a version, or ""."""
    if not cleaned.verdict.ok:
        return "Cleaning was stopped and nothing was changed. " + " ".join(dict.fromkeys(words for _, words in cleaned.verdict.problems[:3]))
    if cleaned.raw_sha256 != file_sha256:
        return "Cleaning was stopped and nothing was changed. The file that was read is not the one of this dataset."
    return ""


def record_of(cleaned: Cleaned, decided: bool, answers: dict | None) -> cleaning_lists.Kept:
    return cleaning_lists.Kept(cleaned.raw_sha256, clean_engine.ENGINE, cleaned.digest, [o.to_dict() for o in cleaned.ops], {k: e.to_dict() for k, e in cleaned.result.effects.items()}, decided, answers or {})


def _keep_private(space, dataset, answers: dict) -> None:
    """A column that gets the name of an old one stays private under both. Before the version is there, so that no moment is without the mark."""
    renamed = [(m[1], old) for q, old in answers.items() if (m := _RENAME.fullmatch(q)) and old not in ("keep", "open")]
    if not renamed:
        return
    marks, known = policy.column_rules(space, [dataset.id]).get(str(dataset.id), {}), given_outside.about(space, dataset.id).known
    for pair in renamed:
        keys = [sending.key(n) for n in pair]
        if any(marks.get(k) for k in keys) or any(names_hash(n) in known for n in pair):
            for k in keys:
                if marks.get(k) is None:
                    policy.mark_column(space, dataset.id, k, True)


def save_made(space, dataset, made: dict, checked: str, table, **more) -> uuid.UUID:
    """What another process made and checked (clean_large.py). The database asks for "verified" and for the file of this dataset, as always."""
    _keep_private(space, dataset, made["answers"])
    return versions.add(space, dataset.id, table, KIND, from_original=True, record=lambda conn, version_id: cleaning_lists.add(conn, space, dataset.id, version_id, cleaning_lists.Kept(**made), checked), **more)


def save(space, dataset, cleaned: Cleaned, decided: bool = True, answers: dict | None = None, **more) -> uuid.UUID:
    """`decided`: False when the list holds automatic steps only. `answers`: what the list follows from. `more` goes to versions.add."""
    if problem := problem_of(cleaned, dataset.file_sha256):
        raise NotSaved(problem)
    _keep_private(space, dataset, answers or {})
    table = cleaned.frame()
    kept = record_of(cleaned, decided, answers)
    return versions.add(space, dataset.id, table, KIND, from_original=True,
                        record=lambda conn, version_id: cleaning_lists.add(conn, space, dataset.id, version_id, kept, cleaned.verdict.status), **more)


def kept(space, dataset):
    """The record of the current version, or None."""
    version = versions.current(space, dataset.id)
    return cleaning_lists.get(space, dataset.id, version.id) if version is not None and version.kind == KIND else None


def list_of(space, dataset):
    """Invalid when an operation has another version now: such a version stays as it is and is not made again."""
    record = kept(space, dataset)
    return None if record is None else [clean_ops.Op.from_dict(o) for o in record.ops]


def without(data: bytes, filename: str, sha256: str, ops: list, op_id: str) -> Undone:
    gone = next((o for o in ops if o.id == op_id), None)
    if gone is None:
        raise NotSaved("That step is not part of the current version.")
    if gone.name in ("use_layout", "name_columns"):
        raise NotSaved("How the file is read cannot be taken back, only answered in another way.")
    table = text_table.read(data, filename, next((o for o in ops if o.name == "use_layout"), None))
    before = clean_apply.run(table, ops).effects
    rest, lost = [o for o in ops if o.id != op_id], []
    while True:
        try:
            after = clean_apply.run(table, rest).effects
        except clean_apply.CannotRun as e:
            broken = next((o for o in rest if o.id == getattr(e, "op_id", "")), None)
            if broken is None:
                raise NotSaved("Without that step the others cannot be done.") from None
            rest.remove(broken)
            lost.append(broken)
            continue
        other = [o for o in rest if o.phase >= gone.phase and _another(before[o.id], after[o.id])]
        if not other:
            return Undone(clean_engine.replay(data, filename, rest, sha256), clean_ops.in_order(lost))
        rest = [o for o in rest if o not in other]
        lost += other


def _another(before, after) -> bool:
    """Whether a person who agreed to an operation would now get something else. Which text a cell had before does not count: 5 and " 5" are both 5."""
    return any(getattr(before, k) != getattr(after, k) for k in ("blanks", "aside", "unread", "distinct_after", "sum_after"))


def _raw(space, dataset) -> bytes:
    data = local_store.load(dataset.url, space)
    if data is None:
        raise NotSaved("The stored file is not there, so nothing was changed.")
    return data


def undo(space, dataset, op_id: str, with_them: bool = False) -> uuid.UUID:
    """Needed when others depend on it and nobody has agreed yet that they go too."""
    ops = list_of(space, dataset)
    if ops is None:
        raise NotSaved("This version was made before steps were kept, so it cannot be taken back in parts.")
    done = without(_raw(space, dataset), dataset.name, dataset.file_sha256, ops, op_id)
    if done.also and not with_them:
        raise Needed(done.also)
    return save(space, dataset, done.cleaned)
