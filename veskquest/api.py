"""API client module for querying Discord's detectable applications."""

from typing import Any, Dict, List, Optional
import requests


class DiscordAPIError(Exception):
    """Raised when communication with Discord API fails."""


class DiscordClient:
    """Handles communication with public Discord API endpoints."""

    DETECTABLE_URL: str = "https://discord.com/api/v9/applications/detectable"

    def __init__(self, timeout: int = 10) -> None:
        self.timeout = timeout
        self._cached_apps: Optional[List[Dict[str, Any]]] = None

    def fetch_detectable_games(self) -> List[Dict[str, Any]]:
        """Fetch detectable game definitions from Discord.

        Returns:
            List[Dict[str, Any]]: List of game dictionaries.

        Raises:
            DiscordAPIError: If the HTTP request fails.
        """
        if self._cached_apps is not None:
            return self._cached_apps

        try:
            response = requests.get(self.DETECTABLE_URL, timeout=self.timeout)
            response.raise_for_status()
            data: List[Dict[str, Any]] = response.json()
            self._cached_apps = data
            return self._cached_apps
        except (requests.RequestException, ValueError) as err:
            raise DiscordAPIError(f"Failed to fetch games list: {err}") from err

    def search_games(self, query: str) -> List[Dict[str, Any]]:
        """Search cached detectable games by query string.

        Args:
            query (str): The search string.

        Returns:
            List[Dict[str, Any]]: Matching games.
        """
        apps = self.fetch_detectable_games()
        query_norm = query.strip().lower()
        if not query_norm:
            return []

        results: List[Dict[str, Any]] = []
        for app in apps:
            name: str = app.get("name", "")
            if query_norm in name.lower():
                results.append(app)
        return results