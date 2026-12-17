"""Recently launched and favorite games, persisted between runs."""

from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..domain.models import HistoryEntry
from ..infra.jsonstore import locked, read_json, write_json_atomic


class History:
    """Keeps favorites forever and the most recent non-favorite games.

    Saving merges with what's on disk under a lock, so two veskquest
    windows recording games at the same time don't overwrite each other.
    """

    MAX_RECENT = 10

    def __init__(self, path: Path) -> None:
        self.path = path
        self._entries: List[HistoryEntry] = self._read()

    def _read(self) -> List[HistoryEntry]:
        raw = read_json(self.path, default=[])
        items = raw if isinstance(raw, list) else []
        entries = [HistoryEntry.from_dict(item) for item in items]
        return [entry for entry in entries if entry is not None]

    def _save(self) -> None:
        """Persist the list; failures are non-fatal."""
        self._trim()
        write_json_atomic(self.path, [asdict(entry) for entry in self._entries])

    def _trim(self) -> None:
        recent = [entry for entry in self.entries() if not entry.favorite]
        for stale in recent[self.MAX_RECENT :]:
            self._entries.remove(stale)

    def entries(self) -> List[HistoryEntry]:
        """Favorites first, then the most recently used."""
        return sorted(self._entries, key=lambda e: (not e.favorite, -e.last_used))

    def find(self, path: str, arguments: str = "") -> Optional[HistoryEntry]:
        """The entry for an executable, if it was launched before."""
        return next((e for e in self._entries if e.path == path and e.arguments == arguments), None)

    def _update(
        self, path: str, arguments: str, change: Dict[str, Any], create_name: str = ""
    ) -> HistoryEntry:
        """Apply ``change`` to the entry on disk and in memory, creating it if asked."""
        with locked(self.path):
            self._entries = self._read()
            entry = self.find(path, arguments)
            if entry is None:
                entry = HistoryEntry(create_name or path, path, arguments)
                self._entries.append(entry)
            for key, value in change.items():
                setattr(entry, key, value)
            self._save()
        return entry

    def _next_timestamp(self) -> float:
        """Now, but always later than every entry so far.

        Windows' clock ticks about every 15 ms, so two games recorded in quick
        succession would otherwise tie and could swap places in the list.
        """
        latest = max((entry.last_used for entry in self._entries), default=0.0)
        return max(time.time(), latest + 0.001)

    def record(
        self,
        name: str,
        path: str,
        arguments: str = "",
        duration_minutes: Optional[int] = None,
    ) -> HistoryEntry:
        """Remember a launched game, moving it to the top of the list."""
        change: Dict[str, Any] = {"name": name, "last_used": self._next_timestamp()}
        if duration_minutes:
            change["duration_minutes"] = duration_minutes
        return self._update(path, arguments, change, create_name=name)

    def set_duration(self, entry: HistoryEntry, minutes: int) -> None:
        """Remember how long this game's quest needs."""
        entry.duration_minutes = minutes
        self._update(entry.path, entry.arguments, {"duration_minutes": minutes}, entry.name)

    def toggle_favorite(self, entry: HistoryEntry) -> bool:
        """Flip the favorite flag and return the new state."""
        entry.favorite = not entry.favorite
        self._update(entry.path, entry.arguments, {"favorite": entry.favorite}, entry.name)
        return entry.favorite
