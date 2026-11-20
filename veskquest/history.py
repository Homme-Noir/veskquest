"""Persistent list of recently launched and favorite games."""

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional


def default_history_file() -> Path:
    """Return the on-disk location of the recent/favorites list."""
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "veskquest" / "history.json"


@dataclass
class HistoryEntry:
    """A game that was launched before."""

    name: str
    path: str
    arguments: str = ""
    favorite: bool = False
    last_used: float = field(default_factory=time.time)
    duration_minutes: Optional[int] = None


class History:
    """Keeps favorites forever and the most recent non-favorite games."""

    MAX_RECENT = 10

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_history_file()
        self._entries: List[HistoryEntry] = self._read()

    def _read(self) -> List[HistoryEntry]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        entries: List[HistoryEntry] = []
        for item in raw if isinstance(raw, list) else []:
            try:
                entries.append(HistoryEntry(**item))
            except TypeError:
                continue
        return entries

    def _save(self) -> None:
        """Persist the list; failures are non-fatal."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = self.path.with_suffix(".tmp")
            tmp_file.write_text(
                json.dumps([asdict(e) for e in self._entries], indent=2), encoding="utf-8"
            )
            tmp_file.replace(self.path)
        except OSError:
            pass

    def entries(self) -> List[HistoryEntry]:
        """Favorites first, then the most recently used."""
        return sorted(self._entries, key=lambda e: (not e.favorite, -e.last_used))

    def find(self, path: str, arguments: str = "") -> Optional[HistoryEntry]:
        """Look up the entry for an executable, if it was launched before."""
        return next(
            (e for e in self._entries if e.path == path and e.arguments == arguments), None
        )

    def record(
        self,
        name: str,
        path: str,
        arguments: str = "",
        duration_minutes: Optional[int] = None,
    ) -> None:
        """Remember a launched game, moving it to the top of the list."""
        existing = self.find(path, arguments)
        if existing:
            existing.name = name
            existing.last_used = time.time()
            if duration_minutes:
                existing.duration_minutes = duration_minutes
        else:
            self._entries.append(
                HistoryEntry(name, path, arguments, duration_minutes=duration_minutes)
            )

        recent = [e for e in self.entries() if not e.favorite]
        for stale in recent[self.MAX_RECENT:]:
            self._entries.remove(stale)
        self._save()

    def set_duration(self, entry: HistoryEntry, minutes: int) -> None:
        """Remember how long this game's quest needs."""
        entry.duration_minutes = minutes
        self._save()

    def toggle_favorite(self, entry: HistoryEntry) -> bool:
        """Flip the favorite flag of an entry and return the new state."""
        entry.favorite = not entry.favorite
        self._save()
        return entry.favorite
