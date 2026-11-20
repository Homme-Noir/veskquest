"""Discord clients with a built-in arRPC server: finding, checking and launching them.

Supported clients:

* **Vesktop** bundles the original arRPC inside its main process (matches on argv[0]).
* **Equibop** runs ``arrpc-bun`` as its own ``arrpc`` process (matches on
  ``/proc/<pid>/exe``) and writes ``arrpc-state-N`` files.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from ..paths import AppPaths
from .jsonstore import read_json, write_json_atomic
from .procfs import iter_pids, read_argv


def _vesktop_rich_presence(settings: dict) -> Optional[bool]:
    # Vesktop treats a missing key as disabled.
    return bool(settings.get("arRPC", False))


def _equibop_rich_presence(settings: dict) -> Optional[bool]:
    if settings.get("arRPCDisabled"):
        return False
    if settings.get("arRPC"):
        return True
    # Not decided by settings alone; the running server process decides.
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
    # Basename of a separate arRPC server process, when the client runs one.
    server_process: Optional[str] = None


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
        server_process="arrpc",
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
        """Whether hooks started now will be detected."""
        return self.install == "native" and self.running and self.rich_presence is True

    def problems(self) -> List[str]:
        """Plain-language list of things preventing detection."""
        name = self.spec.name
        issues: List[str] = []
        if self.install is None:
            issues.append(f"{name} is not installed (or not found in PATH).")
        elif self.install == "flatpak":
            issues.append(
                f"Flatpak {name} runs in its own process sandbox and can't see games "
                "started outside it. Install the native package instead (distro "
                "package, .deb, .rpm or AppImage)."
            )
        if self.install and not self.running:
            issues.append(f"{name} is not running.")
        if self.rich_presence is False:
            issues.append(
                f"Rich Presence (arRPC) is off. Turn it on in {name}: "
                f"{self.spec.rich_presence_hint}, then restart {name}."
            )
        elif self.rich_presence is None and self.running:
            issues.append(
                f"Can't tell whether {name}'s arRPC is on. If games don't show up, "
                f"check {self.spec.rich_presence_hint}."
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
        try:
            result = subprocess.run(
                [flatpak, "info", spec.flatpak_id],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None, None
        if result.returncode == 0:
            return "flatpak", [flatpak, "run", spec.flatpak_id]
    return None, None


def is_main_process(spec: ClientSpec, argv: List[str]) -> bool:
    """Whether ``argv`` belongs to the client's main (not helper) process."""
    if not argv or not argv[0] or any(arg.startswith("--type=") for arg in argv[1:]):
        return False
    if Path(argv[0]).name.lower() == spec.process_marker:
        return True
    # Clients run by a system Electron: "electron43 /usr/lib/equibop/app.asar ..."
    return len(argv) > 1 and argv[1].endswith(".asar") and spec.process_marker in argv[1].lower()


def is_server_process(spec: ClientSpec, argv: List[str]) -> bool:
    """Whether ``argv`` is the client's separate arRPC server."""
    if not spec.server_process or not argv:
        return False
    exe = argv[0].lower()
    return Path(exe).name == spec.server_process and spec.process_marker in exe


def find_main_pid(spec: ClientSpec) -> Optional[int]:
    """PID of the client's main process, if it is running."""
    for pid in iter_pids():
        if is_main_process(spec, read_argv(pid)):
            return pid
    return None


def server_running(spec: ClientSpec) -> bool:
    """Whether the client's separate arRPC server process is running."""
    return any(is_server_process(spec, read_argv(pid)) for pid in iter_pids())


def read_settings(spec: ClientSpec) -> Optional[dict]:
    """The client's own settings.json, or None when it can't be read."""
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    paths = [config_home / spec.config_dir / "settings.json"]
    if spec.flatpak_id:
        paths.append(
            Path.home() / ".var" / "app" / spec.flatpak_id / "config" / spec.config_dir / "settings.json"
        )
    for path in paths:
        if path.exists():
            data = read_json(path)
            return data if isinstance(data, dict) else None
    return None


def read_rich_presence(spec: ClientSpec, running: bool) -> Optional[bool]:
    """Whether the client's arRPC is on: from settings, else from its server process."""
    settings = read_settings(spec)
    decided = spec.rich_presence(settings) if settings is not None else None
    if decided is None and running and spec.server_process and server_running(spec):
        return True
    return decided


def get_status(spec: ClientSpec) -> ClientStatus:
    """Collect one client's installation and runtime state."""
    install, command = find_install(spec)
    pid = find_main_pid(spec)
    return ClientStatus(
        spec=spec,
        install=install,
        command=command,
        pid=pid,
        rich_presence=read_rich_presence(spec, pid is not None),
    )


def get_statuses() -> List[ClientStatus]:
    """Status of every supported client that is installed or running."""
    statuses = [get_status(spec) for spec in CLIENTS]
    return [status for status in statuses if status.install or status.running]


def primary(statuses: List[ClientStatus]) -> Optional[ClientStatus]:
    """The client to work with: ready, else running, else installed."""
    for check in (lambda s: s.ready, lambda s: s.running, lambda s: True):
        for status in statuses:
            if check(status):
                return status
    return None


# --- launching -------------------------------------------------------------------


def launch(status: ClientStatus, paths: AppPaths) -> bool:
    """Start the client detached, capturing its output for detection checks.

    Returns:
        bool: True if the client process was started.
    """
    if not status.command:
        return False
    log_file = paths.client_log(status.spec.key)
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "wb") as log:
            # The client must outlive veskquest; pylint wants a `with` otherwise.
            proc = subprocess.Popen(  # pylint: disable=consider-using-with
                status.command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except OSError:
        return False
    write_json_atomic(paths.client_launch_record(status.spec.key), {"pid": proc.pid, "started": time.time()})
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


def restart(status: ClientStatus, paths: AppPaths) -> bool:
    """Quit the running client and start it again through veskquest.

    Returns:
        bool: True if the client was started again.
    """
    if status.pid is not None:
        try:
            os.kill(status.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        deadline = time.time() + 15
        while find_main_pid(status.spec) is not None and time.time() < deadline:
            time.sleep(0.3)
        if find_main_pid(status.spec) is not None:
            return False
    return launch(status, paths)
