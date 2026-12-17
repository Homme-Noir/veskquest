"""Small, crash-safe JSON files.

Every state file veskquest keeps goes through here, so they all share the
same guarantees:

* reads never raise: a missing, unreadable or corrupt file gives the default;
* writes are atomic: a unique temp file in the same directory is renamed
  over the target, so a crash mid-write never leaves half a file, and two
  processes writing at once never share a temp file;
* ``locked`` serializes read-modify-write cycles between processes.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Iterator

from ..oscompat import IS_WINDOWS

if IS_WINDOWS:
    import msvcrt  # pylint: disable=import-error

    def _lock(handle: IO[str]) -> None:
        handle.seek(0)
        while True:
            try:  # LK_LOCK retries for ~10 s, then raises; keep waiting like flock does
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[attr-defined]
                return
            except OSError:
                continue

    def _unlock(handle: IO[str]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]

else:
    import fcntl

    def _lock(handle: IO[str]) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX)

    def _unlock(handle: IO[str]) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


def read_json(path: Path, default: Any = None) -> Any:
    """Parsed contents of ``path``, or ``default`` when it can't be read."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data: Any, indent: int | None = 2) -> bool:
    """Write ``data`` as JSON, replacing ``path`` in one step.

    Returns:
        bool: False if the file couldn't be written (callers treat state
        files as best-effort and keep working).
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(data, tmp, indent=indent)
        os.replace(tmp_name, path)
        return True
    except (OSError, TypeError, ValueError):
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold an exclusive lock tied to ``path`` (via ``<path>.lock``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a", encoding="utf-8") as lock:
        _lock(lock)
        try:
            yield
        finally:
            _unlock(lock)
