"""Tests for the launch flow of the command line app."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import pytest

from veskquest import cli
from veskquest.cli import Target, VeskquestApp
from veskquest.spoofer import GameExecutable


@pytest.fixture(name="app")
def fixture_app(tmp_path, monkeypatch):
    """An app whose hooks, history and settings live in a temp dir."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    application = VeskquestApp(duration_minutes=1, notify=False)
    yield application
    application.spoofer.stop_all()


def test_second_launch_keeps_the_running_hook(app):
    target = Target("Warframe", GameExecutable("warframe.exe"))
    first = app.launch(target, confirm=False)
    second = app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)

    assert second is first
    assert first.is_running


def test_same_game_under_another_executable_counts_as_running(app):
    first = app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    again = app.launch(Target("Warframe", GameExecutable("warframe.x64.exe")), confirm=False)
    assert again is first


def test_second_game_can_be_queued_instead(app, monkeypatch):
    app.interactive = True
    queued = []
    monkeypatch.setattr(app.queue, "add", lambda item: queued.append(item) or False)
    monkeypatch.setattr(cli.Prompt, "ask", lambda *args, **kwargs: "q")

    app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    result = app.launch(Target("ROBLOX", GameExecutable("roblox.exe")), confirm=False)

    assert result is None
    assert [item.name for item in queued] == ["ROBLOX"]
    assert [r.name for r in app.spoofer.active_processes.values()] == ["Warframe"]


def test_second_game_can_be_cancelled(app, monkeypatch):
    app.interactive = True
    monkeypatch.setattr(cli.Prompt, "ask", lambda *args, **kwargs: "c")

    app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    assert app.launch(Target("ROBLOX", GameExecutable("roblox.exe")), confirm=False) is None
    assert len(app.spoofer.active_processes) == 1


def test_one_shot_commands_warn_but_run_both(app):
    app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    assert app.launch(Target("ROBLOX", GameExecutable("roblox.exe")), confirm=False)
    assert len(app.spoofer.active_processes) == 2


def test_now_playing_stops_the_current_game(app, monkeypatch):
    hook = app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    monkeypatch.setattr(cli.ui, "prompt", lambda message: "s")

    app.handle_now_playing()

    assert not hook.is_running
    assert not app.spoofer.active_processes


def test_now_playing_lists_running_and_queued_games(app, monkeypatch):
    app.launch(Target("Warframe", GameExecutable("warframe.exe")), confirm=False)
    with app.queue._locked() as data:  # pylint: disable=protected-access
        data["items"] = [{"name": "ROBLOX", "path": "roblox.exe", "arguments": "",
                          "duration_minutes": 15}]
    monkeypatch.setattr(cli.ui, "prompt", lambda message: "")
    monkeypatch.setattr(cli.ui.console, "width", 160)

    with cli.ui.console.capture() as captured:
        app.handle_now_playing()

    output = captured.get()
    assert "Warframe" in output and "playing" in output
    assert "ROBLOX" in output and "waiting (queue stopped)" in output
