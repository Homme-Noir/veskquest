"""Composition root: the one place that builds and wires the services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .infra.catalog import DetectableCatalog
from .infra.hooks import HookManager
from .paths import AppPaths
from .services.client_context import ClientContext
from .services.games import GameFinder
from .services.history import History
from .services.launcher import Launcher
from .services.ports import Decisions, Reporter
from .services.queue import QuestQueue
from .services.settings import Settings


@dataclass
class Services:
    """Everything a command needs, already connected."""

    paths: AppPaths
    hooks: HookManager
    history: History
    settings: Settings
    queue: QuestQueue
    clients: ClientContext
    finder: GameFinder
    launcher: Launcher
    reporter: Reporter


def build_services(
    reporter: Reporter,
    decisions: Decisions,
    *,
    paths: Optional[AppPaths] = None,
    cli_minutes: Optional[int] = None,
    notify: bool = True,
    exact: bool = False,
) -> Services:
    """Create the services for one run of veskquest."""
    paths = paths or AppPaths.from_env()
    hooks = HookManager(paths.hook_sandbox, notify=notify)
    history = History(paths.history_file)
    settings = Settings(paths.settings_file)
    queue = QuestQueue(paths)
    clients = ClientContext(paths)
    finder = GameFinder(DetectableCatalog(paths.detectable_cache), clients, reporter)
    launcher = Launcher(
        hooks=hooks,
        history=history,
        settings=settings,
        queue=queue,
        clients=clients,
        reporter=reporter,
        decisions=decisions,
        cli_minutes=cli_minutes,
        notify=notify,
        # --exact wins for this run; otherwise the saved choice applies.
        exact=exact or not settings.relaxed,
    )
    return Services(paths, hooks, history, settings, queue, clients, finder, launcher, reporter)
