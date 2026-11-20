"""API client module for querying Discord's detectable applications."""

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import requests


def default_cache_file() -> Path:
    """Return the on-disk location of the cached detectable games list."""
    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache_home) / "veskquest" / "detectable.json"


# Words that say nothing about which game is meant, e.g. in
# "Play any of these select games".
FILLER_WORDS = {
    "a", "an", "and", "any", "for", "game", "games", "in", "latest", "minutes", "of",
    "on", "or", "play", "quest", "sale", "select", "the", "these", "to", "use", "with", "your",
}


def normalize_name(name: str) -> str:
    """Lowercase and drop everything but letters and digits.

    Makes "EASPORTS FC* 27" and "EA Sports FC 27" compare equal.
    """
    return re.sub(r"[^0-9a-z]", "", name.lower())


class DiscordAPIError(Exception):
    """Raised when communication with Discord API fails."""


class DiscordClient:
    """Handles communication with public Discord API endpoints."""

    DETECTABLE_URL: str = "https://discord.com/api/v9/applications/detectable"
    CACHE_TTL_SECONDS: int = 24 * 60 * 60

    def __init__(self, timeout: int = 30, cache_file: Optional[Path] = None) -> None:
        self.timeout = timeout
        self.cache_file = cache_file or default_cache_file()
        self._cached_apps: Optional[List[Dict[str, Any]]] = None

    def _read_cache(self, max_age: Optional[float]) -> Optional[List[Dict[str, Any]]]:
        """Load the disk cache if it exists and is younger than ``max_age``."""
        try:
            if max_age is not None and time.time() - self.cache_file.stat().st_mtime > max_age:
                return None
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, list) else None

    def _write_cache(self, data: List[Dict[str, Any]]) -> None:
        """Persist the games list; failures are non-fatal."""
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = self.cache_file.with_suffix(".tmp")
            tmp_file.write_text(json.dumps(data), encoding="utf-8")
            tmp_file.replace(self.cache_file)
        except OSError:
            pass

    def fetch_detectable_games(self) -> List[Dict[str, Any]]:
        """Fetch detectable game definitions from Discord.

        Uses a disk cache that is refreshed once a day, and falls back to a
        stale cache when Discord cannot be reached.

        Returns:
            List[Dict[str, Any]]: List of game dictionaries.

        Raises:
            DiscordAPIError: If the HTTP request fails and no cache exists.
        """
        if self._cached_apps is not None:
            return self._cached_apps

        cached = self._read_cache(self.CACHE_TTL_SECONDS)
        if cached is not None:
            self._cached_apps = cached
            return self._cached_apps

        try:
            response = requests.get(self.DETECTABLE_URL, timeout=self.timeout)
            response.raise_for_status()
            data: List[Dict[str, Any]] = response.json()
            if not isinstance(data, list):
                raise ValueError("unexpected response format")
        except (requests.RequestException, ValueError) as err:
            stale = self._read_cache(max_age=None)
            if stale is not None:
                self._cached_apps = stale
                return self._cached_apps
            raise DiscordAPIError(f"Failed to fetch games list: {err}") from err

        self._write_cache(data)
        self._cached_apps = data
        return self._cached_apps

    def search_games(self, query: str) -> List[Dict[str, Any]]:
        """Search cached detectable games by query string.

        Exact name matches come first, then prefix matches, then any
        substring match on the name or one of its aliases. Each check also
        runs on names with spaces and punctuation removed.

        Args:
            query (str): The search string.

        Returns:
            List[Dict[str, Any]]: Matching games, best matches first.
        """
        query_norm = query.strip().lower()
        query_compact = normalize_name(query)
        if not query_norm or not query_compact:
            return []
        apps = self.fetch_detectable_games()

        ranked: List[tuple] = []
        for app in apps:
            names = [str(app.get("name", ""))]
            aliases = app.get("aliases")
            if isinstance(aliases, list):
                names.extend(str(alias) for alias in aliases)
            lowered = [n.lower() for n in names]
            compact = [normalize_name(n) for n in names]

            if query_norm in lowered or query_compact in compact:
                rank = 0
            elif any(n.startswith(query_norm) for n in lowered) or any(
                n.startswith(query_compact) for n in compact
            ):
                rank = 1
            elif any(query_norm in n for n in lowered) or any(query_compact in n for n in compact):
                rank = 2
            else:
                continue
            ranked.append((rank, len(names[0]), app))

        ranked.sort(key=lambda item: (item[0], item[1]))
        return [app for _, _, app in ranked]

    def search_with_fallback(self, query: str) -> Tuple[List[Dict[str, Any]], str]:
        """Search, and if nothing matches, retry with trailing words dropped.

        "RESIDENT EVIL SALE QUEST" finds nothing, but "RESIDENT EVIL" does.
        Queries made only of filler words ("any of these") are skipped.

        Returns:
            tuple: (matches, the query that produced them).
        """
        words = query.split()
        while words:
            candidate = " ".join(words)
            if any(normalize_name(w) not in FILLER_WORDS for w in words):
                results = self.search_games(candidate)
                if results:
                    return results, candidate
            words = words[:-1]
        return [], query
