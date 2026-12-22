"""
tidy.py - removes a test's temporary folder once the test's process has ended, however it ended.

A test cannot do this for itself on Windows: its log and index files are open until the process is gone, and a test that is
killed does nothing at all. So a small helper process waits. It holds the reading end of a pipe whose other end belongs to the
test; when the test ends, for whatever reason, the pipe closes, and the helper removes the folder.

    remove_after_me(folder)      from the test's process
    remove_tree(folder)          at once; False when something is left

A link inside the folder (a Windows junction or a symbolic link) is removed as a link. What it points to is never touched.
This file uses nothing but the standard library: the helper runs it on its own.
"""
import os
import stat
import subprocess
import sys
import time

PATIENCE_S = 60                     # a server or worker the test started may need a moment to end


def is_link(path: str) -> bool:
    info = os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _remove_link(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)              # a junction: this removes the link only


def _remove(path: str) -> None:
    """Removes what it can. What is still open is left for the next round."""
    try:
        if is_link(path):
            _remove_link(path)
        elif os.path.isdir(path):
            for name in os.listdir(path):
                _remove(os.path.join(path, name))
            os.rmdir(path)
        else:
            try:
                os.unlink(path)
            except PermissionError:
                os.chmod(path, stat.S_IWRITE)       # read-only
                os.unlink(path)
    except OSError:
        pass


def remove_tree(folder: str, patience: float = 0) -> bool:
    end = time.monotonic() + patience
    while True:
        _remove(folder)
        if not os.path.lexists(folder):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def remove_after_me(folder: str) -> subprocess.Popen:
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    # its own working folder and no output of ours: it must not keep a folder or a pipe of the test open
    return subprocess.Popen([sys.executable, "-I", "-S", os.path.abspath(__file__), folder], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
                            start_new_session=os.name != "nt", cwd=os.path.dirname(os.path.abspath(__file__)))


if __name__ == "__main__":
    sys.stdin.buffer.read()         # returns when the test's process is gone
    remove_tree(sys.argv[1], PATIENCE_S)
