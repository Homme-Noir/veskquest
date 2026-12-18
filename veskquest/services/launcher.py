"""Starting games now or queueing them for later."""

from __future__ import annotations

from typing import Optional

from ..domain.durations import describe_extra, extra_seconds, resolve_minutes
from ..domain.executables import sanitize_executable_path
from ..domain.models import GameExecutable, QueueItem, Target
from ..errors import HookError
from ..infra import stream_window
from ..infra.hooks import Hook, HookManager
from .client_context import ClientContext
from .history import History
from .ports import BOTH, QUEUE, Decisions, Reporter
from .queue import QuestQueue
from .settings import Settings

DETECTION_HINT = (
    "Discord checks for games every few seconds. Your profile should show it as playing, "
    "and the quest's progress bar should start moving within a few minutes."
)


def format_remaining(seconds: int) -> str:
    """Format seconds as '12m 05s' or '1h 02m'."""
    minutes, secs = divmod(max(0, seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


class Launcher:
    """Starts hooks (falling back to a game's other executables), and feeds the queue."""

    def __init__(
        self,
        *,
        hooks: HookManager,
        history: History,
        settings: Settings,
        queue: QuestQueue,
        clients: ClientContext,
        reporter: Reporter,
        decisions: Decisions,
        cli_minutes: Optional[int] = None,
        notify: bool = True,
        exact: bool = False,
    ) -> None:
        self.hooks = hooks
        self.history = history
        self.settings = settings
        self.queue = queue
        self.clients = clients
        self.reporter = reporter
        self.decisions = decisions
        # Set by --duration; it then wins over remembered values.
        self.cli_minutes = cli_minutes
        self.notify = notify
        # --exact: no random extra time, no rest between queued games.
        self.exact = exact

    # --- durations ----------------------------------------------------------

    def resolve_minutes(self, target: Target) -> int:
        """Duration for a target: explicit > --duration > remembered > default."""
        try:
            path = sanitize_executable_path(target.exe.path)
        except ValueError:
            path = target.exe.path
        entry = self.history.find(path, target.exe.arguments)
        return resolve_minutes(
            target.minutes,
            self.cli_minutes,
            entry.duration_minutes if entry else None,
            self.settings.duration_minutes,
        )

    # --- what's running ------------------------------------------------------

    def refresh_running(self) -> None:
        """Adopt hooks from other runs and forget finished ones."""
        self.hooks.discover()
        self.hooks.prune_finished()

    def find_running(self, target: Target) -> Optional[Hook]:
        """A running hook for the same game or one of its executables."""
        self.refresh_running()
        paths = set()
        for exe in target.executables:
            try:
                paths.add(sanitize_executable_path(exe.path))
            except ValueError:
                continue
        for hook in self.hooks.active.values():
            if hook.executable in paths or hook.name.lower() == target.name.lower():
                return hook
        return None

    def _ok_to_run_alongside(self, target: Target, stream: bool) -> bool:
        """Warn when another game is running, and offer to queue this one.

        Discord seems to count quest progress for only one game at a time.

        Returns:
            bool: True to start the game now; False if it was queued or cancelled.
        """
        names = sorted({hook.name for hook in self.hooks.active.values()})
        if not names:
            return True
        self.reporter.warn(
            f"Already running: {', '.join(names)}. Discord seems to count quest progress "
            "for only one game at a time, so running both may earn nothing."
        )
        if not self.decisions.interactive:
            self.reporter.hint("Tip: use --queue to run games one after another.")
        # The queue can't open stream windows.
        choice = self.decisions.resolve_conflict(target.name, names, can_queue=not stream)
        if choice == QUEUE and not stream:
            self.enqueue(target)
        return choice == BOTH

    # --- launching -------------------------------------------------------------

    def _start(self, target: Target, exe: GameExecutable, minutes: int) -> Optional[Hook]:
        try:
            style = self.clients.hook_style(exe.path, exe.os)
            extra = 0 if self.exact else extra_seconds()
            hook = self.hooks.start(
                target.name, exe.path, minutes * 60 + extra, exe.arguments, style=style
            )
        except (HookError, ValueError) as err:
            self.reporter.error(f"Couldn't start {target.name}: {err}")
            return None
        self.reporter.success(
            f"Started {hook.name} for {minutes} min{describe_extra(extra)} (runs as {hook.executable})."
        )
        return hook

    def launch(self, target: Target, stream: bool = False) -> Optional[Hook]:
        """Start a hook and remember it in the history.

        If a hook can't be started for the chosen executable, the game's
        other executables are tried in turn.
        """
        running = self.find_running(target)
        if running:
            left = format_remaining(running.remaining_seconds)
            if not self.decisions.restart_running(running.name, left):
                self.reporter.info(f"Kept the running hook for '{running.name}' ({left} left).")
                return running
            self.hooks.stop(running.executable)
        if not self._ok_to_run_alongside(target, stream):
            return None

        minutes = self.resolve_minutes(target)
        hook: Optional[Hook] = None
        used = target.exe
        for attempt, exe in enumerate(target.executables):
            if attempt:
                self.reporter.info(f"Trying the next executable: {exe}")
            hook = self._start(target, exe, minutes)
            if hook is not None:
                used = exe
                break
        if hook is None:
            return None
        self.reporter.hint(DETECTION_HINT)

        self.history.record(target.name, hook.executable, used.arguments, target.minutes or self.cli_minutes)
        if stream:
            self._open_stream_window(target.name, hook)
        return hook

    def _open_stream_window(self, title: str, hook: Hook) -> None:
        """Open a window titled after the game and explain how to share it."""
        result = stream_window.open_window(title, hook.pid, int(hook.ends_at))
        if not result.opened:
            self.reporter.warn(result.problem)
            return
        steps = (
            "Join a voice channel, start a screen share and pick the window titled "
            f"'{title}'. It closes by itself when the timer ends."
        )
        if result.toggle_command:
            self.reporter.info(f"Opened a hidden window for streaming. {steps}")
            self.reporter.hint(f"To look at it: {result.toggle_command}")
        else:
            self.reporter.info(f"Opened a small window for streaming. {steps}")

    # --- queueing ----------------------------------------------------------------

    def enqueue(self, target: Target) -> bool:
        """Add a game to the background queue.

        Returns:
            bool: False if the executable name is unusable.
        """
        try:
            path = sanitize_executable_path(target.exe.path)
        except ValueError as err:
            self.reporter.error(str(err))
            return False
        minutes = self.resolve_minutes(target)
        self.history.record(target.name, path, target.exe.arguments, target.minutes or self.cli_minutes)
        self.refresh_running()
        # Games started outside the queue; the runner waits for these first.
        outside = sorted({hook.name for hook in self.hooks.active.values()})
        started = self.queue.add(
            QueueItem(target.name, path, target.exe.arguments, minutes, relaxed=not self.exact),
            self.notify,
        )
        if started and outside:
            self.reporter.success(
                f"Queued '{target.name}' ({minutes} min); it starts when {', '.join(outside)} finishes."
            )
        elif started:
            self.reporter.success(f"Queue started with '{target.name}' ({minutes} min).")
        else:
            waiting = len(self.queue.state().items)
            self.reporter.success(f"Queued '{target.name}' ({minutes} min); {waiting} game(s) waiting.")
        return True

    def stop_everything(self) -> int:
        """Stop the queue runner and every hook.

        Returns:
            int: Number of hooks stopped.
        """
        self.queue.stop_runner()
        return self.hooks.stop_all()
