"""The background quest queue and its runner."""

# pylint: disable=missing-function-docstring,protected-access

import json
import os
import threading

import pytest

from veskquest.domain.models import QueueItem
from veskquest.infra.hooks import HookManager
from veskquest.services import queue as queue_module
from veskquest.services.queue import QuestQueue, QueueRunner

from .conftest import wait_for


def current_path(queue):
    state = queue.state()
    return state.current.path if state.current else None


@pytest.fixture(name="cleanup")
def fixture_cleanup(paths):
    yield
    QuestQueue(paths).stop_runner()
    HookManager(paths.hook_sandbox, notify=False).stop_all()


@pytest.mark.usefixtures("cleanup")
def test_runner_plays_games_one_after_another(paths):
    queue = QuestQueue(paths)
    hooks = HookManager(paths.hook_sandbox, notify=False)
    assert queue.add(QueueItem("Game A", "a.exe", "", 5, relaxed=False), notify=False) is True
    assert queue.add(QueueItem("Game B", "dir/b.exe", "", 5, relaxed=False), notify=False) is False

    assert wait_for(lambda: current_path(queue) == "a.exe")
    assert [i.path for i in queue.state().items] == ["dir/b.exe"]
    assert wait_for(lambda: hooks.discover() or "a.exe" in hooks.active)

    hooks.stop("a.exe")  # stopping the current game skips to the next one
    assert wait_for(lambda: current_path(queue) == "dir/b.exe")

    assert queue.stop_runner() is True
    state = queue.state()
    assert state.runner_pid is None and state.current is None and not state.items


@pytest.mark.usefixtures("cleanup")
def test_runner_waits_for_a_game_started_outside_the_queue(paths):
    outside = HookManager(paths.hook_sandbox, notify=False)
    hook = outside.start("Warframe", "warframe.exe", duration_seconds=60)
    queue = QuestQueue(paths)
    queue.add(QueueItem("ROBLOX", "roblox.exe", "", 5), notify=False)

    assert wait_for(lambda: queue.state().waiting_for == "Warframe")
    assert queue.state().current is None
    outside.stop(hook.executable)
    assert wait_for(lambda: current_path(queue) == "roblox.exe")
    assert queue.state().waiting_for is None


def run_in_thread(runner):
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    return thread


def test_bad_items_are_skipped_and_the_queue_keeps_going(paths):
    """Regression: one malformed item killed the runner and stranded the rest."""
    queue = QuestQueue(paths, spawn=lambda notify: os.getpid())
    queue.path.parent.mkdir(parents=True, exist_ok=True)
    queue.path.write_text(
        json.dumps(
            {
                "runner_pid": None,
                "items": [
                    {"name": "Broken", "path": "a.exe", "arguments": "", "duration_minutes": "1"},
                    {
                        "name": "Bad args",
                        "path": "b.exe",
                        "arguments": '"unterminated',
                        "duration_minutes": 1,
                    },
                    {"name": "Good", "path": "c.exe", "arguments": "", "duration_minutes": 1},
                ],
            }
        )
    )
    hooks = HookManager(paths.hook_sandbox, notify=False)
    runner = QueueRunner(queue, hooks, poll_seconds=0.05)
    thread = run_in_thread(runner)
    try:
        assert wait_for(lambda: "c.exe" in hooks.active)
        state = queue.state()
        assert not state.items and "Bad args" in (state.last_error or "")
        log = "\n".join(queue.last_log_lines(10))
        assert "malformed" in log and "couldn't start 'Bad args'" in log
    finally:
        hooks.stop("c.exe")
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_runner_is_started_with_the_notify_choice(paths, monkeypatch):
    """Regression: --queue --no-notify still sent notifications."""
    seen = []
    queue = QuestQueue(paths, spawn=lambda notify: seen.append(notify) or 999999)
    queue.add(QueueItem("A", "a.exe", "", 1), notify=False)
    assert seen == [False]
    spawned = []
    monkeypatch.setattr(queue_module, "spawn_self", lambda *args: spawned.append(args) or 1)
    queue_module.start_runner(notify=False)
    assert spawned == [(queue_module.RUNNER_FLAG, queue_module.NO_NOTIFY_FLAG)]


def test_clear_only_drops_waiting_items(paths):
    queue = QuestQueue(paths, spawn=lambda notify: 999999)
    queue.add(QueueItem("X", "x.exe", "", 1))
    assert queue.clear() == 1 and not queue.state().items


def test_stop_runner_tolerates_a_runner_that_just_exited(paths, monkeypatch):
    """Regression: the runner exiting between the check and the kill crashed --stop."""
    queue = QuestQueue(paths, spawn=lambda notify: 4242)
    queue.add(QueueItem("X", "x.exe", "", 1))
    monkeypatch.setattr(queue_module, "runner_alive", lambda pid: True)

    def gone(*_args):
        raise ProcessLookupError

    monkeypatch.setattr(queue_module.os, "kill", gone)
    assert queue.stop_runner() is False


def test_corrupt_queue_file_reads_as_empty(paths):
    queue = QuestQueue(paths)
    queue.path.parent.mkdir(parents=True, exist_ok=True)
    queue.path.write_text("{not json")
    assert not queue.state().items
    queue.path.write_text(json.dumps({"items": "nope", "runner_pid": "x"}))
    state = queue.state()
    assert not state.items and state.runner_pid is None


def test_runner_accepts_a_pid_recorded_for_its_launcher_process(paths, monkeypatch):
    """The bundled executable records the launcher's PID; the worker child must still claim the queue."""
    queue = QuestQueue(paths, spawn=lambda notify: os.getppid())
    queue.add(QueueItem("A", "a.exe", "", 1))
    monkeypatch.setattr(queue_module, "runner_alive", lambda pid: True)
    runner = QueueRunner(queue, HookManager(paths.hook_sandbox, notify=False))
    assert runner._claim() is True
    with queue._locked(write=False) as data:
        assert data["runner_pid"] == os.getpid()


class _FixedRandom:
    """Stands in for random.Random: every 'random' amount is the same small value."""

    def __init__(self, value):
        self.value = value

    def randint(self, low, high):  # pylint: disable=unused-argument
        return self.value


def _raw(queue):
    with queue._locked(write=False) as data:
        return data


def _played_logs(queue):
    return "\n".join(queue.last_log_lines(20))


def test_relaxed_games_get_extra_time_and_a_rest_between_them(paths):
    queue = QuestQueue(paths, spawn=lambda notify: 0)
    queue.add(QueueItem("Game A", "a.exe", "", 5), notify=False)
    queue.add(QueueItem("Game B", "b.exe", "", 5), notify=False)
    hooks = HookManager(paths.hook_sandbox, notify=False)
    runner = QueueRunner(queue, hooks, poll_seconds=0.05, rng=_FixedRandom(2))
    thread = run_in_thread(runner)
    try:
        assert wait_for(lambda: "a.exe" in hooks.active)
        assert "+ 0m 02s" in _played_logs(queue)
        hooks.stop("a.exe")
        assert wait_for(lambda: _raw(queue)["break_until"] is not None)
        assert wait_for(lambda: "b.exe" in hooks.active)
        assert "resting 0m 02s before 'Game B'" in _played_logs(queue)
        assert _raw(queue)["break_until"] is None
    finally:
        hooks.stop("b.exe")
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_exact_games_run_back_to_back_with_no_extra_time(paths):
    queue = QuestQueue(paths, spawn=lambda notify: 0)
    queue.add(QueueItem("Game A", "a.exe", "", 5, relaxed=False), notify=False)
    queue.add(QueueItem("Game B", "b.exe", "", 5, relaxed=False), notify=False)
    hooks = HookManager(paths.hook_sandbox, notify=False)
    runner = QueueRunner(queue, hooks, poll_seconds=0.05, rng=_FixedRandom(600))
    thread = run_in_thread(runner)
    try:
        assert wait_for(lambda: "a.exe" in hooks.active)
        hooks.stop("a.exe")
        assert wait_for(lambda: "b.exe" in hooks.active)
        logs = _played_logs(queue)
        assert "resting" not in logs and " + " not in logs
    finally:
        hooks.stop("b.exe")
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_relaxed_flag_round_trips_and_defaults_on():
    assert QueueItem.from_dict({"name": "A", "path": "a.exe", "duration_minutes": 5}).relaxed is True
    off = {"name": "A", "path": "a.exe", "duration_minutes": 5, "relaxed": False}
    assert QueueItem.from_dict(off).relaxed is False
    junk = {"name": "A", "path": "a.exe", "duration_minutes": 5, "relaxed": "no"}
    assert QueueItem.from_dict(junk).relaxed is True
