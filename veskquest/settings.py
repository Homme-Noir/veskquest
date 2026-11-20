"""Small persistent user settings."""

import json
from pathlib import Path
from typing import Optional

from .history import default_history_file

DEFAULT_DURATION_MINUTES = 30


def default_settings_file() -> Path:
    """Return the on-disk location of the settings file."""
    return default_history_file().with_name("settings.json")


class Settings:
    """Remembers the default hook duration between runs."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_settings_file()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        minutes = data.get("duration_minutes") if isinstance(data, dict) else None
        valid = isinstance(minutes, int) and minutes > 0
        self.duration_minutes: int = minutes if valid else DEFAULT_DURATION_MINUTES

    def set_duration(self, minutes: int) -> None:
        """Change and persist the default duration; failures are non-fatal."""
        self.duration_minutes = minutes
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps({"duration_minutes": minutes}, indent=2), encoding="utf-8"
            )
        except OSError:
            pass
