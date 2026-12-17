"""The official Discord desktop app: finding, checking and launching it.

Discord only credits "play" quests to its own desktop app, which detects
running games and reports quest progress itself. Browser-based clients
(Vesktop, Equibop, the web app) can't make quest progress, so they are
only recognized to explain that. See the README ("Why not Vesktop?").
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from ..oscompat import IS_WINDOWS, detached_kwargs, local_app_data
from .processes import iter_processes


@dataclass(frozen=True)
class ClientSpec:
    """How to find and launch one Discord build."""

    key: str
    name: str
    # Linux: commands on PATH and fixed install paths.
    linux_commands: Tuple[str, ...]
    linux_paths: Tuple[str, ...]
    flatpak_id: Optional[str]
    # Windows: folder under %LOCALAPPDATA% holding Update.exe, and the app's exe.
    windows_folder: str
    windows_exe: str
    # Lowercase process names of the app's processes, on either OS.
    process_names: Tuple[str, ...]


CLIENTS: Tuple[ClientSpec, ...] = (
    ClientSpec(
        key="discord",
        name="Discord",
        linux_commands=("discord",),
        linux_paths=("/opt/discord/Discord", "/usr/share/discord/Discord"),
        flatpak_id="com.discordapp.Discord",
        windows_folder="Discord",
        windows_exe="Discord.exe",
        process_names=("discord", "discord.exe"),
    ),
    ClientSpec(
        key="discord-ptb",
        name="Discord PTB",
        linux_commands=("discord-ptb",),
        linux_paths=("/opt/discord-ptb/DiscordPTB",),
        flatpak_id=None,
        windows_folder="DiscordPTB",
        windows_exe="DiscordPTB.exe",
        process_names=("discordptb", "discordptb.exe"),
    ),
    ClientSpec(
        key="discord-canary",
        name="Discord Canary",
        linux_commands=("discord-canary",),
        linux_paths=("/opt/discord-canary/DiscordCanary",),
        flatpak_id="com.discordapp.DiscordCanary",
        windows_folder="DiscordCanary",
        windows_exe="DiscordCanary.exe",
        process_names=("discordcanary", "discordcanary.exe"),
    ),
)

# Clients that can't progress play quests; recognized only to warn about them.
UNSUPPORTED_CLIENTS = {"vesktop": "Vesktop", "equibop": "Equibop", "armcord": "ArmCord", "legcord": "Legcord"}


@dataclass
class ClientStatus:
    """Snapshot of one Discord build's installation and runtime state."""

    spec: ClientSpec
    install: Optional[str]  # "native", "flatpak" or None
    command: Optional[List[str]]
    pid: Optional[int]

    @property
    def running(self) -> bool:
        """Whether the app's main process is running."""
        return self.pid is not None

    @property
    def ready(self) -> bool:
        """Whether hooks started now can be detected."""
        return self.install == "native" and self.running

    def problems(self) -> List[str]:
        """Plain-language list of things preventing quest progress."""
        name = self.spec.name
        issues: List[str] = []
        if self.install is None:
            issues.append(f"{name} is not installed.")
        elif self.install == "flatpak":
            issues.append(
                f"Flatpak {name} runs in a sandbox that can't see games started outside it. "
                "Install the native package instead (e.g. `sudo pacman -S discord`)."
            )
        if self.install and not self.running:
            issues.append(f"{name} is not running. Start it and log in.")
        return issues


def _find_linux(spec: ClientSpec) -> Tuple[Optional[str], Optional[List[str]]]:
    for command in spec.linux_commands:
        found = shutil.which(command)
        if found:
            return "native", [found]
    for path in spec.linux_paths:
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


def _find_windows(spec: ClientSpec) -> Tuple[Optional[str], Optional[List[str]]]:
    base = local_app_data()
    if base is None:
        return None, None
    updater = base / spec.windows_folder / "Update.exe"
    if updater.is_file():
        return "native", [str(updater), "--processStart", spec.windows_exe]
    return None, None


def find_install(spec: ClientSpec) -> Tuple[Optional[str], Optional[List[str]]]:
    """Locate a Discord build.

    Returns:
        tuple: (install kind, launch command) or (None, None).
    """
    return _find_windows(spec) if IS_WINDOWS else _find_linux(spec)


def _process_matches(spec: ClientSpec, name: str, exe: Optional[str]) -> bool:
    candidates = {name.lower()}
    if exe:
        candidates.add(Path(exe).name.lower())
    return any(candidate in spec.process_names for candidate in candidates)


def find_main_pid(spec: ClientSpec) -> Optional[int]:
    """PID of the app's main process (the oldest one with its name), if running."""
    pids = [
        info.pid
        for info in iter_processes()
        if _process_matches(spec, info.name, info.exe)
        and not any(arg.startswith("--type=") for arg in info.argv[1:])
    ]
    return min(pids) if pids else None


def running_unsupported_clients() -> List[str]:
    """Names of browser-based clients that are running (they can't progress quests)."""
    found = set()
    for info in iter_processes():
        # The process name, its binary, or an app.asar path for clients run by a system Electron.
        texts = [info.name.lower(), (info.exe or "").lower()]
        texts += [arg.lower() for arg in info.argv[:2] if arg.endswith(".asar")]
        for key, label in UNSUPPORTED_CLIENTS.items():
            if any(key in text for text in texts):
                found.add(label)
    return sorted(found)


def get_status(spec: ClientSpec) -> ClientStatus:
    """Collect one build's installation and runtime state."""
    install, command = find_install(spec)
    return ClientStatus(spec=spec, install=install, command=command, pid=find_main_pid(spec))


def get_statuses() -> List[ClientStatus]:
    """Status of every Discord build that is installed or running."""
    statuses = [get_status(spec) for spec in CLIENTS]
    return [status for status in statuses if status.install or status.running]


def primary(statuses: List[ClientStatus]) -> Optional[ClientStatus]:
    """The build to work with: ready, else running, else installed."""
    for check in (lambda s: s.ready, lambda s: s.running, lambda s: True):
        for status in statuses:
            if check(status):
                return status
    return None


def launch(status: ClientStatus) -> bool:
    """Start the app detached. Returns True if it was started."""
    if not status.command:
        return False
    try:
        # Discord must outlive veskquest; pylint wants a `with` otherwise.
        subprocess.Popen(status.command, **detached_kwargs())  # pylint: disable=consider-using-with
    except OSError:
        return False
    return True


def wait_for_start(spec: ClientSpec, timeout: float = 30.0) -> Optional[int]:
    """Wait until the app's main process appears; returns its PID."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pid = find_main_pid(spec)
        if pid is not None:
            return pid
        time.sleep(0.5)
    return None
