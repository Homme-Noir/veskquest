"""Discord's public list of detectable games, cached on disk."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from ..domain.matching import fallback_queries, rank_games
from ..errors import CatalogError
from .jsonstore import read_json, write_json_atomic

App = Dict[str, Any]
Fetcher = Callable[..., Any]


class DetectableCatalog:
    """Loads Discord's games list (about 13 MB) and searches it.

    The list is cached for a day. When Discord can't be reached, a stale
    cache is used rather than failing.
    """

    URL = "https://discord.com/api/v9/applications/detectable"
    CACHE_TTL_SECONDS = 24 * 60 * 60

    def __init__(
        self,
        cache_file: Path,
        timeout: float = 30,
        fetch: Fetcher = requests.get,
    ) -> None:
        self.cache_file = cache_file
        self.timeout = timeout
        self._fetch = fetch
        self._apps: Optional[List[App]] = None

    @staticmethod
    def _valid(data: Any) -> Optional[List[App]]:
        """Keep only well-formed entries, or None if ``data`` isn't a list."""
        if not isinstance(data, list):
            return None
        return [app for app in data if isinstance(app, dict) and isinstance(app.get("name"), str)]

    def _cache_age(self) -> Optional[float]:
        try:
            return time.time() - self.cache_file.stat().st_mtime
        except OSError:
            return None

    def games(self) -> List[App]:
        """Every detectable game.

        Raises:
            CatalogError: If the list can't be downloaded and there is no cache.
        """
        if self._apps is not None:
            return self._apps

        age = self._cache_age()
        if age is not None and age <= self.CACHE_TTL_SECONDS:
            cached = self._valid(read_json(self.cache_file))
            if cached:
                self._apps = cached
                return cached

        try:
            response = self._fetch(self.URL, timeout=self.timeout)
            response.raise_for_status()
            fresh = self._valid(response.json())
            if not fresh:
                raise ValueError("unexpected response format")
        except (requests.RequestException, ValueError) as err:
            stale = self._valid(read_json(self.cache_file))
            if stale:
                self._apps = stale
                return stale
            raise CatalogError(f"Couldn't load Discord's games list: {err}") from err

        write_json_atomic(self.cache_file, fresh, indent=None)
        self._apps = fresh
        return fresh

    def search(self, query: str) -> List[App]:
        """Games matching ``query``, best first."""
        if not query.strip():
            return []
        return rank_games(self.games(), query)

    def search_with_fallback(self, query: str) -> Tuple[List[App], str]:
        """Search, retrying with trailing words dropped when nothing matches.

        Returns:
            tuple: (matches, the query that produced them).
        """
        for candidate in fallback_queries(query):
            results = self.search(candidate)
            if results:
                return results, candidate
        return [], query
