"""
local_store.py - the uploaded files of each workspace on disk: data/users/<user id>/uploads/<content id>.bin, and those of a team in
data/workspaces/<workspace id>/uploads/

A file is addressed as local://<content id>. The id says nothing about who owns the file: it is always looked up inside the
folder of the signed-in user, so another user's id and an id that never existed are the same missing file.

  * The content id is the first 128 bits of the file's SHA-256, checked against ^[0-9a-f]{32}$ before the disk is touched,
    so an id can never contain a path. The folder name is a parsed user id, so it cannot either.
  * Two users with the same file have two copies. The same user uploading it again keeps one.
  * Written under a temporary name and renamed when complete. A rejected or broken upload leaves nothing behind.
  * A file that is there and whole is never replaced: on Windows a reader can find nothing for a moment while that is done.
  * Streamed with a hard size cap (MAX_UPLOAD_MB, default 200). Nothing expires.

This module is the disk only. storage/datasets.py records each file in the database and removes files that never were.

Env vars (optional): AST_DATA_DIR (default: the data folder beside this package), MAX_UPLOAD_MB
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import tempfile
import time
import uuid
from typing import Iterator, Optional

from storage import database, in_use, text_files, work_locks
from storage.space import Place

SCHEME = "local://"
_ID_RE = re.compile(r"[0-9a-f]{32}")
PART = ".part"
READ_WAIT_S = 2.0


def data_dir() -> str:
    return os.environ.get("AST_DATA_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def user_dir(owner) -> str:
    """The folder of this workspace. A Place holds a checked id, so nothing else can become part of a path; a plain text is refused."""
    if not isinstance(owner, Place):
        raise TypeError("files belong to a workspace")
    return os.path.join(data_dir(), *owner.folder.split("/"))


def upload_dir(owner) -> str:
    return os.path.join(user_dir(owner), "uploads")


def max_upload_bytes() -> int:
    return int(float(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024)


@contextlib.contextmanager
def lock(owner):
    """Held while a file of this user is put in place and recorded, and while one is looked up and removed, by one process at a
    time. Otherwise a file could be uploaded again just as its old copy is being deleted, and be lost."""
    with work_locks.exclusive("files", uuid.UUID(str(owner)), 20) as held:
        if held is None:
            raise database.DatabaseUnavailable("the files of a user were locked for too long")
        yield held


class UploadTooLarge(Exception):
    pass


def is_local_url(url: str) -> bool:
    return isinstance(url, str) and url.startswith(SCHEME)


def content_id(sha256: str) -> str:
    return sha256[:32]


def _path_for(url: str, owner) -> Optional[str]:
    """Where this user's copy would be, or None when the address is malformed."""
    if not is_local_url(url):
        return None
    file_id = url[len(SCHEME):]
    return os.path.join(upload_dir(owner), file_id + ".bin") if _ID_RE.fullmatch(file_id) else None


def exists(url: str, owner) -> bool:
    path = _path_for(url, owner)
    return path is not None and os.path.isfile(path) and _may_read(url, owner)


def _may_read(url: str, owner) -> bool:
    """A folder on disk knows no roles. So for a team the database is asked for the record of the file, which it shows to members only."""
    if not owner.team:
        return True
    with database.transaction(owner) as conn:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM datasets WHERE left(file_sha256, 32) = %(f)s) OR EXISTS (SELECT 1 FROM documents WHERE left(file_sha256, 32) = %(f)s)",
                            {"f": url[len(SCHEME):]}).fetchone()[0]


def path_of(url: str, owner) -> Optional[str]:
    """For a process that reads the file itself and compares its SHA-256. None as in load()."""
    path = _path_for(url, owner)
    return path if path is not None and _may_read(url, owner) and os.path.isfile(path) else None


def load(url: str, owner) -> Optional[bytes]:
    """The bytes, or None when this user has no such file: malformed, unknown and somebody else's are all the same. So is one
    whose content was altered on disk: its name says what it must be."""
    path = _path_for(url, owner)
    if path is None or not _may_read(url, owner):
        return None
    until = time.monotonic() + READ_WAIT_S
    while True:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            break
        except PermissionError:             # Windows, for a moment, while finish() puts a file in place of a damaged one
            if time.monotonic() > until:
                return None
            time.sleep(0.01)
        except OSError:
            return None
    if content_id(hashlib.sha256(data).hexdigest()) != url[len(SCHEME):]:
        print("[files] a stored file does not match its SHA-256, so it is not used", flush=True)
        return None                     # uploading it again puts the right content back
    return data


class UploadWriter:
    """Streams chunks to a temporary file while hashing and enforcing the size cap."""

    def __init__(self, owner, limit: int | None = None):
        in_use.refuse_if_stopped(owner)
        self._owner = owner
        self.limit = max_upload_bytes() if limit is None else limit
        self.size = 0
        self.sha256 = ""
        self._hash = hashlib.sha256()
        self._folder = upload_dir(owner)
        os.makedirs(self._folder, exist_ok=True)
        fd, self._tmp = tempfile.mkstemp(prefix="up_", suffix=PART, dir=self._folder)
        self._fh = os.fdopen(fd, "wb")
        self._done = False

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.limit:
            self.abort()
            raise UploadTooLarge(f"File is larger than the {self.limit // (1024 * 1024)} MB limit.")
        self._hash.update(chunk)
        self._fh.write(chunk)

    def make_text(self) -> None:
        """For a CSV or text file, before finish(): a UTF-16 file is written again as UTF-8, and one that is no text is
        refused with a ValueError (see text_files.py). The name, the size and the SHA-256 are those of the new bytes."""
        if self.size == 0:
            return
        self._fh.flush()
        try:
            with open(self._tmp, "rb") as source:
                start = source.read(text_files.HEAD)
                if not text_files.is_utf16(start):
                    text_files.refuse_no_text(start)
                    return
                source.seek(0)
                fd, path = tempfile.mkstemp(prefix="up_", suffix=PART, dir=self._folder)
                digest, size, first = hashlib.sha256(), 0, b""
                try:
                    with os.fdopen(fd, "wb") as out:
                        for piece in text_files.utf8_chunks(iter(lambda: source.read(1024 * 1024), b"")):
                            first = first or piece[:text_files.HEAD]
                            digest.update(piece)
                            size += len(piece)
                            out.write(piece)
                    text_files.refuse_no_text(first)
                except BaseException:
                    os.remove(path)
                    raise
        except BaseException:
            self.abort()
            raise
        self._fh.close()
        os.remove(self._tmp)
        self._tmp, self._hash, self.size = path, digest, size
        self._fh = open(path, "ab")

    def finish(self) -> str:
        """Puts the file in place and returns its address. Empty uploads are rejected."""
        if self.size == 0:
            self.abort()
            raise ValueError("The uploaded file is empty.")
        try:
            in_use.refuse_if_stopped(self._owner)
        except BaseException:
            self.abort()
            raise
        self._fh.close()
        self._done = True
        self.sha256 = self._hash.hexdigest()
        target = os.path.join(self._folder, content_id(self.sha256) + ".bin")
        try:
            self._put(target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(self._tmp)
            raise
        return SCHEME + content_id(self.sha256)

    def _put(self, target: str) -> None:
        """The complete file under its final name. One that is there with the same content stays, and only a damaged one is replaced:
        os.replace() is not atomic for readers on Windows, where the name can be missing for some milliseconds."""
        until = time.monotonic() + READ_WAIT_S
        while True:
            try:
                try:
                    os.rename(self._tmp, target)      # atomic. On Windows it refuses when the name is taken
                    return
                except FileExistsError:
                    pass
                if self._is_there(target):
                    os.utime(target)                  # as new as this upload: datasets.sweep() goes by the age
                    os.remove(self._tmp)
                else:
                    os.replace(self._tmp, target)
                return
            except (PermissionError, FileNotFoundError):      # it is being read, or was removed just now
                if time.monotonic() > until:
                    raise
                time.sleep(0.01)

    def _is_there(self, target: str) -> bool:
        if os.path.getsize(target) != self.size:
            return False
        with open(target, "rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest() == self.sha256

    def abort(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            self._fh.close()
        except Exception:
            pass
        try:
            os.remove(self._tmp)
        except OSError:
            pass


def remove_unrecorded(url: str, owner, recorded: set[str]) -> None:
    """A file that could not be recorded, and the folders made for it. It stays when somebody else in the workspace has the same file."""
    path = _path_for(url, owner)
    if os.path.relpath(path, user_dir(owner)).replace(os.sep, "/") in recorded:
        return
    with contextlib.suppress(OSError):
        os.remove(path)
        os.rmdir(upload_dir(owner))
        os.rmdir(user_dir(owner))


def bytes_of(place: Optional[Place] = None) -> int:
    """How much room the files of a workspace take, or those of all of them."""
    total, waiting = 0, [user_dir(place) if place is not None else data_dir()]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for e in entries:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            waiting.append(e.path)
                        elif not e.is_symlink():
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:         # removed just now
                        pass
        except OSError:
            pass
    return total


def places_on_disk() -> Iterator[Place]:
    """Every workspace that has a folder: the personal ones, then the teams."""
    for kind, team in (("users", False), ("workspaces", True)):
        try:
            names = os.listdir(os.path.join(data_dir(), kind))
        except OSError:
            continue
        for name in names:
            try:
                place = Place(name, team)
            except ValueError:
                continue
            if place == name:
                yield place
