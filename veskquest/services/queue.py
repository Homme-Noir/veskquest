"""A queue of games that run one after another in the background.

The queue lives in a small JSON file next to the hook sandbox. A detached
runner process (``python -m veskquest --run-queue``) takes the first item,
runs its hook until the timer ends (or someone stops it), then moves on.
Discord seems to count quest progress for only one game at a time, so the
runner also waits while any other veskquest game is running. Items can be
added while it works; when the queue is empty the runner exits.

The runner is built to keep going: a malformed item or a hook that won't
start is logged (``veskquest-queue.log``, shown by ``--list``) and
skipped, instead of killing the runner and stranding the rest.
"""

from __future__ import annotations

import os
import random
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterator, List, Optional

from ..domain.durations import break_seconds, describe_extra, extra_seconds
from ..domain.models import QueueItem
from ..errors import HookError
from ..infra.hooks import STYLE_COPY, HookManager, spawn_self
from ..infra.jsonstore import locked, read_json, write_json_atomic
from ..infra.processes import read_argv, terminate_tree
from ..paths import AppPaths

RUNNER_FLAG = "--run-queue"
NO_NOTIFY_FLAG = "--no-notify"
MAX_LOG_BYTES = 256 * 1024


@dataclass
class QueueState:
    """Snapshot of the queue file."""

    runner_pid: Optional[int]
    current: Optional[QueueItem]
    items: List[QueueItem]
    # Name of a game started outside the queue that the runner waits for.
    waiting_for: Optional[str] = None
    # Most recent problem the runner hit, if any.
    last_error: Optional[str] = None
    # When the runner is resting between games: the time the next one starts.
    break_until: Optional[float] = None


def runner_alive(pid: object) -> bool:
    """Whether ``pid`` is a running veskquest queue runner."""
    return isinstance(pid, int) and RUNNER_FLAG in read_argv(pid)


def start_runner(notify: bool = True) -> int:
    """Launch a detached queue runner process and return its PID."""
    return spawn_self(RUNNER_FLAG, *([] if notify else [NO_NOTIFY_FLAG]))


class QuestQueue:
    """Reads and changes the queue file under an exclusive lock."""

    def __init__(self, paths: AppPaths, spawn: Callable[[bool], int] = start_runner) -> None:
        self.path = paths.queue_file
        self.log_path = paths.queue_log
        self._spawn = spawn

    @contextmanager
    def _locked(self, write: bool = True) -> Iterator[dict]:
        """Yield the raw state dict; changes are written back unless ``write`` is False."""
        with locked(self.path):
            data = read_json(self.path, default={})
            if not isinstance(data, dict):
                data = {}
            data.setdefault("runner_pid", None)
            data.setdefault("current", None)
            if not isinstance(data.get("items"), list):
                data["items"] = []
            data.setdefault("waiting_for", None)
            data.setdefault("last_error", None)
            data.setdefault("break_until", None)
            yield data
            if write:
                write_json_atomic(self.path, data)

    def state(self) -> QueueState:
        """Current queue contents and runner."""
        with self._locked(write=False) as data:
            alive = runner_alive(data["runner_pid"])
            items = [item for item in map(QueueItem.from_dict, data["items"]) if item]
            return QueueState(
                runner_pid=data["runner_pid"] if alive else None,
                current=QueueItem.from_dict(data["current"]) if alive else None,
                items=items,
                waiting_for=data["waiting_for"] if alive else None,
                last_error=data["last_error"] if isinstance(data["last_error"], str) else None,
                break_until=(
                    data["break_until"]
                    if alive and isinstance(data["break_until"], (int, float))
                    else None
                ),
            )

    def add(self, item: QueueItem, notify: bool = True) -> bool:
        """Append a game and make sure a runner is working on the queue.

        Returns:
            bool: True if a new runner was started.
        """
        with self._locked() as data:
            data["items"].append(asdict(item))
            needs_runner = not runner_alive(data["runner_pid"])
            if needs_runner:
                # Recorded before the runner registers itself, so a second
                # add right after this one doesn't start another runner.
                data["runner_pid"] = self._spawn(notify)
                data["last_error"] = None
        return needs_runner

    def resume(self, notify: bool = True) -> bool:
        """Start a runner for waiting games if none is working on them.

        Returns:
            bool: True if a runner was started.
        """
        with self._locked() as data:
            if not data["items"] or runner_alive(data["runner_pid"]):
                return False
            data["runner_pid"] = self._spawn(notify)
            data["last_error"] = None
        return True

    def remove(self, index: int) -> Optional[QueueItem]:
        """Drop the waiting item at ``index`` (0 = next up); None if there's no such item."""
        with self._locked() as data:
            if not 0 <= index < len(data["items"]):
                return None
            return QueueItem.from_dict(data["items"].pop(index))

    def clear(self) -> int:
        """Drop every waiting item (the current game keeps running).

        Returns:
            int: Number of items removed.
        """
        with self._locked() as data:
            count = len(data["items"])
            data["items"] = []
        return count

    def stop_runner(self) -> bool:
        """Clear the queue and stop the runner, including its current game.

        Returns:
            bool: True if a runner was stopped.
        """
        with self._locked() as data:
            data["items"] = []
            pid = data["runner_pid"]
        if not runner_alive(pid):
            return False
        # The runner and, in the bundled executable, its launcher process.
        return terminate_tree(pid, timeout=5)

    def last_log_lines(self, count: int = 5) -> List[str]:
        """The runner's most recent log lines."""
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
        except OSError:
            return []


class QueueRunner:
    """The body of the background runner process."""

    def __init__(
        self,
        queue: QuestQueue,
        hooks: HookManager,
        poll_seconds: float = 1.0,
        style_for: Callable[[QueueItem], str] = lambda item: STYLE_COPY,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.queue = queue
        self.hooks = hooks
        self.poll_seconds = poll_seconds
        self.rng = rng or random.Random()
        # Decided per game when it starts, so a client switch mid-queue is picked up.
        self.style_for = style_for

    # --- bookkeeping ------------------------------------------------------

    def log(self, message: str) -> None:
        """Append a timestamped line to the runner log (kept small)."""
        path: Path = self.queue.log_path
        try:
            if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
                path.write_text("", encoding="utf-8")
            with open(path, "a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
        except OSError:
            pass

    def _report_error(self, message: str) -> None:
        self.log(f"ERROR {message}")
        with self.queue._locked() as data:  # pylint: disable=protected-access
            data["last_error"] = message

    def _claim(self) -> bool:
        """Register this process as the runner, unless another one is."""
        with self.queue._locked() as data:  # pylint: disable=protected-access
            # The bundled executable runs as a launcher process plus a child that
            # does the work, so the PID recorded at spawn may be our parent's.
            recorded = data["runner_pid"]
            if runner_alive(recorded) and recorded not in (os.getpid(), os.getppid()):
                return False
            data["runner_pid"] = os.getpid()
            data["current"] = None
        return True

    def _next(self) -> Optional[QueueItem]:
        """Pop the next valid item, or release the runner slot when empty."""
        with self.queue._locked() as data:  # pylint: disable=protected-access
            while data["items"]:
                raw = data["items"].pop(0)
                item = QueueItem.from_dict(raw)
                if item:
                    data["current"] = asdict(item)
                    return item
                self.log(f"ERROR skipped a malformed queue entry: {raw!r}")
                data["last_error"] = "Skipped a malformed queue entry."
            data["runner_pid"] = None
            data["current"] = None
        return None

    def _set_waiting(self, name: Optional[str]) -> None:
        with self.queue._locked() as data:  # pylint: disable=protected-access
            data["waiting_for"] = name

    def _release(self) -> None:
        with self.queue._locked() as data:  # pylint: disable=protected-access
            if data["runner_pid"] == os.getpid():
                data["runner_pid"] = None
                data["current"] = None
                data["waiting_for"] = None
                data["break_until"] = None

    # --- the loop -------------------------------------------------------------

    def _wait_for_other_games(self) -> None:
        """Block while a game started outside the queue is still running."""
        waiting: Optional[str] = None
        while True:
            self.hooks.discover()
            self.hooks.prune_finished()
            others = [hook for hook in self.hooks.active.values() if not hook.owned]
            if not others:
                break
            if others[0].name != waiting:
                waiting = others[0].name
                self._set_waiting(waiting)
            time.sleep(self.poll_seconds * 2)
        if waiting is not None:
            self._set_waiting(None)

    def _rest_before_next(self) -> None:
        """Pause a random few minutes when the next game asks for it."""
        with self.queue._locked(write=False) as data:  # pylint: disable=protected-access
            upcoming = QueueItem.from_dict(data["items"][0]) if data["items"] else None
        if upcoming is None or not upcoming.relaxed:
            return
        seconds = break_seconds(self.rng)
        until = time.time() + seconds
        with self.queue._locked() as data:  # pylint: disable=protected-access
            data["break_until"] = until
        self.log(f"resting {seconds // 60}m {seconds % 60:02d}s before '{upcoming.name}'")
        while time.time() < until:
            time.sleep(min(self.poll_seconds * 5, max(0.0, until - time.time())))
        with self.queue._locked() as data:  # pylint: disable=protected-access
            data["break_until"] = None

    def _play(self, item: QueueItem) -> bool:
        """Run one item's hook until it ends; problems are logged, not raised.

        Returns:
            bool: whether the game actually ran (only then is a rest due).
        """
        extra = extra_seconds(self.rng) if item.relaxed else 0
        try:
            style = self.style_for(item)
            hook = self.hooks.start(
                item.name, item.path, item.duration_minutes * 60 + extra, item.arguments, style=style
            )
        except (HookError, ValueError, OSError) as err:
            self._report_error(f"couldn't start '{item.name}': {err}")
            return False
        self.log(
            f"started '{item.name}' ({item.path}, {item.duration_minutes} min"
            f"{describe_extra(extra)}, {style} hook)"
        )
        while hook.is_running:
            time.sleep(self.poll_seconds)
        self.hooks.prune_finished()
        self.log(f"finished '{item.name}'")
        return True

    def run(self) -> None:
        """Work through the queue until it is empty."""
        if not self._claim():
            return
        self.log("runner started")
        played_one = False
        try:
            while True:
                if played_one:
                    self._rest_before_next()
                self._wait_for_other_games()
                item = self._next()
                if item is None:
                    self.log("queue empty, runner exiting")
                    return
                try:
                    played_one = self._play(item)
                except Exception as err:  # pylint: disable=broad-exception-caught
                    # Last line of defence: one bad game must not strand the queue.
                    self._report_error(f"unexpected error with '{item.name}': {err!r}")
                    played_one = False
        finally:
            self.hooks.stop_owned()
            self._release()
