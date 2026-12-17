"""Read-only access to running processes, on Linux and Windows (via psutil)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterator, List, Optional

import psutil


@dataclass(frozen=True)
class ProcessInfo:
    """What veskquest needs to know about one process."""

    pid: int
    argv: List[str]
    exe: Optional[str]
    name: str


def _info(proc: "psutil.Process") -> Optional[ProcessInfo]:
    try:
        with proc.oneshot():
            if proc.status() == psutil.STATUS_ZOMBIE:
                return None
            argv = proc.cmdline()
            try:
                exe: Optional[str] = proc.exe() or None
            except (psutil.AccessDenied, OSError):
                exe = None
            return ProcessInfo(proc.pid, argv, exe, proc.name())
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return None


def iter_processes() -> Iterator[ProcessInfo]:
    """Every process this user can inspect."""
    for proc in psutil.process_iter():
        info = _info(proc)
        if info is not None:
            yield info


def get_process(pid: int) -> Optional[ProcessInfo]:
    """One process by PID, or None if it is gone (zombies count as gone)."""
    try:
        return _info(psutil.Process(pid))
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return None


def read_argv(pid: int) -> List[str]:
    """Command line of ``pid``; empty for gone or inaccessible processes."""
    info = get_process(pid)
    return info.argv if info else []


def read_exe(pid: int) -> Optional[str]:
    """Real binary path of ``pid``, if readable."""
    info = get_process(pid)
    return info.exe if info else None


def same_path(a: Optional[str], b: Optional[str]) -> bool:
    """Whether two paths name the same file (case-insensitive on Windows)."""
    if not a or not b:
        return False
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def terminate_tree(pid: int, timeout: float = 3.0) -> bool:
    """Stop a process and its children: terminate, then kill what remains.

    Returns:
        bool: True if the process was found.
    """
    try:
        parent = psutil.Process(pid)
        procs = [parent, *parent.children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    for proc in procs:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(procs, timeout=timeout)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    psutil.wait_procs(alive, timeout=1)
    return True
