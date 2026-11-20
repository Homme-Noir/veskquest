"""Tests for remembered default and per-game durations."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

from veskquest.history import History
from veskquest.settings import DEFAULT_DURATION_MINUTES, Settings


def test_default_duration_is_remembered(tmp_path):
    path = tmp_path / "settings.json"
    assert Settings(path).duration_minutes == DEFAULT_DURATION_MINUTES
    Settings(path).set_duration(15)
    assert Settings(path).duration_minutes == 15


def test_per_game_duration_survives_relaunch(tmp_path):
    history = History(tmp_path / "history.json")
    history.record("Warframe", "warframe.exe", duration_minutes=20)
    history.record("Warframe", "warframe.exe")  # later launch without a specific time
    assert History(tmp_path / "history.json").find("warframe.exe").duration_minutes == 20
