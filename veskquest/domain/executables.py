"""Turning Discord's executable entries into safe paths inside the hook sandbox."""

from __future__ import annotations

from typing import Any, List, Mapping

from .models import GameExecutable

# Platforms whose executable entries Discord can match on Linux or Windows.
SUPPORTED_OS = frozenset({"win32", "linux", None})


def sanitize_executable_path(exe_name: str) -> str:
    """Normalize an executable path to a safe, lowercase relative path.

    Directory components are kept, because Discord matches on path suffixes
    (``_retail_/wow.exe``), but anything that could escape the sandbox
    (``..``, absolute paths) is dropped. Discord prefixes some names with
    ``>``, which Discord ignores too.

    Raises:
        ValueError: If nothing usable is left.
    """
    name = exe_name.strip().lstrip(">").replace("\\", "/")
    parts = [part.strip() for part in name.split("/")]
    parts = [part for part in parts if part and part not in {".", ".."} and "\0" not in part]
    if not parts:
        raise ValueError("Executable name is required and must be a valid filename.")
    return "/".join(parts).lower()


def is_windows_executable(path: str, os_name: str = "") -> bool:
    """Whether an entry describes a Windows program.

    Uses Discord's ``os`` field when known; otherwise (history, queue,
    names typed by hand) a ``.exe`` suffix decides.
    """
    if os_name in ("win32", "linux"):
        return os_name == "win32"
    return path.lower().endswith(".exe")


def looks_like_launcher(path: str) -> bool:
    """True for executables named like a launcher (e.g. ``marvelrivals_launcher.exe``).

    Discord's game list doesn't always flag these with ``is_launcher``, but
    the Discord app still ignores them: a hook named like a launcher runs
    and is never detected (seen with Marvel Rivals, Dec 2026).
    """
    return "launcher" in path.replace("\\", "/").rsplit("/", 1)[-1].lower()


def extract_executables(app: Mapping[str, Any]) -> List[GameExecutable]:
    """Usable executables from a Discord application entry, deduplicated.

    Launchers and macOS-only entries are skipped because Discord never
    matches them on Linux.
    """
    executables: List[GameExecutable] = []
    raw_list = app.get("executables")
    if not isinstance(raw_list, list):
        return executables

    seen = set()
    for item in raw_list:
        if not isinstance(item, Mapping) or item.get("is_launcher"):
            continue
        if item.get("os") not in SUPPORTED_OS or not isinstance(item.get("name"), str):
            continue
        try:
            path = sanitize_executable_path(item["name"])
        except ValueError:
            continue
        arguments = item.get("arguments")
        raw_os = item.get("os")
        os_name = raw_os if isinstance(raw_os, str) else ""
        entry = GameExecutable(path, arguments if isinstance(arguments, str) else "", os_name)
        if entry not in seen:
            seen.add(entry)
            executables.append(entry)
    return executables
