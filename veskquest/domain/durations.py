"""Which duration a hook runs for."""

from __future__ import annotations

import random
from typing import Optional, Tuple

# Quests ask for 15 minutes; the random extra time (below) adds the margin.
DEFAULT_DURATION_MINUTES = 15

# Unless --exact is used, each run lasts a little longer than asked, and the
# queue rests between games, so sessions aren't identical back-to-back blocks.
EXTRA_SECONDS: Tuple[int, int] = (60, 300)  # 1 to 5 minutes on top of each run
BREAK_SECONDS: Tuple[int, int] = (180, 600)  # 3 to 10 minutes between queued games


def extra_seconds(rng: Optional[random.Random] = None) -> int:
    """Random extra time added to one run."""
    return (rng or random).randint(*EXTRA_SECONDS)


def break_seconds(rng: Optional[random.Random] = None) -> int:
    """Random rest between two queued games."""
    return (rng or random).randint(*BREAK_SECONDS)


def describe_extra(seconds: int) -> str:
    """'+ 2m 05s' style suffix for messages ('' when there is none)."""
    if seconds <= 0:
        return ""
    minutes, secs = divmod(seconds, 60)
    return f" + {minutes}m {secs:02d}s"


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
