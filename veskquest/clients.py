"""Discord clients with a built-in arRPC server: detection, launch and checks.

Supported clients:

* **Vesktop** — bundles the original arRPC (matches on argv[0]).
* **Equibop** — a Vesktop fork that runs ``arrpc-bun`` as its own process
  (matches on ``/proc/<pid>/exe``) and writes ``arrpc-state-N`` files.

Detection can be confirmed two ways:

* **State file** (Equibop / arrpc-bun): lists every detected activity with
  its PID. Works without restarting anything.
* **Log** (Vesktop): arRPC prints ``detected game! <name>`` to the client's
  standard output, which veskquest can only read when it started the client.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple

from .spoofer import ActiveProcess, _read_argv, default_run_dir


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _cache_home() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def _vesktop_rich_presence(settings: dict) -> Optional[bool]:
    # Vesktop treats a missing key as disabled.
    return bool(settings.get("arRPC", False))


def _equibop_rich_presence(settings: dict) -> Optional[bool]:
    if settings.get("arRPCDisabled"):
        return False
    if settings.get("arRPC"):
        return True
    # Built-in server off: Equibop then relies on an external arRPC.
    return None


@dataclass(frozen=True)
class ClientSpec:
    """How to find, check and launch one Discord client."""

    key: str
    name: str
    binaries: Tuple[str, ...]
    native_paths: Tuple[str, ...]
    # Matched against the basename of argv[0], or an ``app.asar`` path in argv[1].
    process_marker: str
    config_dir: str
    rich_presence: Callable[[dict], Optional[bool]]
    rich_presence_hint: str
    # Files that contain the detectable games list arRPC actually uses.
    database_files: Tuple[str, ...]
    flatpak_id: Optional[str] = None


CLIENTS: Tuple[ClientSpec, ...] = (
    ClientSpec(
        key="vesktop",
        name="Vesktop",
        binaries=("vesktop",),
        native_paths=("/opt/vesktop/vesktop", "/usr/lib/vesktop/vesktop"),
        process_marker="vesktop",
        config_dir="vesktop",
        rich_presence=_vesktop_rich_presence,
        rich_presence_hint="Settings > Vesktop Settings > Rich Presence",
        database_files=(
            "/opt/vesktop/resources/app.asar",
            "/usr/lib/vesktop/app.asar",
            "/usr/lib/vesktop/resources/app.asar",
            "/usr/share/vesktop/app.asar",
        ),
        flatpak_id="dev.vencord.Vesktop",
    ),
    ClientSpec(
        key="equibop",
        name="Equibop",
        binaries=("equibop",),
        native_paths=("/usr/lib/equibop/equibop", "/opt/Equibop/equibop", "/opt/equibop/equibop"),
        process_marker="equibop",
        config_dir="equibop",
        rich_presence=_equibop_rich_presence,
        rich_presence_hint="Settings > Equibop Settings > Rich Presence (built-in arRPC)",
        database_files=(
            "/usr/lib/equibop/arrpc/arrpc",
            "/opt/Equibop/resources/arrpc/arrpc",
            "/usr/lib/equibop/app.asar",
        ),
    ),
)


@dataclass
class ClientStatus:
    """Snapshot of one client's installation and runtime state."""

    spec: ClientSpec
    install: Optional[str]  # "native", "flatpak" or None
    command: Optional[List[str]]
    pid: Optional[int]
    rich_presence: Optional[bool]  # None when unknown

    @property
    def running(self) -> bool:
        """Whether the client's main process is running."""
        return self.pid is not None

    @property
    def ready(self) -> bool:
        """Whether dummy processes started now will be detected."""
        return self.install == "native" and self.running and self.rich_presence is True

    def problems(self) -> List[str]:
        """Human readable list of things preventing detection."""
        name = self.spec.name
        issues: List[str] = []
        if self.install is None:
            issues.append(f"{name} is not installed (or not found in PATH).")
        elif self.install == "flatpak":
            issues.append(
                f"Flatpak {name} runs in its own process sandbox and cannot see "
                "games started outside it. Install the native package instead "
                "(e.g. from your distro, .deb, .rpm or AppImage)."
            )
        if self.install and not self.running:
            issues.append(f"{name} is not running.")
        if self.rich_presence is False:
            issues.append(
                f"Rich Presence (arRPC) is disabled. Enable it in {name}: "
                f"{self.spec.rich_presence_hint}, then restart {name}."
            )
        return issues


def find_install(spec: ClientSpec) -> Tuple[Optional[str], Optional[List[str]]]:
    """Locate a client.

    Returns:
        tuple: (install kind, launch command) or (None, None).
    """
    for binary in spec.binaries:
        found = shutil.which(binary)
        if found:
            return "native", [found]
    for path in spec.native_paths:
        if os.access(path, os.X_OK):
            return "native", [path]
    flatpak = shutil.which("flatpak")
    if spec.flatpak_id and flatpak:
        result = subprocess.run(
            [flatpak, "info", spec.flatpak_id],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode == 0:
            return "flatpak", [flatpak, "run", spec.flatpak_id]
    return None, None


def is_main_process(spec: ClientSpec, argv: List[str]) -> bool:
    """Whether ``argv`` belongs to the client's main (non helper) process."""
    if not argv or not argv[0] or any(arg.startswith("--type=") for arg in argv[1:]):
        return False
    if Path(argv[0]).name.lower() == spec.process_marker:
        return True
    # Clients run by a system Electron: "electron43 /usr/lib/equibop/app.asar ..."
    return (
        len(argv) > 1
        and argv[1].endswith(".asar")
        and spec.process_marker in argv[1].lower()
    )


def find_main_pid(spec: ClientSpec) -> Optional[int]:
    """Return the PID of the client's main process, if it is running."""
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and is_main_process(spec, _read_argv(int(entry.name))):
            return int(entry.name)
    return None


def read_settings(spec: ClientSpec) -> Optional[dict]:
    """The client's own settings.json, or None when it can't be read."""
    paths = [_config_home() / spec.config_dir / "settings.json"]
    if spec.flatpak_id:
        flatpak_config = Path.home() / ".var" / "app" / spec.flatpak_id / "config"
        paths.append(flatpak_config / spec.config_dir / "settings.json")
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    return None


def read_rich_presence(spec: ClientSpec) -> Optional[bool]:
    """Read whether the client's built-in arRPC is enabled."""
    settings = read_settings(spec)
    return spec.rich_presence(settings) if settings is not None else None


def get_status(spec: ClientSpec) -> ClientStatus:
    """Collect one client's installation and runtime state."""
    install, command = find_install(spec)
    return ClientStatus(
        spec=spec,
        install=install,
        command=command,
        pid=find_main_pid(spec),
        rich_presence=read_rich_presence(spec),
    )


def get_statuses() -> List[ClientStatus]:
    """Status of every supported client that is installed or running."""
    statuses = [get_status(spec) for spec in CLIENTS]
    return [s for s in statuses if s.install or s.running]


def primary(statuses: List[ClientStatus]) -> Optional[ClientStatus]:
    """The client veskquest should work with: ready, else running, else installed."""
    for check in (lambda s: s.ready, lambda s: s.running, lambda s: True):
        for status in statuses:
            if check(status):
                return status
    return None


# --- launching ---------------------------------------------------------------


def log_paths(spec: ClientSpec) -> Tuple[Path, Path]:
    """(log file, launch record) used when veskquest starts a client."""
    run_dir = default_run_dir()
    base = run_dir.with_name(f"{run_dir.name}-{spec.key}")
    return base.with_suffix(".log"), base.with_suffix(".launch.json")


def launch(status: ClientStatus) -> bool:
    """Start the client detached, capturing its output for detection checks.

    Returns:
        bool: True if a launch was attempted.
    """
    if not status.command:
        return False
    log_file, record = log_paths(status.spec)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "wb") as log:
        # The client must outlive veskquest; pylint requires a suppression here
        proc = subprocess.Popen(  # pylint: disable=consider-using-with
            status.command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    record.write_text(json.dumps({"pid": proc.pid, "started": time.time()}), encoding="utf-8")
    return True


def wait_for_start(spec: ClientSpec, timeout: float = 15.0) -> Optional[int]:
    """Wait until the client's main process appears; returns its PID."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pid = find_main_pid(spec)
        if pid is not None:
            return pid
        time.sleep(0.5)
    return None


def restart(status: ClientStatus) -> bool:
    """Quit the running client and start it again through veskquest.

    Returns:
        bool: True if the client was started again.
    """
    if status.pid is not None:
        try:
            os.kill(status.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.time() + 15
        while find_main_pid(status.spec) is not None and time.time() < deadline:
            time.sleep(0.3)
        if find_main_pid(status.spec) is not None:
            return False
    return launch(status)


# --- confirming detection ------------------------------------------------------

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
DETECTED_LINE = re.compile(r"(detected|lost) game!\s+(.+?)\s*$")


class DetectionMonitor:
    """Tells whether arRPC has picked up a hook."""

    STATE_FILE_MAX_INDEX = 9
    STATE_FILE_STALE_SECONDS = 60

    def __init__(self, statuses: List[ClientStatus]) -> None:
        self.statuses = statuses

    # state files (arrpc-bun)

    def _state_files(self) -> List[dict]:
        found: List[dict] = []
        for idx in range(self.STATE_FILE_MAX_INDEX + 1):
            path = Path(tempfile.gettempdir()) / f"arrpc-state-{idx}"
            try:
                if path.stat().st_uid != os.getuid():
                    continue
                content = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            stamp = content.get("timestamp", 0) / 1000 if isinstance(content, dict) else 0
            if time.time() - stamp < self.STATE_FILE_STALE_SECONDS:
                found.append(content)
        return found

    def _state_pids(self) -> Optional[Set[int]]:
        files = self._state_files()
        if not files:
            return None
        return {
            activity.get("pid")
            for content in files
            for activity in content.get("activities") or []
            if isinstance(activity, dict)
        }

    # logs (clients launched by veskquest)

    def _active_logs(self) -> List[Path]:
        logs: List[Path] = []
        for status in self.statuses:
            log_file, record = log_paths(status.spec)
            try:
                launched = json.loads(record.read_text(encoding="utf-8")).get("pid")
            except (OSError, ValueError, AttributeError):
                continue
            if status.pid is not None and launched == status.pid and log_file.is_file():
                logs.append(log_file)
        return logs

    def _logged_games(self) -> Optional[Set[str]]:
        logs = self._active_logs()
        if not logs:
            return None
        current: Set[str] = set()
        for log_file in logs:
            try:
                text = log_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in ANSI_ESCAPE.sub("", text).splitlines():
                match = DETECTED_LINE.search(line)
                if match:
                    name = match.group(2).lower()
                    (current.add if match.group(1) == "detected" else current.discard)(name)
        return current

    @property
    def method(self) -> Optional[str]:
        """How detection is being checked, or None when it can't be."""
        if self._state_files():
            return "arRPC state file"
        if self._active_logs():
            return "client log (started by veskquest)"
        return None

    def is_detected(self, hook: ActiveProcess) -> Optional[bool]:
        """True/False when known, None when detection can't be checked."""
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

    def wait_for(self, hook: ActiveProcess, timeout: float = 12.0) -> Optional[bool]:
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

    def __init__(self, path: Optional[Path] = None, cache_dir: Optional[Path] = None) -> None:
        self.path = path
        self.cache_dir = cache_dir or _cache_home() / "veskquest"
        self._executables: Optional[Set[str]] = None
        self._app_ids: Optional[Set[str]] = None

    @classmethod
    def for_client(cls, status: Optional[ClientStatus]) -> "BundledDatabase":
        """Database of the given client (empty/unknown when not found)."""
        return cls(find_database_file(status) if status else None)

    @property
    def available(self) -> bool:
        """Whether the bundled database could be located."""
        return self.path is not None and self.path.is_file()

    def _cache_file(self) -> Path:
        stat = self.path.stat()  # type: ignore[union-attr]
        key = f"{self.path}:{stat.st_size}:{stat.st_mtime_ns}"
        return self.cache_dir / f"bundled-{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"

    def _load(self) -> None:
        if self._executables is not None or not self.available:
            return
        try:
            cache_file = self._cache_file()
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            self._executables = set(cached["executables"])
            self._app_ids = set(cached["ids"])
            return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            data = self.path.read_bytes()  # type: ignore[union-attr]
        except OSError:
            self.path = None
            return
        self._executables = {
            m.decode(errors="replace").lower().replace("\\\\", "/").lstrip(">")
            for m in self.EXE_PATTERN.findall(data)
        }
        self._app_ids = {m.decode() for m in self.ID_PATTERN.findall(data)}
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {"executables": sorted(self._executables), "ids": sorted(self._app_ids)}
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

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
    candidates: List[Path] = []
    if status.pid is not None:
        try:
            exe_dir = Path(os.readlink(f"/proc/{status.pid}/exe")).parent
            candidates += [exe_dir / "resources" / "app.asar", exe_dir / "app.asar"]
        except OSError:
            pass
    candidates = [Path(p) for p in status.spec.database_files] + candidates
    for path in candidates:
        if path.is_file():
            return path
    return None
