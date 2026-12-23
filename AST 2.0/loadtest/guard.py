"""
guard.py - refuses every connection that leaves this computer, and writes down that it was tried: then the run fails.

It is installed in each process of the site. Names are refused before they are looked up, so not even that leaves the computer.
"""
from __future__ import annotations

import ipaddress
import os
import sys

FOLDER = "AST_LOAD_FOLDER"          # where the site keeps what it writes down
FILE = "real_addresses.txt"
_installed = False


def is_here(host) -> bool:
    host = host.decode() if isinstance(host, bytes) else host
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback or str(host) in ("0.0.0.0", "::")
    except ValueError:
        return False                # a name


def _hook(event: str, args: tuple) -> None:
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event in ("socket.connect", "socket.sendto") and isinstance(args[1], tuple):
        host = args[1][0]
    else:
        return
    if not is_here(host):
        with open(os.path.join(os.environ[FOLDER], FILE), "a", encoding="utf-8") as f:
            f.write(f"{host}\n")
        raise PermissionError("the load test does not leave this computer")


def install() -> None:
    global _installed
    if not _installed:
        _installed = True
        sys.addaudithook(_hook)


def tried(folder: str) -> list[str]:
    path = os.path.join(folder, FILE)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return sorted(set(f.read().split()))
