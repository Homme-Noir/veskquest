"""A queue of games that run one after another in the background.

The queue lives in a small JSON file next to the hook sandbox. A detached
runner process (``python -m veskquest --run-queue``) takes the first item,
runs its hook until the timer ends (or someone stops it), then moves on.
Discord seems to count quest progress for only one game at a time, so the
runner also waits while any other veskquest game is running.
Items can be added while the runner is working; when the queue is empty
the runner exits.
"""

import fcntl
import json
import os
import signal
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator, List, Optional

from .spoofer import ProcessSpoofer, _read_argv, default_run_dir, spawn_veskquest

RUNNER_FLAG = "--run-queue"


@dataclass
class QueueItem:
    """One game waiting its turn."""

    name: str
    path: str
    arguments: str
    duration_minutes: int


@dataclass
class QueueState:
    """Snapshot of the queue file."""

    runner_pid: Optional[int]
    current: Optional[QueueItem]
    items: List[QueueItem]
    # Name of a game started outside the queue that the runner waits for.
    waiting_for: Optional[str] = None


def default_queue_file() -> Path:
    """Location of the queue state, beside (not inside) the hook sandbox."""
    run_dir = default_run_dir()
    return run_dir.with_name(run_dir.name + "-queue.json")


def runner_alive(pid: Optional[int]) -> bool:
    """Whether ``pid`` is a running veskquest queue runner."""
    return pid is not None and RUNNER_FLAG in _read_argv(pid)


class QuestQueue:
    """Reads and changes the queue file under an exclusive lock."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_queue_file()

    @contextmanager
    def _locked(self) -> Iterator[dict]:
        """Yield the raw state dict; changes are written back on exit."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            data.setdefault("runner_pid", None)
            data.setdefault("current", None)
            data.setdefault("items", [])
            data.setdefault("waiting_for", None)
            yield data
            tmp_file = self.path.with_suffix(".tmp")
            tmp_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp_file.replace(self.path)

    @staticmethod
    def _item(raw: object) -> Optional[QueueItem]:
        try:
            return QueueItem(**raw)  # type: ignore[arg-type]
        except TypeError:
            return None

    def state(self) -> QueueState:
        """Current queue contents and runner."""
        with self._locked() as data:
            pid = data["runner_pid"] if runner_alive(data["runner_pid"]) else None
            current = self._item(data["current"]) if pid else None
            items = [i for i in map(self._item, data["items"]) if i]
            waiting_for = data["waiting_for"] if pid else None
        return QueueState(pid, current, items, waiting_for)

    def add(self, item: QueueItem) -> bool:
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
                data["runner_pid"] = start_runner()
        return needs_runner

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
        os.kill(pid, signal.SIGTERM)  # type: ignore[arg-type]
        deadline = time.time() + 5
        while runner_alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        return True

    # --- used by the runner process -------------------------------------

    def _claim(self) -> bool:
        """Register this process as the runner, unless another one is."""
        with self._locked() as data:
            if runner_alive(data["runner_pid"]) and data["runner_pid"] != os.getpid():
                return False
            data["runner_pid"] = os.getpid()
            data["current"] = None
        return True

    def _next(self) -> Optional[QueueItem]:
        """Pop the next item, or release the runner slot when empty."""
        with self._locked() as data:
            while data["items"]:
                item = self._item(data["items"].pop(0))
                if item:
                    data["current"] = asdict(item)
                    return item
            data["runner_pid"] = None
            data["current"] = None
        return None

    def _set_waiting(self, name: Optional[str]) -> None:
        with self._locked() as data:
            data["waiting_for"] = name

    def _wait_for_other_games(self, spoofer: ProcessSpoofer, poll_seconds: float = 2.0) -> None:
        """Block while a game started outside the queue is still running."""
        while True:
            spoofer.discover()
            spoofer.prune_finished()
            others = [r for r in spoofer.active_processes.values() if not r.owned]
            if not others:
                break
            self._set_waiting(others[0].name)
            time.sleep(poll_seconds)
        self._set_waiting(None)

    def run(self, spoofer: ProcessSpoofer) -> None:
        """Work through the queue until it is empty (runner process body)."""
        if not self._claim():
            return
        try:
            while True:
                self._wait_for_other_games(spoofer)
                item = self._next()
                if item is None:
                    return
                try:
                    hook = spoofer.start_game(
                        item.name, item.path, item.duration_minutes * 60, item.arguments
                    )
                except (OSError, ValueError):
                    continue
                while hook.is_running:
                    time.sleep(1)
                spoofer.prune_finished()
        finally:
            spoofer.stop_owned()
            with self._locked() as data:
                if data["runner_pid"] == os.getpid():
                    data["runner_pid"] = None
                    data["current"] = None
                    data["waiting_for"] = None


def start_runner() -> int:
    """Launch a detached queue runner process and return its PID."""
    return spawn_veskquest(RUNNER_FLAG)
