"""Core data types.

Records read back from disk go through ``from_dict``, which checks every
field's type. A hand-edited or corrupt file then loses only the bad
record instead of crashing veskquest later, far from the cause.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional


def _positive_int(value: Any) -> Optional[int]:
    """``value`` if it is a positive int (bools excluded), else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


@dataclass(frozen=True)
class GameExecutable:
    """One executable entry Discord uses to detect a game."""

    path: str
    arguments: str = ""
    # Discord's "os" for the entry ("win32", "linux"); "" when unknown.
    # Not part of equality: the same path is the same executable.
    os: str = field(default="", compare=False)

    def __str__(self) -> str:
        return f"{self.path} {self.arguments}" if self.arguments else self.path


@dataclass
class Target:
    """A game chosen for launching or queueing."""

    name: str
    exe: GameExecutable
    # Minutes that belong to this game (from quest text or the user);
    # None means "use the remembered or default duration".
    minutes: Optional[int] = None
    # Other executables of the same game, tried in order if a hook can't be
    # started for the first one.
    alternatives: List[GameExecutable] = field(default_factory=list)

    @property
    def executables(self) -> List[GameExecutable]:
        """The chosen executable followed by its fallbacks."""
        return [self.exe, *self.alternatives]


@dataclass(frozen=True)
class QueueItem:
    """One game waiting its turn in the queue."""

    name: str
    path: str
    arguments: str
    duration_minutes: int
    # Add random extra time and rest before this game (off with --exact).
    relaxed: bool = True

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["QueueItem"]:
        """Validated item, or None when ``raw`` isn't a well-formed item."""
        if not isinstance(raw, Mapping):
            return None
        name, path, arguments = raw.get("name"), raw.get("path"), raw.get("arguments", "")
        minutes = _positive_int(raw.get("duration_minutes"))
        if not isinstance(name, str) or not isinstance(path, str) or not isinstance(arguments, str):
            return None
        if not path or minutes is None:
            return None
        relaxed = raw.get("relaxed", True)
        return cls(name, path, arguments, minutes, relaxed if isinstance(relaxed, bool) else True)


@dataclass
class HistoryEntry:
    """A game that was launched before."""

    name: str
    path: str
    arguments: str = ""
    favorite: bool = False
    last_used: float = field(default_factory=time.time)
    duration_minutes: Optional[int] = None

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["HistoryEntry"]:
        """Validated entry; unknown keys (e.g. from a newer version) are ignored."""
        if not isinstance(raw, Mapping):
            return None
        name, path = raw.get("name"), raw.get("path")
        if not isinstance(name, str) or not isinstance(path, str) or not path:
            return None
        arguments = raw.get("arguments")
        last_used = raw.get("last_used")
        return cls(
            name=name,
            path=path,
            arguments=arguments if isinstance(arguments, str) else "",
            favorite=raw.get("favorite") is True,
            last_used=(
                float(last_used)
                if isinstance(last_used, (int, float)) and not isinstance(last_used, bool)
                else 0.0
            ),
            duration_minutes=_positive_int(raw.get("duration_minutes")),
        )
