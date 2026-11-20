"""Reading the clipboard and making sense of copied quest text."""

import re
import shutil
import subprocess
from typing import Optional, Tuple

# Clipboard readers, tried in order (Wayland first).
READERS = (
    ["wl-paste", "--no-newline", "--type", "text"],
    ["xclip", "-selection", "clipboard", "-o"],
    ["xsel", "--clipboard", "--output"],
)
# e.g. "Play Marvel Rivals for 15 minutes" or "Use the latest Firefox for 15 min"
QUEST_PATTERN = re.compile(
    r"\b(?:play|use|stream|run|open|launch)\s+(?P<game>.+?)\s+for\s+(?P<minutes>\d+)\s*min",
    re.IGNORECASE,
)
LEADING_FILLER = re.compile(r"^(?:the\s+latest|the\s+new|the|a|an)\s+", re.IGNORECASE)
TRADEMARKS = re.compile(r"[™®©]")


class ClipboardError(Exception):
    """Raised when no clipboard tool is available or the clipboard is empty."""


def read_clipboard() -> str:
    """Return the current clipboard text.

    Raises:
        ClipboardError: If no reader is installed or nothing text-like is copied.
    """
    available = [cmd for cmd in READERS if shutil.which(cmd[0])]
    if not available:
        raise ClipboardError(
            "No clipboard tool found. Install wl-clipboard (Wayland) or xclip (X11)."
        )
    for cmd in available:
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=3, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    raise ClipboardError("The clipboard is empty or doesn't contain text.")


def parse_quest_text(text: str) -> Tuple[str, Optional[int]]:
    """Turn copied text into (game name, quest minutes if mentioned).

    Accepts either just a game name, or a quest line such as
    "Play Warframe for 15 minutes".
    """
    cleaned = TRADEMARKS.sub("", " ".join(text.split()))
    match = QUEST_PATTERN.search(cleaned)
    if match:
        game = LEADING_FILLER.sub("", match.group("game").strip(" \"'"))
        return game, int(match.group("minutes"))
    first_line = TRADEMARKS.sub("", text.strip().splitlines()[0] if text.strip() else "")
    return first_line.strip(" \"'")[:100], None
