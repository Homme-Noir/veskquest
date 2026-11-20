"""Read-only helpers over Linux's ``/proc``."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator, List, Optional

PROC = Path("/proc")


def read_argv(pid: int) -> List[str]:
    """Command line of ``pid``; empty for gone, zombie or kernel processes."""
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    if raw.endswith(b"\0"):
        raw = raw[:-1]
    return raw.decode(errors="replace").split("\0") if raw else []


def read_exe(pid: int) -> Optional[str]:
    """Real binary path of ``pid`` (``/proc/<pid>/exe``), if readable."""
    try:
        return os.readlink(PROC / str(pid) / "exe")
    except OSError:
        return None


def iter_pids() -> Iterator[int]:
    """PIDs of every visible process."""
    try:
        entries = list(PROC.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name.isdigit():
            yield int(entry.name)


def pid_alive(pid: int) -> bool:
    """Whether a process with this PID exists (zombies count as gone)."""
    return bool(read_argv(pid))
