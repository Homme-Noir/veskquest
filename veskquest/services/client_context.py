"""The Discord client veskquest works with, refreshed on demand."""

from __future__ import annotations

from typing import List, Optional

from ..infra import clients
from ..infra.clients import ClientStatus
from ..infra.detection import BundledDatabase, DetectionMonitor, find_database_file
from ..paths import AppPaths


class ClientContext:
    """Installed/running clients, the chosen one, its detection checks and games list."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self.statuses: List[ClientStatus] = []
        self.client: Optional[ClientStatus] = None
        self.monitor = DetectionMonitor([], paths)
        self.bundled = BundledDatabase(None, paths.cache_dir)
        self.refresh()

    def refresh(self) -> None:
        """Re-read which clients are installed and running."""
        self.statuses = clients.get_statuses()
        self.client = clients.primary(self.statuses)
        self.monitor.statuses = self.statuses
        path = find_database_file(self.client) if self.client else None
        if self.bundled.path != path:
            self.bundled = BundledDatabase(path, self.paths.cache_dir)

    @property
    def name(self) -> str:
        """Name of the chosen client, for messages."""
        return self.client.spec.name if self.client else "your Discord client"

    @property
    def is_vesktop(self) -> bool:
        """Whether the chosen client is Vesktop (log-based detection checks)."""
        return self.client is not None and self.client.spec.key == "vesktop"
