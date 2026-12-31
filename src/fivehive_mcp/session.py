"""Which chat a piece of work belongs to. A chat starts its own server process, and several may run on one computer.

Each process holds a lock on a small file for as long as it lives. The lock goes with the process, however it ends, so
work left behind can be told from work another chat is still doing."""
from __future__ import annotations

import os
import re
import uuid

try:
    import fcntl
except ImportError:         # Windows
    fcntl = None
    import msvcrt

_mine: dict[str, tuple] = {}    # data folder -> (session id, the locked file, kept open)


def _lock(handle) -> bool:
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def current(config) -> str:
    key = str(config.data_dir)
    if key not in _mine:
        # Calls from a command line are a process each; the name they share makes them one chat.
        name = "named-" + re.sub(r"\W", "-", os.environ["FIVEHIVE_MCP_CHAT"])[:60] if os.getenv("FIVEHIVE_MCP_CHAT") else uuid.uuid4().hex
        root = config.data_dir / "sessions"
        root.mkdir(parents=True, exist_ok=True)
        handle = (root / f"{name}.lock").open("a+b")
        _lock(handle)
        _mine[key] = name, handle
    return _mine[key][0]


def elsewhere(config, name: str | None) -> bool:
    """Whether another chat that is still open is doing this work."""
    path = config.data_dir / "sessions" / f"{name}.lock"
    if not name or name == current(config) or not path.exists():
        return False
    with path.open("a+b") as handle:
        return not _lock(handle)
