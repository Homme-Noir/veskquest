"""Reading a game (and quest minutes) from the clipboard, for the menu and --paste."""

from __future__ import annotations

from typing import Optional, Tuple

from ..domain.quest_text import parse_quest_text
from ..errors import ClipboardError
from ..infra.clipboard import read_clipboard
from .ports import Reporter

Pasted = Tuple[str, Optional[int]]


def read_pasted(reporter: Reporter) -> Optional[Pasted]:
    """(game name, quest minutes) from the clipboard, or None after reporting why not."""
    try:
        text = read_clipboard()
    except ClipboardError as err:
        reporter.error(str(err))
        return None
    query, minutes = parse_quest_text(text)
    if not query:
        reporter.error("The clipboard doesn't contain a game name.")
        return None
    reporter.info(f"From clipboard: '{query}'" + (f" for {minutes} min" if minutes else ""))
    return query, minutes
