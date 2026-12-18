"""Small persistent user settings."""

from __future__ import annotations

from pathlib import Path

from ..domain.durations import DEFAULT_DURATION_MINUTES
from ..infra.jsonstore import locked, read_json, write_json_atomic


class Settings:
    """Remembers the default duration and the extra-time choice between runs.

    Keys this version doesn't know about are kept when saving, so a newer
    or older veskquest sharing the file doesn't lose settings.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        data = read_json(path, default={})
        minutes = data.get("duration_minutes") if isinstance(data, dict) else None
        self.duration_minutes: int = DEFAULT_DURATION_MINUTES
        if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0:
            self.duration_minutes = minutes
        relaxed = data.get("relaxed") if isinstance(data, dict) else None
        # Random extra time per run and rests between queued games.
        self.relaxed: bool = relaxed if isinstance(relaxed, bool) else True

    def _save(self, key: str, value: object) -> None:
        with locked(self.path):
            data = read_json(self.path, default={})
            data = data if isinstance(data, dict) else {}
            data[key] = value
            write_json_atomic(self.path, data)

    def set_relaxed(self, relaxed: bool) -> None:
        """Turn the random extra time and rests on or off, and persist it."""
        self.relaxed = relaxed
        self._save("relaxed", relaxed)

    def set_duration(self, minutes: int) -> None:
        """Change and persist the default duration; failures are non-fatal."""
        if minutes <= 0:
            raise ValueError("Duration must be a positive number of minutes.")
        self.duration_minutes = minutes
        self._save("duration_minutes", minutes)
