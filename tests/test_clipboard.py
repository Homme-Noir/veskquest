"""Tests for reading game names and quest text from the clipboard."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

from veskquest.clipboard import parse_quest_text


def test_plain_game_name():
    assert parse_quest_text("  Warframe\n") == ("Warframe", None)


def test_quest_text_gives_game_and_minutes():
    text = "Quest accepted!\nPlay Marvel Rivals™ for 15 minutes with your Discord client open."
    assert parse_quest_text(text) == ("Marvel Rivals", 15)


def test_short_minute_spelling():
    assert parse_quest_text("play ROBLOX for 20 min") == ("ROBLOX", 20)


def test_use_quest_drops_leading_filler():
    text = "Use the latest Firefox Browser for 15 minutes with your Discord client open"
    assert parse_quest_text(text) == ("Firefox Browser", 15)
