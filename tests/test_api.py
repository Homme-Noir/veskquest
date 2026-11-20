"""Tests for searching Discord's detectable games list."""
# Test names describe the behavior; docstrings would only repeat them.
# pylint: disable=missing-function-docstring

import json

from veskquest.api import DiscordClient

GAMES = [
    {"name": "Warframe Companion", "executables": []},
    {"name": "Warframe", "executables": []},
    {"name": "Not It", "aliases": ["WF Legacy"], "executables": []},
]


def make_client(tmp_path, games=None):
    cache = tmp_path / "detectable.json"
    cache.write_text(json.dumps(GAMES if games is None else games))
    return DiscordClient(cache_file=cache)


def test_search_ranks_exact_match_first(tmp_path):
    client = make_client(tmp_path)
    names = [app["name"] for app in client.search_games("warframe")]
    assert names == ["Warframe", "Warframe Companion"]


def test_search_matches_aliases(tmp_path):
    client = make_client(tmp_path)
    assert [app["name"] for app in client.search_games("wf legacy")] == ["Not It"]


def test_blank_query_returns_nothing(tmp_path):
    assert make_client(tmp_path).search_games("   ") == []


def test_ignores_spacing_and_symbols(tmp_path):
    client = make_client(tmp_path, [{"name": "EA Sports FC 27", "executables": []}])
    assert [app["name"] for app in client.search_games("EASPORTS FC* 27")] == ["EA Sports FC 27"]


def test_fallback_drops_trailing_words(tmp_path):
    client = make_client(tmp_path, [{"name": "Resident Evil 4", "executables": []}])
    results, used = client.search_with_fallback("RESIDENT EVIL SALE QUEST")
    assert used == "RESIDENT EVIL"
    assert [app["name"] for app in results] == ["Resident Evil 4"]


def test_fallback_never_searches_only_filler_words(tmp_path):
    client = make_client(tmp_path, [{"name": "Company of Heroes", "executables": []}])
    assert client.search_with_fallback("any of these select games") == (
        [], "any of these select games"
    )
