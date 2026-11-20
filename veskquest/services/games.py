"""Finding games in Discord's list and turning them into launch targets."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..domain.executables import extract_executables
from ..domain.matching import is_exact_match, roblox_experience
from ..domain.models import GameExecutable, Target
from ..errors import CatalogError
from ..infra.catalog import DetectableCatalog
from .client_context import ClientContext
from .ports import Reporter

App = Dict[str, Any]
UNKNOWN_GAME_WARNING = (
    "This game isn't in your client's built-in games list, so it probably "
    "won't be detected. Updating the client may help."
)


@dataclass
class SearchOutcome:
    """Result of looking up a query."""

    query: str
    used_query: str
    results: List[App] = field(default_factory=list)

    @property
    def shortened(self) -> bool:
        """Whether results came from a shortened query."""
        return self.used_query != self.query


class GameFinder:
    """Searches the catalog and ranks executables by what the client can detect."""

    def __init__(self, catalog: DetectableCatalog, clients: ClientContext, reporter: Reporter) -> None:
        self.catalog = catalog
        self.clients = clients
        self.reporter = reporter

    def find(self, query: str) -> SearchOutcome:
        """Search, explaining Roblox experiences and falling back to shorter text."""
        query = query.strip()
        experience = roblox_experience(query)
        if experience:
            self.reporter.warn(
                f"'{experience}' is a Roblox experience. Discord can only see Roblox itself "
                "running, so this quest may not count."
            )
            query = "ROBLOX"
        try:
            with self.reporter.busy("Loading Discord's detectable games list..."):
                results, used = self.catalog.search_with_fallback(query)
        except CatalogError as err:
            self.reporter.error(str(err))
            return SearchOutcome(query, query)
        if not results:
            self.reporter.warn(
                f"No game on Discord matches '{query}'. Quest titles like 'any of these "
                "select games' aren't game names; copy the game's own name instead."
            )
        elif used != query:
            self.reporter.info(f"Nothing matched '{query}'; showing results for '{used}'.")
        return SearchOutcome(query, used, results)

    def ranked_executables(self, app: App) -> List[GameExecutable]:
        """A game's executables, the ones the client can detect first."""
        exes = extract_executables(app)
        return sorted(exes, key=lambda exe: self.clients.bundled.knows_executable(exe.path) is False)

    def can_detect(self, app: App) -> Optional[bool]:
        """Whether the client's bundled list has this game (None if unknown)."""
        return self.clients.bundled.knows_app(app.get("id"))

    def can_detect_exe(self, exe: GameExecutable) -> Optional[bool]:
        """Whether the client's bundled list has this executable (None if unknown)."""
        return self.clients.bundled.knows_executable(exe.path)

    def target_from_app(self, app: App, minutes: Optional[int] = None) -> Optional[Target]:
        """Best target for a game, without asking anything (None if nothing to imitate)."""
        exes = self.ranked_executables(app)
        if not exes:
            return None
        return Target(str(app.get("name")), exes[0], minutes, exes[1:])

    def report_unspoofable(self, app: App) -> None:
        """Explain why a game that exists can't be imitated."""
        self.reporter.warn(
            f"Found '{app.get('name')}', but Discord lists no Windows or Linux executable "
            "for it, so there's nothing for veskquest to imitate."
        )

    def auto_target(
        self, outcome: SearchOutcome, minutes: Optional[int], from_clipboard: bool
    ) -> Tuple[Optional[Target], bool]:
        """Pick a target without asking, when the match is unambiguous.

        An exact name match is accepted. For clipboard text, an exact match
        of the *shortened* query is accepted too ("RESIDENT EVIL SALE
        QUEST" -> "Resident Evil"), since quest titles carry extra words.

        Returns:
            tuple: (target or None, whether the choice was confident).
        """
        if not outcome.results:
            return None, False
        best = outcome.results[0]
        exact = is_exact_match(best, outcome.used_query)
        confident = exact and (not outcome.shortened or from_clipboard)
        if not confident:
            return None, False
        target = self.target_from_app(best, minutes)
        if target is None:
            self.report_unspoofable(best)
        return target, True

    def collect_targets(
        self, games: List[str], exes: List[str], pasted: Optional[Tuple[str, Optional[int]]]
    ) -> List[Target]:
        """Resolve command line game names, executables and clipboard text, without prompts."""
        targets: List[Target] = []
        queries: List[Tuple[str, Optional[int], bool]] = [(q, None, False) for q in games]
        if pasted:
            queries.append((pasted[0], pasted[1], True))
        for query, minutes, from_clipboard in queries:
            outcome = self.find(query)
            if not outcome.results:
                continue
            target, confident = self.auto_target(outcome, minutes, from_clipboard)
            if confident:
                if target:
                    targets.append(target)
                continue
            if outcome.shortened:
                names = ", ".join(str(app.get("name")) for app in outcome.results[:5])
                self.reporter.warn(f"Skipped '{query}'. Did you mean: {names}?")
                continue
            target = self.target_from_app(outcome.results[0], minutes)
            if target is None:
                self.report_unspoofable(outcome.results[0])
                continue
            self.reporter.info(f"Best match for '{query}': {target.name}")
            targets.append(target)
        targets += [Target(exe, GameExecutable(exe)) for exe in exes]
        return targets
