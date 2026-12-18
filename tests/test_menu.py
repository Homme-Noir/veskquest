"""The interactive menu, driven with scripted answers, and its screens.

Test games use made-up executable names so the Discord app on the machine
running the tests doesn't mistake them for real games.
"""

# pylint: disable=missing-function-docstring,protected-access

import time
import types

import pytest
from rich.console import Console

from veskquest.app import build_services
from veskquest.domain.models import GameExecutable, QueueItem
from veskquest.infra.hooks import Hook
from veskquest.oscompat import suspended_seconds
from veskquest.services.queue import QuestQueue, QueueState
from veskquest.services.settings import Settings
from veskquest.ui import console as ui
from veskquest.ui import menu as menu_module
from veskquest.ui import screens
from veskquest.ui.console import ConsoleReporter
from veskquest.ui.decisions import InteractiveDecisions
from veskquest.ui.menu import Menu, looks_like_exe


class Script:
    """Answers prompts in order and remembers what was asked."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def ask(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0)

    def confirm(self, prompt, default=False):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        return default if answer == "" else answer == "y"


@pytest.fixture(name="env")
def fixture_env(paths, monkeypatch):
    out = Console(record=True, width=120)
    monkeypatch.setattr(ui, "console", out)
    monkeypatch.setattr(ui, "show", lambda renderable, clear=True: out.print(renderable))
    services = build_services(ConsoleReporter(out), InteractiveDecisions(), paths=paths, notify=False)
    services.queue._spawn = lambda notify: 0  # never start a real background runner
    yield services, out
    services.launcher.stop_everything()


def drive(monkeypatch, services, answers):
    script = Script(answers)
    monkeypatch.setattr(ui, "ask", script.ask)
    monkeypatch.setattr(ui, "confirm", script.confirm)
    Menu(services).run(offer_launch=False)
    assert not script.answers, f"answers left over: {script.answers}"
    return script


def test_queue_a_game_then_remove_it(env, monkeypatch):
    services, out = env
    drive(monkeypatch, services, ["1", "vqmenutest.exe", "q", "3", "1", "b", "q"])
    text = out.export_text()
    assert "Queue started with 'vqmenutest.exe'" in text
    assert "Removed vqmenutest.exe from the queue." in text
    assert not services.queue.state().items
    assert services.history.entries()[0].path == "vqmenutest.exe"


def test_recent_number_picks_a_remembered_game(env, monkeypatch):
    services, _ = env
    services.history.record("Vq Recent Game", "vqrecent.exe", "", 7)
    drive(monkeypatch, services, ["1", "1", "q", "q"])
    (item,) = services.queue.state().items
    assert (item.name, item.path, item.duration_minutes) == ("Vq Recent Game", "vqrecent.exe", 7)


def test_change_minutes_on_the_card(env, monkeypatch):
    services, _ = env
    drive(monkeypatch, services, ["1", "vqminutes.exe", "m", "22", "q", "q"])
    assert services.queue.state().items[0].duration_minutes == 22


def test_settings_toggle_extra_time_is_saved(env, monkeypatch, paths):
    services, _ = env
    assert services.launcher.exact is False
    drive(monkeypatch, services, ["4", "2", "b", "q"])
    assert services.launcher.exact is True
    assert Settings(paths.settings_file).relaxed is False
    again = build_services(ConsoleReporter(Console(record=True)), InteractiveDecisions(), paths=paths)
    assert again.launcher.exact is True  # the saved choice applies next time too


def test_unknown_key_is_explained_not_ignored(env, monkeypatch):
    services, out = env
    drive(monkeypatch, services, ["z", "q"])
    assert "Type one of: 1, 2, 3, 4, ?, q" in out.export_text()


def test_start_goes_to_live_progress_and_quit_can_stop_it(env, monkeypatch):
    services, out = env
    ticks = {"n": 0}

    def sleep(_seconds):
        ticks["n"] += 1
        if ticks["n"] > 1:
            raise KeyboardInterrupt  # the user presses Ctrl+C in the live view

    monkeypatch.setattr(menu_module, "time", types.SimpleNamespace(sleep=sleep, time=time.time))
    script = drive(monkeypatch, services, ["1", "vqwatch.exe", "", "q", "n"])
    text = out.export_text()
    assert "Started vqwatch.exe" in text and "Watch progress" in text and "left" in text
    assert any("Keep vqwatch.exe running" in prompt for prompt in script.prompts)
    services.hooks.discover()
    assert "vqwatch.exe" not in services.hooks.active  # answered no: stopped


def test_looks_like_exe():
    assert looks_like_exe("Game.EXE") and looks_like_exe("bin/game") and looks_like_exe("a\\b.exe")
    assert not looks_like_exe("Genshin Impact")


def test_queue_remove_and_resume(paths):
    spawned = []
    queue = QuestQueue(paths, spawn=lambda notify: spawned.append(notify) or 0)
    assert queue.resume() is False  # nothing to run
    with queue._locked() as data:
        data["items"] = [{"name": n, "path": f"{n.lower()}.exe", "duration_minutes": 5} for n in "ABC"]
    assert queue.remove(1).name == "B"
    assert queue.remove(5) is None and queue.remove(-1) is None
    assert [item.name for item in queue.state().items] == ["A", "C"]
    assert queue.resume(notify=False) is True and spawned == [False]


def render(renderable):
    out = Console(record=True, width=110)
    out.print(renderable)
    return out.export_text()


def test_home_shows_status_and_actions():
    hook = Hook(
        "Vq Game",
        "vq.exe",
        1,
        time.time() + 300,
        "",
        suspended_at_start=suspended_seconds(),
        duration_seconds=600,
    )
    queue = QueueState(1, None, [QueueItem("Next Game", "next.exe", "", 15)])
    text = render(screens.home(None, ["Vesktop"], [hook], queue, [("success", "Done it.")]))
    for expected in (
        "● Not installed",
        "Vesktop can't earn quests",
        "▶ Vq Game",
        "left",
        "1 waiting",
        "next: Next Game",
        "✓ Done it.",
        "Start a quest",
        "Quit",
    ):
        assert expected in text


def test_confirm_card_defaults_to_queue_when_something_plays():
    exe = GameExecutable("game.exe")
    idle = render(screens.confirm_card("G", exe=exe, minutes=15, relaxed=True, playing=[], alternatives=0))
    busy = render(
        screens.confirm_card("G", exe=exe, minutes=15, relaxed=False, playing=["Other"], alternatives=2)
    )
    assert "Enter  Start" in idle and "q  Add to queue" in idle and "15 min + 1–5 min extra" in idle
    assert "Enter  Add to queue" in busy and "s  Start now" in busy and "15 min exactly" in busy
    assert "Other is playing" in busy and "2 others listed" in busy


def test_stop_what_is_playing_from_the_queue_screen(env, monkeypatch):
    services, out = env
    services.hooks.start("Vq Stop Me", "vqstopme.exe", 600)
    drive(monkeypatch, services, ["3", "s", "b", "q"])
    assert "Stopped Vq Stop Me." in out.export_text()
    services.hooks.discover()
    assert "vqstopme.exe" not in services.hooks.active
