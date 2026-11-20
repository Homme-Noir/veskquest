"""Loading and caching Discord's detectable games list."""

# pylint: disable=missing-function-docstring

import json
import os
import time

import pytest
import requests

from veskquest.errors import CatalogError
from veskquest.infra.catalog import DetectableCatalog


class FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, data, status=200):
        self.data, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def json(self):
        return self.data


def offline(*_args, **_kwargs):
    raise requests.ConnectionError("offline")


def test_fresh_cache_is_used_without_network(tmp_path):
    cache = tmp_path / "detectable.json"
    cache.write_text(json.dumps([{"name": "Warframe"}]))
    catalog = DetectableCatalog(cache, fetch=offline)
    assert [a["name"] for a in catalog.search("warframe")] == ["Warframe"]


def test_downloads_and_caches_when_missing(tmp_path):
    cache = tmp_path / "detectable.json"
    calls = []
    catalog = DetectableCatalog(cache, fetch=lambda *a, **k: calls.append(a) or FakeResponse([{"name": "X"}]))
    assert catalog.games() == [{"name": "X"}]
    assert json.loads(cache.read_text()) == [{"name": "X"}]
    catalog.games()
    assert len(calls) == 1  # kept in memory


def test_stale_cache_is_used_when_offline(tmp_path):
    cache = tmp_path / "detectable.json"
    cache.write_text(json.dumps([{"name": "Old"}]))
    old = time.time() - 3 * 24 * 3600
    os.utime(cache, (old, old))
    assert DetectableCatalog(cache, fetch=offline).games() == [{"name": "Old"}]


def test_no_cache_and_offline_raises(tmp_path):
    with pytest.raises(CatalogError):
        DetectableCatalog(tmp_path / "missing.json", fetch=offline).games()


def test_corrupt_entries_are_dropped(tmp_path):
    catalog = DetectableCatalog(
        tmp_path / "c.json", fetch=lambda *a, **k: FakeResponse([{"name": "Ok"}, None, {"id": 1}, "x"])
    )
    assert catalog.games() == [{"name": "Ok"}]


def test_fallback_search(tmp_path):
    cache = tmp_path / "c.json"
    cache.write_text(json.dumps([{"name": "Resident Evil 4"}]))
    catalog = DetectableCatalog(cache, fetch=offline)
    results, used = catalog.search_with_fallback("RESIDENT EVIL SALE QUEST")
    assert used == "RESIDENT EVIL" and [a["name"] for a in results] == ["Resident Evil 4"]
    assert catalog.search_with_fallback("any of these select games") == ([], "any of these select games")
