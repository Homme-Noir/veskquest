"""Checking what the client actually detected, and which games it can detect at all.

Detection can be confirmed three ways:

* **Vesktop's own detector** (Vesktop 1.7+): Vesktop replaced arRPC with a
  native module (``game-detection-<arch>.node`` inside ``app.asar``). veskquest
  extracts a copy, loads it in Node with Vesktop's games list, and asks which
  processes it matches. Needs ``node``; changes nothing in Discord.
* **State file** (Equibop / arrpc-bun) lists every detected activity with
  its PID. Works without restarting anything.
* **Log** (Vesktop before 1.7): arRPC prints ``detected game! <name>`` to the
  client's standard output, which veskquest can only read when it started
  the client.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from ..paths import AppPaths
from .clients import ClientStatus
from .hooks import Hook
from .jsonstore import read_json, write_json_atomic

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
DETECTED_LINE = re.compile(r"(detected|lost) game!\s+(.+?)\s*$")


@dataclass
class _LogFollower:
    """Reads only what was appended to a log since the last call."""

    path: Path
    offset: int = 0
    pending: str = ""
    games: Set[str] = field(default_factory=set)

    def update(self) -> Set[str]:
        """Games arRPC currently reports as detected in this log."""
        try:
            size = self.path.stat().st_size
            if size < self.offset:  # truncated: the client was restarted
                self.offset, self.pending, self.games = 0, "", set()
            with open(self.path, "rb") as log:
                log.seek(self.offset)
                chunk = log.read()
        except OSError:
            return self.games
        self.offset += len(chunk)
        text = self.pending + chunk.decode("utf-8", errors="replace")
        lines = text.split("\n")
        self.pending = lines.pop()  # incomplete last line
        for line in lines:
            match = DETECTED_LINE.search(ANSI_ESCAPE.sub("", line))
            if match:
                name = match.group(2).lower()
                if match.group(1) == "detected":
                    self.games.add(name)
                else:
                    self.games.discard(name)
        return self.games


# --- Vesktop 1.7+ native detector ------------------------------------------------

NODE_PROBE = r"""
const fs = require("fs");
const detector = require(process.argv[1]);
detector.setDetectableDatabase(JSON.parse(fs.readFileSync(process.argv[2], "utf8")));
Promise.resolve(detector.getRunningGames()).then(games => {
    process.stdout.write(JSON.stringify(games.map(g => ({ pid: g.pid, id: g.id, name: g.name }))));
});
"""
ARCH_NAMES = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}


def read_asar_index(asar: Path) -> Optional[Dict[str, Any]]:
    """The JSON file index at the start of an Electron ``.asar`` archive."""
    try:
        with open(asar, "rb") as handle:
            head = handle.read(16)
            json_size = struct.unpack("<I", head[12:16])[0]
            index = json.loads(handle.read(json_size))
    except (OSError, ValueError, struct.error):
        return None
    return index if isinstance(index, dict) else None


def extract_asar_file(asar: Path, parts: List[str], destination: Path) -> bool:
    """Copy one packed file out of ``asar``. Returns False if it isn't there."""
    index = read_asar_index(asar)
    entry: Any = index
    for part in parts:
        if not isinstance(entry, dict) or part not in entry.get("files", {}):
            return False
        entry = entry["files"][part]
    if not isinstance(entry, dict) or "offset" not in entry or entry.get("unpacked"):
        return False
    try:
        with open(asar, "rb") as handle:
            header_size = struct.unpack("<I", handle.read(8)[4:8])[0]
            handle.seek(8 + header_size + int(entry["offset"]))
            data = handle.read(int(entry["size"]))
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_name(destination.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, destination)
    except (OSError, ValueError, struct.error):
        return False
    return True


@dataclass
class NativeGameDetector:
    """Vesktop's native game detector, run outside Vesktop to see what it matches."""

    asar: Path
    database: Path
    cache_dir: Path
    node: Optional[str] = None
    _module: Optional[Path] = field(default=None, repr=False)
    _cached_at: float = field(default=0.0, repr=False)
    _cached: Optional[Set[int]] = field(default=None, repr=False)

    CACHE_SECONDS = 1.5

    @staticmethod
    def module_parts() -> List[str]:
        """Location of the detector for this CPU inside ``app.asar``."""
        arch = ARCH_NAMES.get(platform.machine().lower(), platform.machine().lower())
        return ["static", "dist", f"game-detection-{arch}.node"]

    @classmethod
    def for_asar(
        cls, asar: Optional[Path], config_dir: Path, cache_dir: Path
    ) -> Optional["NativeGameDetector"]:
        """The detector if this client ships one, else None (it uses arRPC)."""
        if asar is None or not asar.is_file():
            return None
        index = read_asar_index(asar)
        entry: Any = index
        for part in cls.module_parts():
            entry = entry.get("files", {}).get(part) if isinstance(entry, dict) else None
        if not isinstance(entry, dict):
            return None
        database = config_dir / "sessionData" / "arrpc-detectable-db.json"
        return cls(asar, database, cache_dir, shutil.which("node"))

    @property
    def can_check(self) -> bool:
        """Whether detection can be confirmed (needs Node and Vesktop's games list)."""
        return self.node is not None and self.database.is_file()

    def _module_path(self) -> Optional[Path]:
        if self._module is not None and self._module.is_file():
            return self._module
        try:
            stat = self.asar.stat()
        except OSError:
            return None
        name = f"game-detection-{stat.st_size}-{stat.st_mtime_ns}.node"
        module = self.cache_dir / name
        if not module.is_file() and not extract_asar_file(self.asar, self.module_parts(), module):
            return None
        self._module = module
        return module

    def detected_pids(self) -> Optional[Set[int]]:
        """PIDs the detector currently matches to a game, or None if it can't be asked."""
        if not self.can_check:
            return None
        if self._cached is not None and time.time() - self._cached_at < self.CACHE_SECONDS:
            return self._cached
        module = self._module_path()
        if module is None or self.node is None:
            return None
        try:
            result = subprocess.run(
                [self.node, "-e", NODE_PROBE, str(module), str(self.database)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            games = json.loads(result.stdout) if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            games = None
        if not isinstance(games, list):
            return None
        self._cached = {g["pid"] for g in games if isinstance(g, dict) and isinstance(g.get("pid"), int)}
        self._cached_at = time.time()
        return self._cached


class DetectionMonitor:
    """Tells whether arRPC has picked up a hook."""

    STATE_FILE_MAX_INDEX = 9
    STATE_FILE_STALE_SECONDS = 60

    def __init__(
        self,
        statuses: List[ClientStatus],
        paths: AppPaths,
        state_dir: Optional[Path] = None,
    ) -> None:
        self.statuses = statuses
        self.paths = paths
        self.state_dir = state_dir
        self.native: Optional[NativeGameDetector] = None
        self._followers: Dict[Path, _LogFollower] = {}

    # --- state files (arrpc-bun) -----------------------------------------

    def _state_files(self) -> List[dict]:
        state_dir = self.state_dir or Path(tempfile.gettempdir())
        found: List[dict] = []
        for idx in range(self.STATE_FILE_MAX_INDEX + 1):
            path = state_dir / f"arrpc-state-{idx}"
            try:
                if path.stat().st_uid != os.getuid():
                    continue
            except OSError:
                continue
            content = read_json(path)
            if not isinstance(content, dict):
                continue
            stamp = content.get("timestamp")
            if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
                continue
            if time.time() - stamp / 1000 < self.STATE_FILE_STALE_SECONDS:
                found.append(content)
        return found

    def _state_pids(self) -> Optional[Set[int]]:
        files = self._state_files()
        if not files:
            return None
        pids: Set[int] = set()
        for content in files:
            activities = content.get("activities")
            for activity in activities if isinstance(activities, list) else []:
                pid = activity.get("pid") if isinstance(activity, dict) else None
                if isinstance(pid, int):
                    pids.add(pid)
        return pids

    # --- logs (clients launched by veskquest) ----------------------------

    def _active_logs(self) -> List[Path]:
        logs: List[Path] = []
        for status in self.statuses:
            record = read_json(self.paths.client_launch_record(status.spec.key))
            launched = record.get("pid") if isinstance(record, dict) else None
            log_file = self.paths.client_log(status.spec.key)
            if status.pid is not None and launched == status.pid and log_file.is_file():
                logs.append(log_file)
        return logs

    def _logged_games(self) -> Optional[Set[str]]:
        logs = self._active_logs()
        if not logs:
            return None
        games: Set[str] = set()
        for log_file in logs:
            follower = self._followers.setdefault(log_file, _LogFollower(log_file))
            games |= follower.update()
        return games

    # --- public ---------------------------------------------------------

    @property
    def method(self) -> Optional[str]:
        """How detection is being checked, or None when it can't be."""
        if self.native is not None and self.native.can_check:
            return "Vesktop's game detector"
        if self._state_files():
            return "arRPC state file"
        if self._active_logs():
            return "client log (started by veskquest)"
        return None

    def is_detected(self, hook: Hook) -> Optional[bool]:
        """True/False when known, None when detection can't be checked."""
        if self.native is not None and self.native.can_check:
            native = self.native.detected_pids()
            if native is not None:
                return hook.pid in native
        pids = self._state_pids()
        if pids is not None and hook.pid in pids:
            return True
        games = self._logged_games()
        if games is not None and hook.name.lower() in games:
            return True
        if pids is None and games is None:
            return None
        if pids is None and hook.name == hook.executable:
            # Log mode matches by game name, which manual hooks don't have.
            return None
        return False

    def wait_for(self, hook: Hook, timeout: float = 12.0) -> Optional[bool]:
        """Wait up to ``timeout`` seconds for arRPC to detect the hook."""
        deadline = time.time() + timeout
        result = self.is_detected(hook)
        while result is False and time.time() < deadline and hook.is_running:
            time.sleep(0.5)
            result = self.is_detected(hook)
        return result


# --- bundled games database ----------------------------------------------------


class BundledDatabase:
    """The detectable games list compiled into a client's arRPC.

    arRPC only matches games from this bundled copy, which can be older
    than Discord's live list. It is stored as JS source (minified or not)
    inside the client, so executable names and app IDs are pulled out by
    pattern, and the result is cached per file version.
    """

    EXE_PATTERN = re.compile(rb'"?name"?\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"?os"?\s*:\s*"')
    ID_PATTERN = re.compile(rb'\bid"?\s*:\s*"(\d{6,})"\s*,\s*"?name"?\s*:\s*"')

    def __init__(self, path: Optional[Path], cache_dir: Path) -> None:
        self.path = path
        self.cache_dir = cache_dir
        self._executables: Optional[Set[str]] = None
        self._app_ids: Optional[Set[str]] = None

    @property
    def available(self) -> bool:
        """Whether the bundled database could be located."""
        return self.path is not None and self.path.is_file()

    def _cache_file(self, path: Path) -> Path:
        stat = path.stat()
        key = f"{path}:{stat.st_size}:{stat.st_mtime_ns}"
        return self.cache_dir / f"bundled-{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"

    def _load(self) -> None:
        if self._executables is not None or self.path is None or not self.available:
            return
        try:
            cache_file = self._cache_file(self.path)
        except OSError:
            return
        cached = read_json(cache_file)
        if (
            isinstance(cached, dict)
            and isinstance(cached.get("executables"), list)
            and isinstance(cached.get("ids"), list)
        ):
            self._executables = {str(e) for e in cached["executables"]}
            self._app_ids = {str(i) for i in cached["ids"]}
            return
        try:
            data = self.path.read_bytes()
        except OSError:
            return
        if self.path.suffix == ".json":
            self._load_json(data)
        else:
            self._executables = {
                m.decode(errors="replace").lower().replace("\\\\", "/").lstrip(">")
                for m in self.EXE_PATTERN.findall(data)
            }
            self._app_ids = {m.decode() for m in self.ID_PATTERN.findall(data)}
        if self._executables is None or self._app_ids is None:
            return
        write_json_atomic(
            cache_file,
            {"executables": sorted(self._executables), "ids": sorted(self._app_ids)},
            indent=None,
        )

    def _load_json(self, data: bytes) -> None:
        """Read a plain JSON copy of Discord's list (what Vesktop 1.7+ keeps)."""
        try:
            apps = json.loads(data)
        except ValueError:
            return
        if not isinstance(apps, list):
            return
        exes: Set[str] = set()
        ids: Set[str] = set()
        for app in apps:
            if not isinstance(app, dict):
                continue
            ids.add(str(app.get("id")))
            for exe in app.get("executables") or []:
                if isinstance(exe, dict) and isinstance(exe.get("name"), str):
                    exes.add(exe["name"].lower().replace("\\", "/").lstrip(">"))
        self._executables, self._app_ids = exes, ids

    def knows_executable(self, exe_path: str) -> Optional[bool]:
        """Whether arRPC can match this executable path (None if unknown)."""
        self._load()
        if self._executables is None:
            return None
        return exe_path.lower() in self._executables

    def knows_app(self, app_id: object) -> Optional[bool]:
        """Whether this Discord application ID is in the bundled list."""
        self._load()
        if self._app_ids is None:
            return None
        return str(app_id) in self._app_ids


def find_database_file(status: ClientStatus) -> Optional[Path]:
    """Locate the file holding the client's bundled games list."""
    candidates = [Path(p) for p in status.spec.database_files]
    if status.pid is not None:
        try:
            exe_dir = Path(os.readlink(f"/proc/{status.pid}/exe")).parent
            candidates += [exe_dir / "resources" / "app.asar", exe_dir / "app.asar"]
        except OSError:
            pass
    return next((path for path in candidates if path.is_file()), None)
