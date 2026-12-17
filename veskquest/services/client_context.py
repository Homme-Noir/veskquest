"""The Discord app veskquest works with, refreshed on demand."""

from __future__ import annotations

from typing import List, Optional

from ..domain.executables import is_windows_executable
from ..infra import clients
from ..infra.clients import ClientStatus
from ..infra.hooks import STYLE_COPY
from ..oscompat import IS_LINUX
from ..paths import AppPaths


class ClientContext:
    """Installed/running Discord builds, the chosen one, and how hooks should look to it."""

    # Linux only: how Windows (.exe) entries are imitated. A plain stub at
    # <sandbox>/games/<exe path> is both detected and credited by the official
    # Discord app (tested Dec 2026). The fake-Wine layout (STYLE_WINE) was
    # detected but never credited, so it is no longer used by default.
    LINUX_WINDOWS_STYLE = STYLE_COPY

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self.statuses: List[ClientStatus] = []
        self.client: Optional[ClientStatus] = None
        self.unsupported_running: List[str] = []
        self.refresh()

    def refresh(self) -> None:
        """Re-read which Discord builds are installed and running."""
        self.statuses = clients.get_statuses()
        self.client = clients.primary(self.statuses)
        self.unsupported_running = clients.running_unsupported_clients()

    def hook_style(self, exe_path: str, os_name: str = "") -> str:
        """How a hook for this executable must look to be detected."""
        if IS_LINUX and is_windows_executable(exe_path, os_name):
            return self.LINUX_WINDOWS_STYLE
        return STYLE_COPY

    @property
    def name(self) -> str:
        """Name of the chosen Discord build, for messages."""
        return self.client.spec.name if self.client else "Discord"
