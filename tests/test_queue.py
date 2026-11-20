"""Tests for the background quest queue."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import time

import pytest

from veskquest.questqueue import QuestQueue, QueueItem
from veskquest.spoofer import ProcessSpoofer


def wait_for(condition, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture(name="isolated")
def fixture_isolated(tmp_path, monkeypatch):
    """Point the queue and hook sandbox at a temporary runtime dir."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    return runtime


@pytest.mark.usefixtures("isolated")
def test_runner_plays_games_one_after_another():
    queue = QuestQueue()
    spoofer = ProcessSpoofer(notify=False)

    assert queue.add(QueueItem("Game A", "a.exe", "", 5)) is True
    assert queue.add(QueueItem("Game B", "dir/b.exe", "", 5)) is False

    assert wait_for(lambda: (queue.state().current or QueueItem("", "", "", 0)).path == "a.exe")
    state = queue.state()
    assert state.runner_pid and [i.path for i in state.items] == ["dir/b.exe"]
    assert wait_for(lambda: "a.exe" in {r.executable for r in spoofer.discover()} or
                    "a.exe" in spoofer.active_processes)

    # Stopping the current game skips to the next one.
    spoofer.stop_game("a.exe")
    assert wait_for(lambda: (queue.state().current or QueueItem("", "", "", 0)).path == "dir/b.exe")
    assert wait_for(lambda: bool(spoofer.discover()) or "dir/b.exe" in spoofer.active_processes)

    assert queue.stop_runner() is True
    state = queue.state()
    assert state.runner_pid is None and state.current is None and not state.items
    assert wait_for(lambda: not any(r.is_running for r in spoofer.active_processes.values()))


@pytest.mark.usefixtures("isolated")
def test_clear_only_drops_waiting_items():
    # Sets up queue state directly, which needs the internal helpers.
    # pylint: disable=protected-access
    queue = QuestQueue()
    queue._claim()  # pretend this test process is the runner
    with queue._locked() as data:
        data["items"] = [{"name": "X", "path": "x.exe", "arguments": "", "duration_minutes": 1}]
    assert queue.clear() == 1
    assert not queue.state().items


@pytest.mark.usefixtures("isolated")
def test_runner_waits_for_a_game_started_outside_the_queue():
    outside = ProcessSpoofer(notify=False)
    hook = outside.start_game("Warframe", "warframe.exe", duration_seconds=60)
    queue = QuestQueue()
    queue.add(QueueItem("ROBLOX", "roblox.exe", "", 5))

    assert wait_for(lambda: queue.state().waiting_for == "Warframe")
    assert queue.state().current is None

    outside.stop_game(hook.executable)
    assert wait_for(lambda: (queue.state().current or QueueItem("", "", "", 0)).name == "ROBLOX")
    assert queue.state().waiting_for is None
    queue.stop_runner()
