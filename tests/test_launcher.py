"""Launching, conflicts, fallbacks and queueing, through the service layer."""

# pylint: disable=missing-function-docstring

import json

import pytest

from veskquest.app import build_services
from veskquest.domain.models import GameExecutable, Target
from veskquest.errors import HookError
from veskquest.services.ports import BOTH, CANCEL, QUEUE, HeadlessDecisions, SilentReporter


class FakeDecisions:
    """Scripted answers."""

    def __init__(self, conflict=QUEUE, restart=False):
        self.interactive = True
        self.conflict, self.restart = conflict, restart

    def restart_running(self, game, remaining):  # pylint: disable=unused-argument
        return self.restart

    def resolve_conflict(self, game, running, can_queue):  # pylint: disable=unused-argument
        return self.conflict


def make(paths, decisions=None, **kwargs):
    services = build_services(
        SilentReporter(), decisions or HeadlessDecisions(), paths=paths, notify=False, **kwargs
    )
    queued = []
    services.queue.add = lambda item, notify=True: queued.append(item) or False  # type: ignore[assignment]
    services.queued = queued  # type: ignore[attr-defined]
    return services


@pytest.fixture(name="services")
def fixture_services(paths):
    services = make(paths, cli_minutes=1)
    yield services
    services.hooks.stop_all()


def target(name, exe, *alternatives, minutes=None):
    return Target(name, GameExecutable(exe), minutes, [GameExecutable(a) for a in alternatives])


def test_second_launch_keeps_the_running_hook(services):
    first = services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
    second = services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
    assert second is first and first.is_running


def test_same_game_under_another_executable_counts_as_running(services):
    first = services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
    assert services.launcher.launch(target("Warframe", "warframe.x64.exe"), confirm=False) is first


def test_restart_gives_a_fresh_hook(paths):
    services = make(paths, FakeDecisions(restart=True), cli_minutes=1)
    try:
        first = services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
        second = services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
        assert second is not first and second.is_running and not first.is_running
    finally:
        services.hooks.stop_all()


@pytest.mark.parametrize(
    "answer, running, queued",
    [
        (QUEUE, ["Warframe"], ["ROBLOX"]),
        (CANCEL, ["Warframe"], []),
        (BOTH, ["ROBLOX", "Warframe"], []),
    ],
)
def test_second_game_conflict_answers(paths, answer, running, queued):
    services = make(paths, FakeDecisions(conflict=answer), cli_minutes=1)
    try:
        services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
        services.launcher.launch(target("ROBLOX", "roblox.exe"), confirm=False)
        assert sorted(h.name for h in services.hooks.active.values()) == running
        assert [i.name for i in services.queued] == queued
    finally:
        services.hooks.stop_all()


def test_failed_executable_falls_through_to_the_next(services, monkeypatch):
    real_start = services.hooks.start

    def flaky(name, exe, *args, **kwargs):
        if exe == "broken.exe":
            raise HookError("nope")
        return real_start(name, exe, *args, **kwargs)

    monkeypatch.setattr(services.hooks, "start", flaky)
    hook = services.launcher.launch(target("Game", "broken.exe", "works.exe"), confirm=False)
    assert hook is not None and hook.executable == "works.exe"
    assert services.history.find("works.exe") is not None


def test_manual_executable_uses_its_remembered_duration(paths):
    """Regression: 'CustomApp.exe' typed by hand missed the 'customapp.exe' history entry."""
    services = make(paths)
    services.history.record("CustomApp.exe", "customapp.exe", "", 7)
    assert services.launcher.resolve_minutes(target("CustomApp.exe", "CustomApp.exe")) == 7


def test_enqueue_normalizes_and_records(services):
    assert services.launcher.enqueue(target("WoW", "_retail_\\Wow.exe", minutes=15))
    assert [(i.path, i.duration_minutes) for i in services.queued] == [("_retail_/wow.exe", 15)]
    assert services.launcher.enqueue(target("Nothing", "../..")) is False


def test_history_file_is_written(services, paths):
    services.launcher.launch(target("Warframe", "warframe.exe"), confirm=False)
    saved = json.loads(paths.history_file.read_text())
    assert saved[0]["path"] == "warframe.exe"
