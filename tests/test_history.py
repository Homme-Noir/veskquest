"""Tests for the recent and favorite games list."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

from veskquest.history import History


def test_favorites_first_and_persisted(tmp_path):
    path = tmp_path / "history.json"
    history = History(path)
    history.record("Warframe", "warframe.exe")
    history.record("WoW", "_retail_/wow.exe")
    assert [e.name for e in history.entries()] == ["WoW", "Warframe"]

    history.toggle_favorite(history.entries()[1])
    reloaded = History(path)
    assert [(e.name, e.favorite) for e in reloaded.entries()] == [
        ("Warframe", True),
        ("WoW", False),
    ]


def test_recent_list_is_capped_but_keeps_favorites(tmp_path):
    history = History(tmp_path / "history.json")
    history.record("Fav", "fav.exe")
    history.toggle_favorite(history.entries()[0])
    for i in range(History.MAX_RECENT + 5):
        history.record(f"Game {i}", f"game{i}.exe")

    entries = history.entries()
    assert entries[0].name == "Fav"
    assert len(entries) == History.MAX_RECENT + 1


def test_relaunch_moves_entry_to_top_without_duplicates(tmp_path):
    history = History(tmp_path / "history.json")
    history.record("A", "a.exe")
    history.record("B", "b.exe")
    history.record("A", "a.exe")
    assert [e.name for e in history.entries()] == ["A", "B"]
