"""Which duration a hook runs for."""

from __future__ import annotations

from typing import Optional

DEFAULT_DURATION_MINUTES = 30


def resolve_minutes(
    explicit: Optional[int],
    command_line: Optional[int],
    remembered: Optional[int],
    default: int = DEFAULT_DURATION_MINUTES,
) -> int:
    """Pick a duration, in order of priority.

    1. ``explicit``: minutes from pasted quest text or typed for this game.
    2. ``command_line``: ``--duration``.
    3. ``remembered``: the time last used for this game.
    4. ``default``: the user's saved default.

    Non-positive values are treated as "not set".
    """
    for minutes in (explicit, command_line, remembered):
        if minutes is not None and minutes > 0:
            return minutes
    return default if default > 0 else DEFAULT_DURATION_MINUTES
