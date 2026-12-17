"""Recent/favorite games and settings."""

# pylint: disable=missing-function-docstring

import json

from veskquest.domain.durations import DEFAULT_DURATION_MINUTES
from veskquest.services.history import History
from veskquest.services.settings import Settings


def test_favorites_first_and_persisted(tmp_path):
    path = tmp_path / "history.json"
    history = History(path)
    history.record("Warframe", "warframe.exe")
    history.record("WoW", "_retail_/wow.exe")
    assert [e.name for e in history.entries()] == ["WoW", "Warframe"]
    history.toggle_favorite(history.entries()[1])
    assert [(e.name, e.favorite) for e in History(path).entries()] == [("Warframe", True), ("WoW", False)]


def test_recent_list_is_capped_but_keeps_favorites(tmp_path):
    history = History(tmp_path / "history.json")
    history.record("Fav", "fav.exe")
    history.toggle_favorite(history.entries()[0])
    for i in range(History.MAX_RECENT + 5):
        history.record(f"Game {i}", f"game{i}.exe")
    entries = history.entries()
    assert entries[0].name == "Fav" and len(entries) == History.MAX_RECENT + 1


def test_relaunch_moves_entry_to_top_without_duplicates(tmp_path):
    history = History(tmp_path / "history.json")
    for name in ("A", "B", "A"):
        history.record(name, f"{name.lower()}.exe")
    assert [e.name for e in history.entries()] == ["A", "B"]


def test_per_game_duration_survives_relaunch(tmp_path):
    history = History(tmp_path / "history.json")
    history.record("Warframe", "warframe.exe", duration_minutes=20)
    history.record("Warframe", "warframe.exe")
    assert History(tmp_path / "history.json").find("warframe.exe").duration_minutes == 20


def test_two_windows_dont_overwrite_each_other(tmp_path):
    path = tmp_path / "history.json"
    first, second = History(path), History(path)
    first.record("A", "a.exe")
    second.record("B", "b.exe")  # second never saw A in memory
    assert {e.name for e in History(path).entries()} == {"A", "B"}


def test_corrupt_history_entries_are_dropped_not_fatal(tmp_path):
    path = tmp_path / "history.json"
    path.write_text(
        json.dumps([{"name": "Ok", "path": "ok.exe", "last_used": "x", "new_key": 1}, {"broken": True}, 7])
    )
    assert [e.name for e in History(path).entries()] == ["Ok"]
    path.write_text("[not json")
    assert History(path).entries() == []


def test_default_duration_is_remembered_and_other_keys_kept(tmp_path):
    path = tmp_path / "settings.json"
    assert Settings(path).duration_minutes == DEFAULT_DURATION_MINUTES
    path.write_text(json.dumps({"theme": "dark"}))
    Settings(path).set_duration(15)
    assert Settings(path).duration_minutes == 15
    assert json.loads(path.read_text())["theme"] == "dark"
    path.write_text(json.dumps({"duration_minutes": True}))
    assert Settings(path).duration_minutes == DEFAULT_DURATION_MINUTES


def test_entries_recorded_in_the_same_clock_tick_keep_their_order(tmp_path, monkeypatch):
    """Regression (seen on Windows): equal timestamps made the recent list order random."""
    monkeypatch.setattr("veskquest.services.history.time.time", lambda: 1000.0)
    history = History(tmp_path / "history.json")
    for name in ("A", "B", "C"):
        history.record(name, f"{name.lower()}.exe")
    assert [e.name for e in History(tmp_path / "history.json").entries()] == ["C", "B", "A"]
