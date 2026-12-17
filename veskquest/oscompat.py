"""Everything that differs between Linux and Windows, in one place.

Other modules ask this one instead of checking ``sys.platform`` themselves,
so supporting another OS means changing a single file.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
# True when running as the bundled executable (PyInstaller), not from source.
FROZEN = bool(getattr(sys, "frozen", False))


def machine() -> str:
    """CPU architecture name used in file names (x86_64, aarch64)."""
    name = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(name, name)


def stub_name() -> str:
    """File name of the hook stub for this OS and CPU."""
    if IS_WINDOWS:
        return f"vq-stub-windows-{machine()}.exe"
    return f"vq-stub-linux-{machine()}"


def resource_dir() -> Path:
    """Folder holding files shipped with veskquest (inside the executable when frozen)."""
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "veskquest"
    return Path(__file__).resolve().parent


def detached_kwargs() -> Dict[str, Any]:
    """Popen arguments that let a child outlive this process, with no console window."""
    base: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if IS_WINDOWS:
        flags = 0
        for name in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            flags |= getattr(subprocess, name, 0)
        # DETACHED_PROCESS and CREATE_NO_WINDOW are exclusive; keep DETACHED_PROCESS.
        flags &= ~getattr(subprocess, "CREATE_NO_WINDOW", 0)
        base["creationflags"] = flags
    else:
        base["start_new_session"] = True
    return base


def hidden_window_kwargs() -> Dict[str, Any]:
    """Popen arguments for a short helper command that must not flash a console."""
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def suspended_seconds() -> float:
    """Total time this computer has spent asleep since boot (0 when unknown).

    Hooks count only awake time, so after a sleep their wall-clock end time
    moves later by however long the computer slept. veskquest records this
    value when a hook starts and compares it later to show the true time left.
    """
    if IS_LINUX and hasattr(time, "CLOCK_BOOTTIME"):
        return max(0.0, time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic())
    if IS_WINDOWS:
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            unbiased = ctypes.c_ulonglong(0)
            kernel32.QueryUnbiasedInterruptTime(ctypes.byref(unbiased))
            return max(0.0, kernel32.GetTickCount64() / 1000 - unbiased.value / 1e7)
        except (AttributeError, OSError):
            return 0.0
    return 0.0


def launched_by_double_click() -> bool:
    """Whether this is a Windows executable started from Explorer (its own console)."""
    if not (IS_WINDOWS and FROZEN):
        return False
    try:
        process_list = (ctypes.c_uint * 4)()
        count = ctypes.windll.kernel32.GetConsoleProcessList(process_list, 4)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False
    return count <= 2  # this program (and its PyInstaller loader) own the console


def local_app_data() -> Optional[Path]:
    """%LOCALAPPDATA% on Windows."""
    value = os.environ.get("LOCALAPPDATA")
    return Path(value) if value else None
