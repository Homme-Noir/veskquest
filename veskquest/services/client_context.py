"""The Discord client veskquest works with, refreshed on demand."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from ..domain.executables import is_windows_executable
from ..infra import clients
from ..infra.clients import ClientStatus
from ..infra.detection import BundledDatabase, DetectionMonitor, NativeGameDetector, find_database_file
from ..infra.hooks import STYLE_COPY, STYLE_WINE
from ..infra.procfs import read_exe
from ..paths import AppPaths


def find_asar(status: ClientStatus) -> Optional[Path]:
    """The client's ``app.asar``, if it can be found."""
    candidates = [Path(p) for p in status.spec.database_files if p.endswith(".asar")]
    if status.pid is not None:
        exe = read_exe(status.pid)
        if exe:
            exe_dir = Path(exe).parent
            candidates = [exe_dir / "resources" / "app.asar", exe_dir / "app.asar"] + candidates
    return next((path for path in candidates if path.is_file()), None)


def client_config_dir(status: ClientStatus) -> Path:
    """The client's own config directory (``~/.config/vesktop``)."""
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home / status.spec.config_dir


class ClientContext:
    """Installed/running clients, the chosen one, how it detects games, and its games list."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self.statuses: List[ClientStatus] = []
        self.client: Optional[ClientStatus] = None
        self.native: Optional[NativeGameDetector] = None
        self.monitor = DetectionMonitor([], paths)
        self.bundled = BundledDatabase(None, paths.cache_dir)
        self.refresh()

    def refresh(self) -> None:
        """Re-read which clients are installed and running, and how they detect games."""
        self.statuses = clients.get_statuses()
        self.client = clients.primary(self.statuses)
        self.native = None
        if self.client is not None:
            self.native = NativeGameDetector.for_asar(
                find_asar(self.client), client_config_dir(self.client), self.paths.cache_dir
            )
        self.monitor.statuses = self.statuses
        self.monitor.native = self.native
        path = self._database_path()
        if self.bundled.path != path:
            self.bundled = BundledDatabase(path, self.paths.cache_dir)

    def _database_path(self) -> Optional[Path]:
        """The games list the client really matches against."""
        if self.native is not None:
            # Vesktop 1.7+ downloads Discord's list itself; before its first run there is none.
            return self.native.database if self.native.database.is_file() else None
        return find_database_file(self.client) if self.client else None

    @property
    def uses_native_detector(self) -> bool:
        """Whether the client detects games with Vesktop's native module (Vesktop 1.7+)."""
        return self.native is not None

    def hook_style(self, exe_path: str, os_name: str = "") -> str:
        """How a hook for this executable must look to be detected by this client."""
        if self.uses_native_detector and is_windows_executable(exe_path, os_name):
            return STYLE_WINE
        return STYLE_COPY

    @property
    def name(self) -> str:
        """Name of the chosen client, for messages."""
        return self.client.spec.name if self.client else "your Discord client"

    @property
    def is_vesktop(self) -> bool:
        """Whether the chosen client is Vesktop."""
        return self.client is not None and self.client.spec.key == "vesktop"
