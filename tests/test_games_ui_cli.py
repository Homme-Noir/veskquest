"""Target collection, terminal rendering and argument parsing."""

# pylint: disable=missing-function-docstring

import json
import time

import pytest
from rich.console import Console

from veskquest.cli import parse_args
from veskquest.domain.models import QueueItem
from veskquest.infra.catalog import DetectableCatalog
from veskquest.infra.hooks import Hook
from veskquest.services.client_context import ClientContext
from veskquest.services.games import GameFinder
from veskquest.services.ports import SilentReporter
from veskquest.services.queue import QueueState
from veskquest.ui import console as ui

GAMES = [
    {"id": "1", "name": "Resident Evil", "executables": [{"name": "re.exe", "os": "win32"}]},
    {"id": "2", "name": "Resident Evil 4", "executables": [{"name": "re4.exe", "os": "win32"}]},
    {"id": "3", "name": "Warframe", "executables": [{"name": "warframe.x64.exe", "os": "win32"}]},
    {"id": "4", "name": "Mac Only", "executables": [{"name": "mac", "os": "darwin"}]},
]


@pytest.fixture(name="finder")
def fixture_finder(paths):
    paths.detectable_cache.parent.mkdir(parents=True, exist_ok=True)
    paths.detectable_cache.write_text(json.dumps(GAMES))
    reporter = SilentReporter()
    return GameFinder(DetectableCatalog(paths.detectable_cache), ClientContext(paths), reporter)


def test_collect_targets_exact_names_and_exes(finder):
    targets = finder.collect_targets(["warframe", "Mac Only"], ["Custom.exe"], None)
    assert [(t.name, t.exe.path) for t in targets] == [
        ("Warframe", "warframe.x64.exe"),
        ("Custom.exe", "Custom.exe"),
    ]
    assert any("nothing for veskquest to imitate" in m for m in finder.reporter.messages)


def test_clipboard_quest_title_with_extra_words_is_accepted(finder):
    """Regression: --paste skipped "RESIDENT EVIL SALE QUEST" that the menu accepted."""
    targets = finder.collect_targets([], [], ("RESIDENT EVIL SALE QUEST", 15))
    assert [(t.name, t.minutes) for t in targets] == [("Resident Evil", 15)]


def test_typed_name_with_extra_words_asks_did_you_mean(finder):
    assert finder.collect_targets(["RESIDENT EVIL SALE QUEST"], [], None) == []
    assert any("Did you mean" in m for m in finder.reporter.messages)


@pytest.mark.parametrize("text", ["Weird [/] game", "Tag [/bold] x", "[red]sneaky", "a\\[b"])
def test_markup_in_external_text_never_crashes(monkeypatch, text):
    """Regression: '[/...]' in a game name or clipboard text raised MarkupError."""
    out = Console(record=True, width=200)
    monkeypatch.setattr(ui, "console", out)
    reporter = ui.ConsoleReporter(out)
    for level in (reporter.info, reporter.success, reporter.warn, reporter.error, reporter.hint):
        level(f"Matched '{text}'.")
    hook = Hook(text, text, 1, time.time() + 60, "")
    ui.display_now_playing([hook], QueueState(None, None, [QueueItem(text, "x.exe", "", 5)]))
    assert text in out.export_text()


def test_now_playing_shows_queue_problems(monkeypatch):
    out = Console(record=True, width=200)
    monkeypatch.setattr(ui, "console", out)
    state = QueueState(
        None, None, [QueueItem("ROBLOX", "roblox.exe", "", 15)], last_error="couldn't start 'X'"
    )
    ui.display_now_playing([], state, None, ["2026-11-20 ERROR couldn't start 'X'"])
    text = out.export_text()
    assert "Queue problem" in text and "waiting (queue stopped)" in text and "ROBLOX" in text


@pytest.mark.parametrize(
    "argv",
    [
        ["--duration", "0"],
        ["--background"],
        ["--queue"],
        ["-g", "x", "-b", "-q"],
        ["-g", "x", "-s", "-q"],
    ],
)
def test_invalid_argument_combinations(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_valid_arguments():
    args = parse_args(["-g", "Warframe", "-g", "ROBLOX", "--queue", "--no-notify", "-d", "15"])
    assert args.game == ["Warframe", "ROBLOX"] and args.queue and args.no_notify and args.duration == 15
