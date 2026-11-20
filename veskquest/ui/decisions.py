"""``Decisions`` answered by a person at the terminal."""

from __future__ import annotations

from typing import List

from ..services.ports import BOTH, CANCEL, QUEUE
from . import console as ui


class InteractiveDecisions:
    """Asks the user."""

    interactive = True

    @staticmethod
    def restart_running(game: str, remaining: str) -> bool:
        """Offer a fresh timer for a game that's already running."""
        return ui.confirm(f"'{game}' is already running ({remaining} left). Restart it with a fresh timer?")

    @staticmethod
    def resolve_conflict(game: str, running: List[str], can_queue: bool) -> str:
        """Queue, run both, or cancel (the running games were already listed)."""
        del running
        if not can_queue:
            return BOTH if ui.confirm("Start it anyway?") else CANCEL
        answer = ui.choose(
            f"q = queue '{game}' to start when the current game ends, b = run both now, c = cancel",
            ["q", "b", "c"],
            default="q",
        )
        return {"q": QUEUE, "b": BOTH}.get(answer, CANCEL)
