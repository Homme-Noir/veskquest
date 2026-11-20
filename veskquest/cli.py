"""Command line entry point and interactive menu for veskquest."""

import argparse
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from rich.prompt import Confirm, Prompt

from . import __version__, clients, stream_window, ui
from .api import DiscordAPIError, DiscordClient, normalize_name
from .clipboard import ClipboardError, parse_quest_text, read_clipboard
from .history import History
from .questqueue import RUNNER_FLAG, QuestQueue, QueueItem
from .settings import Settings
from .spoofer import ActiveProcess, GameExecutable, ProcessSpoofer

DETECTION_HINT = "Vesktop's arRPC scans every 5 seconds, so it may take a moment to appear."
ROBLOX_EXPERIENCE = re.compile(r"^(?P<experience>.+?)\s+(?:on|in)\s+roblox\b", re.IGNORECASE)
UNKNOWN_GAME_WARNING = (
    "This game is not in your client's built-in games list, so it "
    "probably won't be detected. Updating the client may help."
)


@dataclass
class Target:
    """A game picked for launching or queueing."""

    name: str
    exe: GameExecutable
    # Minutes that belong to this game (from quest text or the user);
    # None means "use the remembered or default duration".
    minutes: Optional[int] = None
    # Other executables of the same game, tried in order if arRPC
    # doesn't pick up the first one.
    alternatives: List[GameExecutable] = field(default_factory=list)


class VeskquestApp:
    """Coordinates API interactions, process spoofing, and UI control flow."""

    def __init__(self, duration_minutes: Optional[int] = None, notify: bool = True) -> None:
        self.api = DiscordClient()
        self.spoofer = ProcessSpoofer(notify=notify)
        self.history = History()
        self.settings = Settings()
        self.queue = QuestQueue()
        self.bundled = clients.BundledDatabase(None)
        self.refresh_clients()
        # Set when --duration was given; it then wins over remembered values.
        self.cli_minutes = duration_minutes
        # True in the menu; one-shot commands must never wait for input.
        self.interactive = False

    def refresh_clients(self) -> None:
        """Re-read which Discord clients are installed and running."""
        self.statuses = clients.get_statuses()
        self.client = clients.primary(self.statuses)
        self.monitor = clients.DetectionMonitor(self.statuses)
        bundled_path = clients.find_database_file(self.client) if self.client else None
        if self.bundled.path != bundled_path:
            self.bundled = clients.BundledDatabase(bundled_path)

    @property
    def client_name(self) -> str:
        """Name of the client veskquest works with, for messages."""
        return self.client.spec.name if self.client else "your Discord client"

    # --- picking games ---------------------------------------------------

    def resolve_minutes(self, target: Target) -> int:
        """Duration for a target: explicit > --duration > remembered > default."""
        if target.minutes:
            return target.minutes
        if self.cli_minutes:
            return self.cli_minutes
        entry = self.history.find(target.exe.path, target.exe.arguments)
        if entry and entry.duration_minutes:
            return entry.duration_minutes
        return self.settings.duration_minutes

    def ranked_executables(self, app: Dict[str, Any]) -> List[GameExecutable]:
        """A game's executables, the ones the client can detect first."""
        exes = self.spoofer.extract_executables(app)
        return sorted(exes, key=lambda exe: self.bundled.knows_executable(exe.path) is False)

    def best_executable(self, app: Dict[str, Any]) -> Optional[GameExecutable]:
        """First executable the client can detect, else the first one listed."""
        exes = self.ranked_executables(app)
        return exes[0] if exes else None

    @staticmethod
    def is_exact_match(app: Dict[str, Any], query: str) -> bool:
        """Whether the game's name or an alias equals the query."""
        names = [app.get("name")] + list(app.get("aliases") or [])
        return normalize_name(query) in {normalize_name(str(n)) for n in names}

    def target_from_app(
        self, app: Dict[str, Any], minutes: Optional[int] = None
    ) -> Optional[Target]:
        """Best target for a game, without asking anything."""
        exes = self.ranked_executables(app)
        if not exes:
            return None
        return Target(str(app.get("name")), exes[0], minutes, exes[1:])

    def find_games(self, query: str) -> Tuple[List[Dict[str, Any]], str]:
        """Search, explaining Roblox experiences and falling back to shorter text.

        Returns:
            tuple: (matches, the query that produced them).
        """
        roblox = ROBLOX_EXPERIENCE.match(query.strip())
        if roblox:
            ui.console.print(
                f"[yellow]! '{roblox.group('experience')}' is a Roblox experience. Discord "
                "can only see Roblox itself running, so this quest may not count.[/yellow]"
            )
            query = "ROBLOX"
        with ui.console.status("[cyan]Loading Discord's detectable games list..."):
            try:
                results, used = self.api.search_with_fallback(query)
            except DiscordAPIError as err:
                ui.console.print(f"[red]Error:[/red] {err}")
                return [], query
        if not results:
            ui.console.print(
                f"[yellow]No game on Discord matches '{query}'. Quest titles like "
                "'any of these select games' aren't game names; copy the game's "
                "own name instead.[/yellow]"
            )
        elif used != query:
            ui.console.print(
                f"[cyan]Nothing matched '{query}'; showing results for '{used}'.[/cyan]"
            )
        return results, used

    def _report_unspoofable(self, app: Dict[str, Any]) -> None:
        """Explain why a game that exists can't be spoofed."""
        ui.console.print(
            f"[yellow]Found '{app.get('name')}', but Discord lists no Windows or Linux "
            "executable for it, so there's nothing for veskquest to imitate.[/yellow]"
        )

    def pick_game(
        self, query: str, minutes: Optional[int] = None, auto: bool = False
    ) -> Optional[Target]:
        """Search and let the user choose a game and executable.

        With ``auto``, an exact name match is chosen without asking.
        """
        results, used = self.find_games(query)
        if not results:
            return None

        if auto and used == query and self.is_exact_match(results[0], used):
            target = self.target_from_app(results[0], minutes)
            if target is None:
                self._report_unspoofable(results[0])
                return None
            ui.console.print(f"[green]Matched '{target.name}'.[/green]")
            return target

        selected_app = self._choose_from_list(results)
        if selected_app is None:
            return None
        exes = self.spoofer.extract_executables(selected_app)
        if not exes:
            self._report_unspoofable(selected_app)
            return None

        chosen_exe, alternatives = self.choose_executable(selected_app, exes)
        return Target(str(selected_app.get("name")), chosen_exe, minutes, alternatives)

    def _choose_from_list(self, results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Show up to 10 matches and return the one the user picks."""
        shown = results[:10]
        plural = "match" if len(results) == 1 else "matches"
        ui.console.print(f"\n[green]Found {len(results)} {plural}:[/green]")
        for idx, app in enumerate(shown, start=1):
            exes = self.ranked_executables(app)
            # The executable tells apart entries with the same name.
            note = f" [dim]{exes[0].path}[/dim]" if exes else ""
            if not exes:
                note = " [dim red](no PC executable, can't be spoofed)[/dim red]"
            elif self.bundled.knows_app(app.get("id")) is False:
                note += f" [dim red]({self.client_name} can't detect this one)[/dim red]"
            ui.console.print(f"[{idx}] [bold]{app.get('name')}[/bold]{note}")

        choice_str = ui.prompt("Select game number (or press Enter to cancel):")
        if not choice_str.isdigit():
            return None
        idx = int(choice_str) - 1
        if not 0 <= idx < len(shown):
            ui.console.print("[red]Invalid index selection.[/red]")
            return None
        return shown[idx]

    def choose_executable(
        self, app: Dict[str, Any], exes: List[GameExecutable]
    ) -> Tuple[GameExecutable, List[GameExecutable]]:
        """Let the user pick one of a game's executables.

        Returns:
            tuple: (chosen executable, fallbacks to try if it isn't detected).
        """
        ranked = self.ranked_executables(app)
        chosen_exe = ranked[0]
        alternatives = ranked[1:]
        if len(exes) > 1:
            ui.console.print("[cyan]Multiple executables available:[/cyan]")
            for e_idx, exe in enumerate(exes, start=1):
                note = ""
                if self.bundled.knows_executable(exe.path) is False:
                    note = " [dim red](not detectable)[/dim red]"
                default = " [green](default)[/green]" if exe == chosen_exe else ""
                ui.console.print(f"  [{e_idx}] {exe}{note}{default}")
            e_choice = ui.prompt("Select binary index (Enter for default):")
            if e_choice.isdigit() and 1 <= int(e_choice) <= len(exes):
                chosen_exe = exes[int(e_choice) - 1]
                alternatives = []  # respect an explicit choice
        return chosen_exe, alternatives

    def read_pasted(self) -> Optional[tuple]:
        """Read (game name, quest minutes) from the clipboard."""
        try:
            text = read_clipboard()
        except ClipboardError as err:
            ui.console.print(f"[red]{err}[/red]")
            return None
        query, minutes = parse_quest_text(text)
        if not query:
            ui.console.print("[red]The clipboard doesn't contain a game name.[/red]")
            return None
        found = f" for {minutes} min" if minutes else ""
        ui.console.print(f"[cyan]From clipboard: '{query}'{found}[/cyan]")
        return query, minutes

    # --- launching and queueing -----------------------------------------

    def _start_hook(
        self, target: Target, exe: GameExecutable, minutes: int
    ) -> Optional[ActiveProcess]:
        try:
            return self.spoofer.start_game(
                game_name=target.name,
                exe_name=exe.path,
                duration_seconds=minutes * 60,
                arguments=exe.arguments,
            )
        except (OSError, ValueError) as err:
            ui.console.print(f"[red]Could not start hook:[/red] {err}")
            return None

    def confirm_detection(self, active: ActiveProcess) -> Optional[bool]:
        """Wait for arRPC to pick up a hook and report the outcome."""
        self.refresh_clients()
        if self.monitor.method is None:
            ui.console.print(f"[dim]{DETECTION_HINT}[/dim]")
            if self.client and self.client.spec.key == "vesktop":
                ui.console.print(
                    "[dim]To confirm detection, let veskquest start Vesktop "
                    "(menu option 7).[/dim]"
                )
            return None
        with ui.console.status("[cyan]Waiting for arRPC to detect it..."):
            detected = self.monitor.wait_for(active)
        if detected:
            ui.console.print(
                f"[bold green]✓ arRPC detected '{active.name}'; "
                "it should show as playing.[/bold green]"
            )
        elif detected is False:
            ui.console.print(f"[yellow]✗ arRPC hasn't detected '{active.executable}'.[/yellow]")
        return detected

    def _find_running(self, target: Target) -> Optional[ActiveProcess]:
        """A running hook for the same game or executable, if there is one."""
        self.spoofer.discover()
        self.spoofer.prune_finished()
        exes = [target.exe] + target.alternatives
        paths = {self.spoofer.normalize_executable(exe.path) for exe in exes}
        for record in self.spoofer.active_processes.values():
            if record.executable in paths or record.name.lower() == target.name.lower():
                return record
        return None

    def _ok_to_run_alongside(self, target: Target, stream: bool) -> bool:
        """Warn when another game is running, and offer to queue this one.

        Discord seems to count quest progress for only one game at a time.

        Returns:
            bool: True to start the game now; False if it was queued or cancelled.
        """
        self.spoofer.prune_finished()
        names = sorted({r.name for r in self.spoofer.active_processes.values()})
        if not names:
            return True
        ui.console.print(
            f"[yellow]! Already running: {', '.join(names)}. Discord seems to count quest "
            "progress for only one game at a time, so running both may earn nothing.[/yellow]"
        )
        if not self.interactive:
            ui.console.print("[dim]Tip: use --queue to run games one after another.[/dim]")
            return True
        if stream:
            # The queue can't open stream windows.
            return Confirm.ask("[bold cyan]Start it anyway?[/bold cyan]", default=False)
        choice = Prompt.ask(
            f"[bold cyan]q = queue '{target.name}' to start when the current game ends, "
            "b = run both now, c = cancel[/bold cyan]",
            choices=["q", "b", "c"],
            default="q",
        )
        if choice == "q":
            self.enqueue(target)
        return choice == "b"

    def launch(
        self, target: Target, stream: bool = False, confirm: bool = True
    ) -> Optional[ActiveProcess]:
        """Start a hook, confirm detection, and remember it in the history.

        If detection can be checked and fails, the game's other executables
        are tried in turn.
        """
        running = self._find_running(target)
        if running:
            left = ui.format_remaining(running.remaining_seconds)
            question = (
                f"[bold cyan]'{running.name}' is already running ({left} left). "
                "Restart it with a fresh timer?[/bold cyan]"
            )
            if not self.interactive or not Confirm.ask(question, default=False):
                ui.console.print(
                    f"[cyan]Kept the running hook for '{running.name}' ({left} left).[/cyan]"
                )
                return running
            self.spoofer.stop_game(running.executable)
        if not self._ok_to_run_alongside(target, stream):
            return None

        minutes = self.resolve_minutes(target)
        active: Optional[ActiveProcess] = None
        used_exe = target.exe
        for attempt, exe in enumerate([target.exe] + target.alternatives):
            used_exe = exe
            if attempt:
                ui.console.print(f"[cyan]Trying the next executable: {exe}[/cyan]")
            active = self._start_hook(target, exe, minutes)
            if active is None:
                return None
            ui.console.print(
                f"[bold green]✓ Launched hook '{active.executable}' "
                f"(PID {active.pid}) for '{active.name}', {minutes} min.[/bold green]"
            )
            if self.bundled.knows_executable(active.executable) is False:
                ui.console.print(f"[yellow]! {UNKNOWN_GAME_WARNING}[/yellow]")
            if not confirm or self.confirm_detection(active) is not False:
                break
            if attempt < len(target.alternatives):
                self.spoofer.stop_game(active.executable)
        assert active is not None

        remembered = target.minutes or self.cli_minutes
        self.history.record(target.name, active.executable, used_exe.arguments, remembered)
        if stream:
            self._report_stream_window(
                stream_window.open_window(target.name, active.pid, int(active.ends_at)),
                target.name,
            )
        return active

    @staticmethod
    def _report_stream_window(result: stream_window.WindowResult, title: str) -> None:
        """Tell the user where the stream window went and how to share it."""
        if not result.opened:
            ui.console.print(f"[yellow]! {result.problem}[/yellow]")
            return
        steps = (
            "Join a voice channel, start a screen share and pick the window "
            f"titled '{title}'. It closes by itself when the timer ends."
        )
        if result.toggle_command:
            ui.console.print(f"[cyan]Opened a hidden window for streaming. {steps}[/cyan]")
            ui.console.print(f"[dim]To look at it: {result.toggle_command}[/dim]")
        else:
            ui.console.print(f"[cyan]Opened a small window for streaming. {steps}[/cyan]")

    def enqueue(self, target: Target) -> None:
        """Add a game to the background queue."""
        minutes = self.resolve_minutes(target)
        path = self.spoofer.normalize_executable(target.exe.path)
        self.history.record(
            target.name, path, target.exe.arguments, target.minutes or self.cli_minutes
        )
        self.spoofer.discover()
        self.spoofer.prune_finished()
        # Games started outside the queue; the runner waits for these first.
        outside = sorted({r.name for r in self.spoofer.active_processes.values()})
        started = self.queue.add(QueueItem(target.name, path, target.exe.arguments, minutes))
        if started and outside:
            ui.console.print(
                f"[bold green]✓ Queued '{target.name}' ({minutes} min); it starts when "
                f"{', '.join(outside)} finishes.[/bold green]"
            )
        elif started:
            ui.console.print(
                f"[bold green]✓ Queue started with '{target.name}' ({minutes} min).[/bold green]"
            )
        else:
            waiting = len(self.queue.state().items)
            ui.console.print(
                f"[bold green]✓ Queued '{target.name}' ({minutes} min); "
                f"{waiting} game(s) waiting.[/bold green]"
            )
        if self.bundled.knows_executable(path) is False:
            ui.console.print(f"[yellow]! {UNKNOWN_GAME_WARNING}[/yellow]")

    def dispatch(self, target: Target, queue: bool) -> None:
        """Queue the target or launch it right away."""
        if queue:
            self.enqueue(target)
        else:
            self.launch(target)

    def stop_everything(self) -> None:
        """Stop the queue runner and every hook."""
        self.queue.stop_runner()
        self.spoofer.stop_all()

    # --- menu handlers ---------------------------------------------------

    def handle_search(self, queue: bool = False) -> None:
        """Search for a game and launch (or queue) it."""
        query = ui.prompt("Search game name (e.g. Warframe, Genshin, Marathon):")
        if not query:
            return
        target = self.pick_game(query)
        if target:
            self.dispatch(target, queue)

    def handle_paste(self, queue: bool = False) -> None:
        """Launch (or queue) the game whose name or quest text is copied."""
        pasted = self.read_pasted()
        if not pasted:
            return
        target = self.pick_game(pasted[0], minutes=pasted[1], auto=True)
        if target:
            self.dispatch(target, queue)

    def handle_stream(self) -> None:
        """Start a game plus a window to screen-share, for stream quests."""
        query = ui.prompt("Game name for the stream quest (Enter = use clipboard):")
        minutes: Optional[int] = None
        if not query:
            pasted = self.read_pasted()
            if not pasted:
                return
            query, minutes = pasted
        target = self.pick_game(query, minutes=minutes, auto=True)
        if target:
            self.launch(target, stream=True)

    def handle_recent(self) -> None:
        """Relaunch, queue, favorite or re-time a recent game."""
        entries = self.history.entries()
        ui.display_history(entries, self.settings.duration_minutes)
        if not entries:
            return

        choice = ui.prompt(
            "Number to launch, q<n> to queue, f<n> to (un)favorite, d<n> to set minutes "
            "(Enter to go back):"
        ).lower()
        action = choice[0] if choice[:1] in {"q", "f", "d"} else ""
        number = choice[len(action):].strip()
        if not number.isdigit() or not 1 <= int(number) <= len(entries):
            if choice:
                ui.console.print("[red]Invalid selection.[/red]")
            return

        entry = entries[int(number) - 1]
        target = Target(entry.name, GameExecutable(entry.path, entry.arguments))
        if action == "f":
            state = "added to" if self.history.toggle_favorite(entry) else "removed from"
            ui.console.print(f"[green]{entry.name} {state} favorites.[/green]")
        elif action == "d":
            answer = ui.prompt(f"Minutes for {entry.name}'s quest:")
            if answer.isdigit() and int(answer) > 0:
                self.history.set_duration(entry, int(answer))
                ui.console.print(f"[green]{entry.name} will run for {answer} min.[/green]")
            else:
                ui.console.print("[red]Enter a whole number of minutes above 0.[/red]")
        elif action == "q":
            self.enqueue(target)
        else:
            self.launch(target)

    def handle_manual(self) -> None:
        """Handle manual direct executable spoofing."""
        exe_name = ui.prompt("Enter exact executable name (e.g. Game.exe):")
        if not exe_name:
            return
        self.launch(Target(exe_name, GameExecutable(exe_name)))

    def handle_now_playing(self) -> None:
        """Show what's playing and what's queued; stop, add or clear games."""
        self.spoofer.discover()
        self.spoofer.prune_finished()
        self.refresh_clients()
        playing = list(self.spoofer.active_processes.values())
        ui.display_now_playing(playing, self.queue.state(), self.monitor.is_detected)

        choice = ui.prompt(
            "s = stop the current game, a = queue by search, p = queue from clipboard, "
            "c = clear waiting games, x = stop everything (Enter to go back):"
        ).lower()
        if choice == "s":
            self._stop_current(playing)
        elif choice == "a":
            self.handle_search(queue=True)
        elif choice == "p":
            self.handle_paste(queue=True)
        elif choice == "c":
            ui.console.print(f"[green]Removed {self.queue.clear()} waiting game(s).[/green]")
        elif choice == "x":
            self.stop_everything()
            ui.console.print("[green]Stopped the queue and every game.[/green]")

    def _stop_current(self, playing: List[ActiveProcess]) -> None:
        """Stop the playing game (asking which, if several are running)."""
        if not playing:
            ui.console.print("[yellow]Nothing is playing.[/yellow]")
            return
        target = playing[0].executable
        if len(playing) > 1:
            target = ui.prompt("Several games are running. Executable to stop:")
            if not target:
                return
        if self.spoofer.stop_game(target):
            ui.console.print(f"[green]Stopped {target}.[/green]")
            if self.queue.state().items:
                ui.console.print("[dim]The queue will start its next game shortly.[/dim]")
        else:
            ui.console.print(f"[red]{target} isn't running.[/red]")

    def handle_clients(self, offer_launch: bool = True) -> None:
        """Show client status; offer to start it, or restart it for detection checks."""
        self.refresh_clients()
        ui.display_client_status(self.statuses, self.client, self.monitor.method)
        status = self.client
        if not offer_launch or status is None or not status.install:
            return
        name = status.spec.name
        if not status.running:
            if not Confirm.ask(f"[bold cyan]Launch {name} now?[/bold cyan]", default=True):
                return
            clients.launch(status)
        elif self.monitor.method is None and status.install == "native":
            ui.console.print(
                f"[dim]veskquest can confirm detection if it starts {name} itself "
                "(it reads arRPC's log).[/dim]"
            )
            if not Confirm.ask(
                f"[bold cyan]Restart {name} through veskquest now?[/bold cyan]", default=False
            ):
                return
            with ui.console.status(f"[cyan]Closing {name}..."):
                if not clients.restart(status):
                    ui.console.print(f"[red]{name} didn't close; try quitting it yourself.[/red]")
                    return
        else:
            return
        with ui.console.status(f"[cyan]Waiting for {name} to start..."):
            clients.wait_for_start(status.spec)
            time.sleep(2)  # give arRPC a moment to come up
        self.refresh_clients()
        ui.display_client_status(self.statuses, self.client, self.monitor.method)

    def handle_duration(self) -> None:
        """Change (and remember) the default duration for new hooks."""
        current = self.settings.duration_minutes
        answer = ui.prompt(f"Default minutes per hook (most quests need 15; now {current}):")
        if not answer:
            return
        if not answer.isdigit() or int(answer) <= 0:
            ui.console.print("[red]Enter a whole number of minutes above 0.[/red]")
            return
        self.settings.set_duration(int(answer))
        self.cli_minutes = None
        ui.console.print(
            f"[green]New hooks will run for {answer} min, except games with their "
            "own remembered time.[/green]"
        )

    def handle_exit(self) -> None:
        """Offer to keep this session's hooks running after exiting."""
        self.spoofer.prune_finished()
        owned = [rec for rec in self.spoofer.active_processes.values() if rec.owned]
        if owned and Confirm.ask(
            f"[bold cyan]Keep {len(owned)} hook(s) running in the background?[/bold cyan]",
            default=False,
        ):
            ui.console.print(
                "[cyan]Hooks keep running until their timers end. "
                "Use 'veskquest --list' or '--stop' to manage them.[/cyan]"
            )
            self.spoofer.active_processes.clear()
            return
        self.spoofer.stop_owned()
        if self.queue.state().runner_pid:
            ui.console.print("[cyan]The quest queue keeps running in the background.[/cyan]")
        ui.console.print("[cyan]Exiting. Cleaned up hooks.[/cyan]")

    def run(self, offer_launch: bool = True) -> None:
        """Primary application event loop."""
        self.interactive = True
        ui.print_banner()
        self.handle_clients(offer_launch=offer_launch)
        found = self.spoofer.discover()
        if found:
            ui.console.print(f"[cyan]{len(found)} background hook(s) still running.[/cyan]")
        while True:
            for finished in self.spoofer.prune_finished():
                ui.console.print(f"[dim]Hook '{finished.executable}' finished its timer.[/dim]")
            self.spoofer.discover()
            queue_state = self.queue.state()
            ui.print_menu(
                running=len(self.spoofer.active_processes),
                queued=len(queue_state.items),
                duration_minutes=self.cli_minutes or self.settings.duration_minutes,
            )
            handlers = {
                "1": self.handle_search,
                "2": self.handle_paste,
                "3": self.handle_recent,
                "4": self.handle_manual,
                "5": self.handle_now_playing,
                "6": self.handle_duration,
                "7": self.handle_clients,
                "s": self.handle_stream,
            }
            choice = Prompt.ask(
                "[bold cyan]Action[/bold cyan]",
                choices=list(handlers) + ["0"],
                default="1",
            ).lower()
            if choice == "0":
                self.handle_exit()
                return
            handlers[choice]()

    def run_headless(
        self,
        targets: List[Target],
        background: bool = False,
        queue: bool = False,
        stream: bool = False,
    ) -> int:
        """Launch or queue the given targets without the menu.

        In the foreground this waits until every hook finishes; in the
        background (or when queueing) it returns right after.

        Returns:
            int: Process exit code.
        """
        if self.client is None:
            ui.console.print(
                "[yellow]! No supported Discord client (Vesktop, Equibop) found.[/yellow]"
            )
        else:
            for issue in self.client.problems():
                ui.console.print(f"[yellow]! {issue}[/yellow]")
        if not targets:
            return 1

        if queue:
            for target in targets:
                self.enqueue(target)
            ui.console.print(
                "[cyan]The queue runs in the background; you'll get a notification as each "
                "game finishes. See it with 'veskquest --list'.[/cyan]"
            )
            return 0

        for target in targets:
            self.launch(target, stream=stream)
        if not self.spoofer.active_processes:
            return 1

        if background:
            ui.console.print(
                "[cyan]Running in the background. You'll get a notification when time "
                "is up. Stop early with 'veskquest --stop'.[/cyan]"
            )
            self.spoofer.active_processes.clear()
            return 0

        ui.console.print("[cyan]Hooks running. Press Ctrl+C to stop.[/cyan]")
        while self.spoofer.active_processes:
            time.sleep(1)
            for finished in self.spoofer.prune_finished():
                ui.console.print(f"[green]Hook '{finished.executable}' finished its timer.[/green]")
        return 0

    def collect_targets(self, games: List[str], exes: List[str], paste: bool) -> List[Target]:
        """Resolve command line game names, executables and the clipboard."""
        targets: List[Target] = []
        queries = [(query, None) for query in games]
        if paste:
            pasted = self.read_pasted()
            if pasted:
                queries.append(pasted)
        for query, minutes in queries:
            results, used = self.find_games(query)
            if not results:
                continue
            if used != query:
                names = ", ".join(str(app.get("name")) for app in results[:5])
                ui.console.print(f"[yellow]Skipped '{query}'. Did you mean: {names}?[/yellow]")
                continue
            target = self.target_from_app(results[0], minutes)
            if target is None:
                self._report_unspoofable(results[0])
                continue
            if not self.is_exact_match(results[0], query):
                ui.console.print(f"[cyan]Best match for '{query}': {target.name}[/cyan]")
            targets.append(target)
        targets += [Target(exe, GameExecutable(exe)) for exe in exes]
        return targets


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        prog="veskquest",
        description="Make Vesktop detect a game as running, for Discord Quests.",
    )
    parser.add_argument(
        "-g", "--game", action="append", default=[], metavar="NAME",
        help="search Discord's database and spoof the best match (repeatable)",
    )
    parser.add_argument(
        "-e", "--exe", action="append", default=[], metavar="EXE",
        help="spoof an exact executable name, e.g. 'game.exe' (repeatable)",
    )
    parser.add_argument(
        "-p", "--paste", action="store_true",
        help="use the game name or quest text ('Play X for 15 minutes') on the clipboard",
    )
    parser.add_argument(
        "-d", "--duration", type=int, metavar="MINUTES",
        help="minutes each hook runs (default: remembered per game, else your saved default)",
    )
    parser.add_argument(
        "-b", "--background", action="store_true",
        help="start the hooks and return to the shell",
    )
    parser.add_argument(
        "-s", "--stream", action="store_true",
        help="also open a window titled after the game, to screen-share for stream quests",
    )
    parser.add_argument(
        "-q", "--queue", action="store_true",
        help="add the games to the background queue (run one after another)",
    )
    parser.add_argument("--list", action="store_true", help="show running hooks and the queue")
    parser.add_argument("--stop", action="store_true", help="stop the queue and every hook")
    parser.add_argument(
        "--check", action="store_true",
        help="only report whether a Discord client is ready, then exit",
    )
    parser.add_argument(
        "--no-launch", action="store_true",
        help="never offer to start or restart the Discord client",
    )
    parser.add_argument(
        "--no-notify", action="store_true",
        help="don't send a desktop notification when a timer ends",
    )
    parser.add_argument(RUNNER_FLAG, action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    if args.duration is not None and args.duration <= 0:
        parser.error("--duration must be a positive number of minutes")
    has_targets = args.game or args.exe or args.paste
    if (args.background or args.queue) and not has_targets:
        parser.error("--background and --queue need --game, --exe or --paste")
    if args.background and args.queue:
        parser.error("--queue already runs in the background; use one or the other")
    if args.stream and args.queue:
        parser.error("--stream can't be combined with --queue")
    return args


def main(argv: Optional[List[str]] = None) -> None:
    """Program execution wrapper."""
    args = parse_args(argv)

    if args.run_queue:
        spoofer = ProcessSpoofer()
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        QuestQueue().run(spoofer)
        return

    if args.check:
        statuses = clients.get_statuses()
        best = clients.primary(statuses)
        method = clients.DetectionMonitor(statuses).method
        ui.display_client_status(statuses, best, method)
        sys.exit(0 if best and best.ready else 1)

    app = VeskquestApp(duration_minutes=args.duration, notify=not args.no_notify)

    if args.list:
        app.spoofer.discover()
        ui.display_now_playing(
            list(app.spoofer.active_processes.values()), app.queue.state(), app.monitor.is_detected
        )
        sys.exit(0)
    if args.stop:
        app.spoofer.discover()
        count = len(app.spoofer.active_processes)
        app.stop_everything()
        ui.console.print(f"[green]Stopped the queue and {count} hook(s).[/green]")
        sys.exit(0)

    # Closing the terminal or `kill` should still clean up this session's hooks.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))
    try:
        if args.game or args.exe or args.paste:
            targets = app.collect_targets(args.game, args.exe, args.paste)
            sys.exit(app.run_headless(
                targets, background=args.background, queue=args.queue, stream=args.stream
            ))
        app.run(offer_launch=not args.no_launch)
    except (KeyboardInterrupt, EOFError):
        ui.console.print("\n[yellow]Interrupted. Cleaned up this session's hooks.[/yellow]")
        sys.exit(0)
    finally:
        app.spoofer.stop_owned()


if __name__ == "__main__":
    main()
