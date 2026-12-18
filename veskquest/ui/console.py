"""The terminal: one rich console, a Reporter, prompts, and the non-menu views.

What each screen looks like lives in ``screens``; this module prints it.
External text never goes through rich markup (see ``text``).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, List, Optional, Sequence

from rich.console import Console, RenderableType
from rich.prompt import Confirm, Prompt

from ..infra.clients import ClientStatus
from ..infra.hooks import Hook
from ..services.queue import QueueState
from . import screens
from .text import Part, line, plain

__all__ = ["Part", "line", "plain", "console", "ConsoleReporter"]

console = Console(highlight=False)


class ConsoleReporter:
    """``Reporter`` that prints styled messages and remembers the latest ones.

    The menu redraws the screen between steps; ``take_notices`` hands it the
    messages from the last step so they stay visible on the next screen.
    """

    KEEP = 6

    def __init__(self, out: Optional[Console] = None) -> None:
        self.out = out or console
        self._notices: List[screens.Notice] = []

    def _emit(self, level: str, message: str) -> None:
        prefix, style = screens.NOTICE_STYLE[level]
        self.out.print(plain(prefix + message, style or ("cyan" if level == "info" else "")))
        self._notices = (self._notices + [(level, message)])[-self.KEEP :]

    def info(self, message: str) -> None:
        """Neutral progress."""
        self._emit("info", message)

    def success(self, message: str) -> None:
        """Something worked."""
        self._emit("success", message)

    def warn(self, message: str) -> None:
        """Something may not work."""
        self._emit("warn", message)

    def error(self, message: str) -> None:
        """Something failed."""
        self._emit("error", message)

    def hint(self, message: str) -> None:
        """Low-priority tip."""
        self._emit("hint", message)

    def take_notices(self) -> List[screens.Notice]:
        """Messages since the last call (and forget them)."""
        taken, self._notices = self._notices, []
        return taken

    @contextmanager
    def busy(self, message: str) -> Iterator[None]:
        """Spinner while a slow step runs."""
        with self.out.status(plain(message, "cyan")):
            yield


# --- screen and input -------------------------------------------------------------


def show(renderable: RenderableType, clear: bool = True) -> None:
    """Draw a screen, replacing the last one in a real terminal."""
    if clear and console.is_terminal and not os.environ.get("VESKQUEST_NO_CLEAR"):
        console.clear()
    console.print(renderable)


def ask(message: str) -> str:
    """Free-text input, stripped."""
    return console.input(line(("› ", screens.KEY), (message, "bold"), " ")).strip()


def confirm(message: str, default: bool = False) -> bool:
    """Yes/no question."""
    return Confirm.ask(plain(message, "bold"), default=default, console=console)


def choose(message: str, choices: Sequence[str], default: str) -> str:
    """One of ``choices`` (case-insensitive)."""
    lowered = [c.lower() for c in choices]
    while True:
        answer = Prompt.ask(
            plain(message, "bold"),
            choices=list(choices),
            default=default,
            console=console,
            case_sensitive=False,
        )
        if answer.lower() in lowered:
            return answer.lower()


# --- views used outside the menu (--list, --check) ----------------------------------


def display_client_status(
    statuses: List[ClientStatus],
    selected: Optional[ClientStatus],
    unsupported_running: Sequence[str] = (),
) -> None:
    """Every Discord build found, and anything that would stop quests progressing."""
    console.print(line(("Discord  ", screens.MUTED)), screens.discord_status(selected, unsupported_running))
    if not statuses:
        console.print(
            plain(
                "Install it from https://discord.com/download (Arch: sudo pacman -S discord).", screens.MUTED
            )
        )
        return
    console.print()
    console.print(screens.client_table(statuses, selected))
    if selected:
        for issue in selected.problems():
            console.print(plain(f"! {issue}", screens.WARN))


def display_now_playing(hooks: List[Hook], queue: QueueState, log_lines: Sequence[str] = ()) -> None:
    """The game(s) running now, then the games waiting in the queue."""
    for part in screens.queue_body(hooks, queue, log_lines):
        console.print(part)
