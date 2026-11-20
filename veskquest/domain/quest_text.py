"""Making sense of copied quest text such as "Play Warframe for 15 minutes"."""

from __future__ import annotations

import re
from typing import Optional, Tuple

QUEST_PATTERN = re.compile(
    r"\b(?:play|use|stream|run|open|launch)\s+(?P<game>.+?)\s+for\s+(?P<minutes>\d+)\s*min",
    re.IGNORECASE,
)
LEADING_FILLER = re.compile(r"^(?:the\s+latest|the\s+new|the|a|an)\s+", re.IGNORECASE)
TRADEMARKS = re.compile(r"[™®©]")
MAX_NAME_LENGTH = 100
# Quests never ask for days of play; anything larger is a misread.
MAX_QUEST_MINUTES = 24 * 60


def parse_quest_text(text: str) -> Tuple[str, Optional[int]]:
    """Turn copied text into (game name, quest minutes if mentioned).

    Accepts either just a game name, or a quest line such as
    "Play Warframe for 15 minutes".
    """
    text = text.replace("\0", "")
    cleaned = TRADEMARKS.sub("", " ".join(text.split()))
    match = QUEST_PATTERN.search(cleaned)
    if match:
        game = LEADING_FILLER.sub("", match.group("game").strip(" \"'"))
        minutes = int(match.group("minutes"))
        return game, minutes if 0 < minutes <= MAX_QUEST_MINUTES else None
    lines = text.strip().splitlines()
    first_line = TRADEMARKS.sub("", lines[0]) if lines else ""
    return first_line.strip(" \"'")[:MAX_NAME_LENGTH], None
