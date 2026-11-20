"""Matching what the user typed or copied against Discord's games list."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

# Words that say nothing about which game is meant, e.g. in
# "Play any of these select games".
FILLER_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "for",
        "game",
        "games",
        "in",
        "latest",
        "minutes",
        "of",
        "on",
        "or",
        "play",
        "quest",
        "sale",
        "select",
        "the",
        "these",
        "to",
        "use",
        "with",
        "your",
    }
)
ROBLOX_EXPERIENCE = re.compile(r"^(?P<experience>.+?)\s+(?:on|in)\s+roblox\b", re.IGNORECASE)

App = Dict[str, Any]


def normalize_name(name: str) -> str:
    """Lowercase and keep only letters and digits.

    Makes "EASPORTS FC* 27" and "EA Sports FC 27" compare equal.
    """
    return re.sub(r"[^0-9a-z]", "", name.lower())


def app_names(app: Mapping[str, Any]) -> List[str]:
    """A game's name followed by its aliases."""
    names = [str(app.get("name", ""))]
    aliases = app.get("aliases")
    if isinstance(aliases, list):
        names.extend(str(alias) for alias in aliases)
    return names


def is_exact_match(app: Mapping[str, Any], query: str) -> bool:
    """Whether the game's name or one of its aliases equals ``query``."""
    wanted = normalize_name(query)
    return bool(wanted) and wanted in {normalize_name(n) for n in app_names(app)}


def _rank(app: Mapping[str, Any], query_lower: str, query_compact: str) -> Optional[int]:
    """0 = exact, 1 = prefix, 2 = substring, None = no match."""
    names = app_names(app)
    lowered = [n.lower() for n in names]
    compact = [normalize_name(n) for n in names]
    if query_lower in lowered or query_compact in compact:
        return 0
    if any(n.startswith(query_lower) for n in lowered) or any(n.startswith(query_compact) for n in compact):
        return 1
    if any(query_lower in n for n in lowered) or any(query_compact in n for n in compact):
        return 2
    return None


def rank_games(apps: Iterable[App], query: str) -> List[App]:
    """Games matching ``query``: exact names first, then prefixes, then substrings.

    Ties go to the shorter name. Every check also runs with spaces and
    punctuation removed.
    """
    query_lower = query.strip().lower()
    query_compact = normalize_name(query)
    if not query_lower or not query_compact:
        return []
    ranked: List[Tuple[int, int, App]] = []
    for app in apps:
        rank = _rank(app, query_lower, query_compact)
        if rank is not None:
            ranked.append((rank, len(str(app.get("name", ""))), app))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [app for _, _, app in ranked]


def fallback_queries(query: str) -> Iterator[str]:
    """``query``, then the same with trailing words dropped one at a time.

    "RESIDENT EVIL SALE QUEST" yields "RESIDENT EVIL SALE", "RESIDENT EVIL", ...
    Candidates made only of filler words ("any of these") are skipped.
    """
    words = query.split()
    while words:
        if any(normalize_name(word) not in FILLER_WORDS for word in words):
            yield " ".join(words)
        words = words[:-1]


def roblox_experience(query: str) -> Optional[str]:
    """The experience name in "<experience> on Roblox", else None."""
    match = ROBLOX_EXPERIENCE.match(query.strip())
    return match.group("experience") if match else None
