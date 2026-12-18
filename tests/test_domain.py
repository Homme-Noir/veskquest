"""Pure rules: matching, quest text, executables, durations and record validation."""

# pylint: disable=missing-function-docstring

import pytest

from veskquest.domain.durations import DEFAULT_DURATION_MINUTES, resolve_minutes
from veskquest.domain.executables import extract_executables, sanitize_executable_path
from veskquest.domain.matching import fallback_queries, is_exact_match, rank_games, roblox_experience
from veskquest.domain.models import GameExecutable, HistoryEntry, QueueItem
from veskquest.domain.quest_text import parse_quest_text

GAMES = [
    {"name": "Warframe Companion"},
    {"name": "Warframe"},
    {"name": "Not It", "aliases": ["WF Legacy"]},
]


def names(apps):
    return [app["name"] for app in apps]


def test_exact_match_ranks_first():
    assert names(rank_games(GAMES, "warframe")) == ["Warframe", "Warframe Companion"]


def test_aliases_match():
    assert names(rank_games(GAMES, "wf legacy")) == ["Not It"]


def test_blank_query_matches_nothing():
    assert rank_games(GAMES, "   ") == []
    assert rank_games(GAMES, "***") == []


def test_spacing_and_symbols_are_ignored():
    assert names(rank_games([{"name": "EA Sports FC 27"}], "EASPORTS FC* 27")) == ["EA Sports FC 27"]
    assert is_exact_match({"name": "EA Sports FC 27"}, "easportsfc27")


def test_fallback_queries_drop_trailing_words_and_skip_filler():
    assert list(fallback_queries("RESIDENT EVIL SALE QUEST")) == [
        "RESIDENT EVIL SALE QUEST",
        "RESIDENT EVIL SALE",
        "RESIDENT EVIL",
        "RESIDENT",
    ]
    assert not list(fallback_queries("any of these select games"))


def test_roblox_experience():
    assert roblox_experience("Grow a Garden on Roblox") == "Grow a Garden"
    assert roblox_experience("ROBLOX") is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("  Warframe\n", ("Warframe", None)),
        (
            "Quest accepted!\nPlay Marvel Rivals™ for 15 minutes with your Discord client open.",
            ("Marvel Rivals", 15),
        ),
        ("play ROBLOX for 20 min", ("ROBLOX", 20)),
        ("Use the latest Firefox Browser for 15 minutes", ("Firefox Browser", 15)),
        ("Play Warframe for 0 minutes", ("Warframe", None)),
        ("Play Warframe for 999999 minutes", ("Warframe", None)),
        ("", ("", None)),
    ],
)
def test_parse_quest_text(text, expected):
    assert parse_quest_text(text) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("_retail_\\Wow.exe", "_retail_/wow.exe"),
        ("../../etc/passwd", "etc/passwd"),
        ("/abs/Game.EXE", "abs/game.exe"),
        (">game64.exe", "game64.exe"),
    ],
)
def test_sanitize_executable_path(raw, expected):
    assert sanitize_executable_path(raw) == expected


@pytest.mark.parametrize("raw", ["", "../..", "  /  ", "./."])
def test_sanitize_rejects_empty(raw):
    with pytest.raises(ValueError):
        sanitize_executable_path(raw)


def test_extract_executables_skips_launchers_mac_and_duplicates():
    app = {
        "executables": [
            {"is_launcher": True, "name": "launcher.exe", "os": "win32"},
            {"name": "game.app", "os": "darwin"},
            {"name": "bin/game.exe", "os": "win32"},
            {"name": ">game64.exe", "os": "win32", "arguments": "-x"},
            {"name": "bin/game.exe", "os": "win32"},
            {"name": 42, "os": "win32"},
            "garbage",
        ]
    }
    assert extract_executables(app) == [GameExecutable("bin/game.exe"), GameExecutable("game64.exe", "-x")]
    assert not extract_executables({"executables": None})


def test_resolve_minutes_priority():
    assert resolve_minutes(15, 20, 25, 30) == 15
    assert resolve_minutes(None, 20, 25, 30) == 20
    assert resolve_minutes(None, None, 25, 30) == 25
    assert resolve_minutes(None, None, None, 30) == 30
    assert resolve_minutes(0, -1, None, 0) == DEFAULT_DURATION_MINUTES  # nonsense falls through


def test_queue_item_validation():
    good = {"name": "A", "path": "a.exe", "arguments": "", "duration_minutes": 5}
    assert QueueItem.from_dict(good) == QueueItem("A", "a.exe", "", 5)
    for bad in (
        {**good, "duration_minutes": "5"},
        {**good, "duration_minutes": True},
        {**good, "path": ""},
        {**good, "name": None},
        "x",
        None,
        [1],
    ):
        assert QueueItem.from_dict(bad) is None


def test_history_entry_tolerates_unknown_keys_and_bad_types():
    entry = HistoryEntry.from_dict(
        {
            "name": "A",
            "path": "a.exe",
            "favorite": "yes",
            "last_used": "soon",
            "duration_minutes": -3,
            "added_by_future_version": 1,
        }
    )
    assert entry == HistoryEntry("A", "a.exe", "", False, 0.0, None)
    assert HistoryEntry.from_dict({"name": "A"}) is None
