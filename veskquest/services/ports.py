"""The two ways services reach the user, as interfaces.

Services never print or prompt directly. They report through a
``Reporter`` and ask through ``Decisions``; the terminal UI implements
both, the headless commands answer without asking, and tests use fakes.
Messages are plain text: the UI decides how to style (and escape) them.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, List

try:  # Protocol is in typing from Python 3.8.
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore[assignment,misc]

QUEUE, BOTH, CANCEL = "queue", "both", "cancel"


class Reporter(Protocol):
    """Where services send progress and problems."""

    def info(self, message: str) -> None:
        """Neutral progress."""

    def success(self, message: str) -> None:
        """Something worked."""

    def warn(self, message: str) -> None:
        """Something may not work as expected."""

    def error(self, message: str) -> None:
        """Something failed."""

    def hint(self, message: str) -> None:
        """Low-priority tip."""

    def busy(self, message: str):  # -> ContextManager[None]
        """Context manager shown while a slow step runs."""


class Decisions(Protocol):
    """Questions services may need answered."""

    @property
    def interactive(self) -> bool:
        """Whether a person is there to answer."""

    def restart_running(self, game: str, remaining: str) -> bool:
        """The game is already running: restart it with a fresh timer?"""

    def resolve_conflict(self, game: str, running: List[str], can_queue: bool) -> str:
        """Another game is running: QUEUE, BOTH or CANCEL."""


class SilentReporter:
    """Discards everything (used by the queue runner and in tests)."""

    def __init__(self) -> None:
        self.messages: List[str] = []

    def _keep(self, message: str) -> None:
        self.messages.append(message)

    info = success = warn = error = hint = _keep

    @contextmanager
    def busy(self, message: str) -> Iterator[None]:
        """No spinner."""
        self._keep(message)
        yield


class HeadlessDecisions:
    """Answers for one-shot commands: never ask, keep what's running, run both."""

    interactive = False

    @staticmethod
    def restart_running(game: str, remaining: str) -> bool:
        """Keep the running hook."""
        del game, remaining
        return False

    @staticmethod
    def resolve_conflict(game: str, running: List[str], can_queue: bool) -> str:
        """Run both; the caller warns and points at --queue."""
        del game, running, can_queue  # same answer whatever is running
        return BOTH
