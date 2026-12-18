"""Command line entry point: parse arguments, build services, run one command."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from typing import List, NoReturn, Optional

from . import __version__
from .app import Services, build_services
from .domain.models import QueueItem
from .errors import VeskquestError
from .infra import stream_window
from .infra.hooks import HookManager
from .infra.stream_window import STREAM_WINDOW_FLAG
from .oscompat import launched_by_double_click
from .paths import AppPaths
from .services.client_context import ClientContext
from .services.clipboard_input import read_pasted
from .services.ports import HeadlessDecisions
from .services.queue import NO_NOTIFY_FLAG, RUNNER_FLAG, QuestQueue, QueueRunner
from .ui import console as ui
from .ui.decisions import InteractiveDecisions
from .ui.menu import Menu


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse and validate command line arguments."""
    parser = argparse.ArgumentParser(
        prog="veskquest",
        description="Make the Discord desktop app detect a game as running, for Discord Quests.",
    )
    add = parser.add_argument
    add(
        "-g",
        "--game",
        action="append",
        default=[],
        metavar="NAME",
        help="search Discord's database and spoof the best match (repeatable)",
    )
    add(
        "-e",
        "--exe",
        action="append",
        default=[],
        metavar="EXE",
        help="spoof an exact executable name, e.g. 'game.exe' (repeatable)",
    )
    add(
        "-p",
        "--paste",
        action="store_true",
        help="use the game name or quest text ('Play X for 15 minutes') on the clipboard",
    )
    add(
        "-d",
        "--duration",
        type=int,
        metavar="MINUTES",
        help="minutes each hook runs (default: remembered per game, else your saved default)",
    )
    add("-b", "--background", action="store_true", help="start the hooks and return to the shell")
    add(
        "-s",
        "--stream",
        action="store_true",
        help="also open a window titled after the game, to screen-share for stream quests",
    )
    add(
        "-q",
        "--queue",
        action="store_true",
        help="add the games to the background queue (run one after another)",
    )
    add(
        "--exact",
        action="store_true",
        help="run for exactly the set minutes, with no random extra time or rest between queued games",
    )
    add("--list", action="store_true", help="show running hooks and the queue")
    add("--stop", action="store_true", help="stop the queue and every hook")
    add("--check", action="store_true", help="only report whether the Discord app is ready, then exit")
    add("--no-launch", action="store_true", help="never offer to start or restart the Discord client")
    add(NO_NOTIFY_FLAG, action="store_true", help="don't send a desktop notification when a timer ends")
    add(RUNNER_FLAG, action="store_true", help=argparse.SUPPRESS)
    add("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if args.duration is not None and args.duration <= 0:
        parser.error("--duration must be a positive number of minutes")
    has_targets = bool(args.game or args.exe or args.paste)
    if (args.background or args.queue) and not has_targets:
        parser.error("--background and --queue need --game, --exe or --paste")
    if args.background and args.queue:
        parser.error("--queue already runs in the background; use one or the other")
    if args.stream and args.queue:
        parser.error("--stream can't be combined with --queue")
    return args


# --- commands ---------------------------------------------------------------------


def run_queue(notify: bool) -> int:
    """Body of the detached queue runner."""
    paths = AppPaths.from_env()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    context = ClientContext(paths)

    def style_for(item: QueueItem) -> str:
        context.refresh()
        return context.hook_style(item.path)

    QueueRunner(QuestQueue(paths), HookManager(paths.hook_sandbox, notify=notify), style_for=style_for).run()
    return 0


def check() -> int:
    """Report client readiness; exit code 0 when ready."""
    context = ClientContext(AppPaths.from_env())
    best = context.client
    ui.display_client_status(context.statuses, best, context.unsupported_running)
    return 0 if best and best.ready else 1


def list_running(services: Services) -> int:
    """Show running hooks and the queue."""
    services.launcher.refresh_running()
    ui.display_now_playing(
        list(services.hooks.active.values()),
        services.queue.state(),
        services.queue.last_log_lines(3),
    )
    return 0


def stop(services: Services) -> int:
    """Stop the queue and every hook."""
    services.hooks.discover()
    count = len(services.hooks.active)  # counted first: the runner stops its own game as it exits
    services.launcher.stop_everything()
    services.reporter.success(f"Stopped the queue and {count} game(s).")
    return 0


def headless(services: Services, args: argparse.Namespace) -> int:
    """Launch or queue games given on the command line, without the menu.

    In the foreground this waits until every hook finishes; in the
    background (or when queueing) it returns right after.
    """
    warn_about_client(services)

    pasted = read_pasted(services.reporter) if args.paste else None
    targets = services.finder.collect_targets(args.game, args.exe, pasted)
    if not targets:
        return 1

    if args.queue:
        queued = [services.launcher.enqueue(target) for target in targets]
        services.reporter.info(
            "The queue runs in the background; you'll get a notification as each game "
            "finishes. See it with 'veskquest --list'."
        )
        return 0 if all(queued) else 1

    started = [services.launcher.launch(target, stream=args.stream) for target in targets]
    if not any(started):
        return 1
    if args.background:
        services.hooks.release_owned()
        services.reporter.info(
            "Running in the background. You'll get a notification when time is up. "
            "Stop early with 'veskquest --stop'."
        )
        return 0 if all(started) else 1

    services.reporter.info("Hooks running. Press Ctrl+C to stop.")
    while any(hook.owned for hook in services.hooks.active.values()):
        time.sleep(1)
        for finished in services.hooks.prune_finished():
            services.reporter.success(f"Hook '{finished.executable}' finished its timer.")
    return 0 if all(started) else 1


def warn_about_client(services: Services) -> None:
    """Say up front when quests can't progress (no Discord app, or a browser-based client)."""
    context = services.clients
    if context.client is None:
        services.reporter.warn(
            "The Discord desktop app wasn't found. Quests only progress in the official app: "
            "https://discord.com/download"
        )
    else:
        for issue in context.client.problems():
            services.reporter.warn(issue)
    if context.unsupported_running:
        services.reporter.warn(
            f"{', '.join(context.unsupported_running)} can't make quest progress (Discord only counts its "
            "own desktop app). Keep the official Discord app open while quests run."
        )


def _exit_on_signal(*_: object) -> NoReturn:
    raise SystemExit(0)


def main(argv: Optional[List[str]] = None) -> None:
    """Program entry point."""
    if argv is None and len(sys.argv) >= 5 and sys.argv[1] == STREAM_WINDOW_FLAG:
        # Internal: the stream window runs in its own helper process.
        sys.exit(stream_window.run(sys.argv[2], int(sys.argv[3]), int(sys.argv[4])))
    args = parse_args(argv)
    notify = not args.no_notify
    if args.run_queue:
        sys.exit(run_queue(notify))
    if args.check:
        sys.exit(check())

    interactive = not (args.game or args.exe or args.paste or args.list or args.stop)
    reporter = ui.ConsoleReporter()
    decisions = InteractiveDecisions() if interactive else HeadlessDecisions()
    try:
        services = build_services(
            reporter, decisions, cli_minutes=args.duration, notify=notify, exact=args.exact
        )
    except VeskquestError as err:
        reporter.error(str(err))
        sys.exit(1)

    if args.list:
        sys.exit(list_running(services))
    if args.stop:
        sys.exit(stop(services))

    code = run_session(services, args, interactive, reporter)
    if interactive and launched_by_double_click():
        # The console window closes with the program; let the last message be read.
        try:
            input("Press Enter to close...")
        except EOFError:
            pass
    sys.exit(code)


def run_session(
    services: Services, args: argparse.Namespace, interactive: bool, reporter: ui.ConsoleReporter
) -> int:
    """Run the menu or a one-shot command; this session's own hooks stop when it ends."""
    # Closing the terminal or `kill` should still clean up this session's hooks.
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _exit_on_signal)
    try:
        if interactive:
            Menu(services).run(offer_launch=not args.no_launch)
            return 0
        return headless(services, args)
    except (KeyboardInterrupt, EOFError):
        ui.console.print("\n[yellow]Interrupted. Cleaned up this session's hooks.[/yellow]")
        return 0
    except VeskquestError as err:
        reporter.error(str(err))
        return 1
    finally:
        services.hooks.stop_owned()
