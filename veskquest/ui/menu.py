"""The interactive menu: one handler per entry, all real work done by services."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..app import Services
from ..domain.models import GameExecutable, Target
from ..infra import clients
from ..infra.hooks import Hook
from ..services.clipboard_input import Pasted, read_pasted
from . import console as ui

App = Dict[str, Any]
MAX_LISTED = 10


class Menu:
    """Interactive controller over the services."""

    def __init__(self, services: Services) -> None:
        self.s = services
        self.report = services.reporter

    # --- picking games -------------------------------------------------------

    def read_pasted(self) -> Optional[Pasted]:
        """(game name, quest minutes) from the clipboard, or None."""
        return read_pasted(self.report)

    def pick_game(
        self, query: str, minutes: Optional[int] = None, from_clipboard: bool = False
    ) -> Optional[Target]:
        """Search and let the user choose; clipboard text with an exact match starts right away."""
        finder = self.s.finder
        outcome = finder.find(query)
        if not outcome.results:
            return None
        if from_clipboard:
            target, confident = finder.auto_target(outcome, minutes, from_clipboard=True)
            if confident:
                if target:
                    self.report.success(f"Matched '{target.name}'.")
                return target
        app = self._choose_from_list(outcome.results)
        if app is None:
            return None
        exes = finder.ranked_executables(app)
        if not exes:
            finder.report_unspoofable(app)
            return None
        chosen, alternatives = self._choose_executable(exes)
        return Target(str(app.get("name")), chosen, minutes, alternatives)

    def _choose_from_list(self, results: List[App]) -> Optional[App]:
        """Show up to ten matches and return the one picked."""
        shown = results[:MAX_LISTED]
        plural = "match" if len(results) == 1 else "matches"
        ui.console.print(f"\n[green]Found {len(results)} {plural}:[/green]")
        for idx, app in enumerate(shown, start=1):
            exes = self.s.finder.ranked_executables(app)
            parts: List[ui.Part] = [f"[{idx}] ", (str(app.get("name")), "bold")]
            if not exes:
                parts.append((" (no PC executable, can't be spoofed)", "dim red"))
            else:
                # The executable tells apart entries with the same name.
                parts.append((f" {exes[0].path}", "dim"))
                if self.s.finder.can_detect(app) is False:
                    parts.append((f" ({self.s.clients.name} can't detect this one)", "dim red"))
            ui.console.print(ui.line(*parts))
        answer = ui.ask("Select game number (or press Enter to cancel):")
        if not answer.isdigit():
            return None
        if not 1 <= int(answer) <= len(shown):
            self.report.error("Invalid selection.")
            return None
        return shown[int(answer) - 1]

    def _choose_executable(self, ranked: List[GameExecutable]) -> Tuple[GameExecutable, List[GameExecutable]]:
        """Let the user pick an executable; the default keeps the others as fallbacks."""
        if len(ranked) == 1:
            return ranked[0], []
        ui.console.print("[cyan]Multiple executables available:[/cyan]")
        for idx, exe in enumerate(ranked, start=1):
            note = " (not detectable)" if self.s.finder.can_detect_exe(exe) is False else ""
            default = " (default)" if idx == 1 else ""
            ui.console.print(ui.line(f"  [{idx}] {exe}", (note, "dim red"), (default, "green")))
        answer = ui.ask("Select binary index (Enter for default):")
        if answer.isdigit() and 1 <= int(answer) <= len(ranked):
            return ranked[int(answer) - 1], []  # respect an explicit choice
        return ranked[0], ranked[1:]

    def _dispatch(self, target: Optional[Target], queue: bool) -> None:
        if target is None:
            return
        if queue:
            self.s.launcher.enqueue(target)
        else:
            self.s.launcher.launch(target)

    # --- menu handlers -----------------------------------------------------------

    def handle_search(self, queue: bool = False) -> None:
        """Search for a game and launch (or queue) it."""
        query = ui.ask("Search game name (e.g. Warframe, Genshin, Marathon):")
        if query:
            self._dispatch(self.pick_game(query), queue)

    def handle_paste(self, queue: bool = False) -> None:
        """Launch (or queue) the game whose name or quest text is copied."""
        pasted = self.read_pasted()
        if pasted:
            self._dispatch(self.pick_game(pasted[0], pasted[1], from_clipboard=True), queue)

    def handle_stream(self) -> None:
        """Start a game plus a window to screen-share, for stream quests."""
        query = ui.ask("Game name for the stream quest (Enter = use clipboard):")
        minutes: Optional[int] = None
        from_clipboard = not query
        if from_clipboard:
            pasted = self.read_pasted()
            if not pasted:
                return
            query, minutes = pasted
        target = self.pick_game(query, minutes, from_clipboard=from_clipboard)
        if target:
            self.s.launcher.launch(target, stream=True)

    def handle_recent(self) -> None:
        """Relaunch, queue, favorite or re-time a recent game."""
        entries = self.s.history.entries()
        ui.display_history(entries, self.s.settings.duration_minutes)
        if not entries:
            return
        choice = ui.ask(
            "Number to launch, q<n> to queue, f<n> to (un)favorite, d<n> to set minutes (Enter to go back):"
        ).lower()
        action = choice[0] if choice[:1] in {"q", "f", "d"} else ""
        number = choice[len(action) :].strip()
        if not number.isdigit() or not 1 <= int(number) <= len(entries):
            if choice:
                self.report.error("Invalid selection.")
            return

        entry = entries[int(number) - 1]
        if action == "f":
            state = "added to" if self.s.history.toggle_favorite(entry) else "removed from"
            self.report.success(f"{entry.name} {state} favorites.")
        elif action == "d":
            answer = ui.ask(f"Minutes for {entry.name}'s quest:")
            if answer.isdigit() and int(answer) > 0:
                self.s.history.set_duration(entry, int(answer))
                self.report.success(f"{entry.name} will run for {answer} min.")
            else:
                self.report.error("Enter a whole number of minutes above 0.")
        else:
            self._dispatch(Target(entry.name, GameExecutable(entry.path, entry.arguments)), action == "q")

    def handle_manual(self) -> None:
        """Spoof an executable name typed by hand."""
        exe_name = ui.ask("Enter exact executable name (e.g. Game.exe):")
        if exe_name:
            self.s.launcher.launch(Target(exe_name, GameExecutable(exe_name)))

    def handle_now_playing(self) -> None:
        """Show what's playing and queued; stop, add or clear games."""
        self.s.launcher.refresh_running()
        self.s.clients.refresh()
        playing = list(self.s.hooks.active.values())
        state = self.s.queue.state()
        ui.display_now_playing(
            playing, state, self.s.clients.monitor.is_detected, self.s.queue.last_log_lines(3)
        )

        choice = ui.ask(
            "s = stop the current game, a = queue by search, p = queue from clipboard, "
            "c = clear waiting games, x = stop everything (Enter to go back):"
        ).lower()
        actions: Dict[str, Callable[[], None]] = {
            "s": lambda: self._stop_current(playing),
            "a": lambda: self.handle_search(queue=True),
            "p": lambda: self.handle_paste(queue=True),
            "c": lambda: self.report.success(f"Removed {self.s.queue.clear()} waiting game(s)."),
            "x": self._stop_everything,
        }
        if choice in actions:
            actions[choice]()

    def _stop_everything(self) -> None:
        self.s.launcher.stop_everything()
        self.report.success("Stopped the queue and every game.")

    def _stop_current(self, playing: List[Hook]) -> None:
        """Stop the playing game (asking which, if several are running)."""
        if not playing:
            self.report.warn("Nothing is playing.")
            return
        exe = playing[0].executable
        if len(playing) > 1:
            for idx, hook in enumerate(playing, start=1):
                ui.console.print(ui.line(f"  [{idx}] {hook.name} ", (hook.executable, "dim")))
            answer = ui.ask("Number (or executable) to stop:")
            if not answer:
                return
            exe = (
                playing[int(answer) - 1].executable
                if answer.isdigit() and 1 <= int(answer) <= len(playing)
                else answer
            )
        if self.s.hooks.stop(exe):
            self.report.success(f"Stopped {exe}.")
            if self.s.queue.state().items:
                self.report.hint("The queue will start its next game shortly.")
        else:
            self.report.error(f"{exe} isn't running.")

    def handle_clients(self, offer_launch: bool = True) -> None:
        """Show client status; offer to start it, or restart it for detection checks."""
        ctx = self.s.clients
        ctx.refresh()
        ui.display_client_status(ctx.statuses, ctx.client, ctx.monitor.method, ctx.uses_native_detector)
        status = ctx.client
        if not offer_launch or status is None or not status.install:
            return
        name = status.spec.name
        if not status.running:
            if not ui.confirm(f"Launch {name} now?", default=True):
                return
            if not clients.launch(status, self.s.paths):
                self.report.error(f"Couldn't start {name}.")
                return
        elif ctx.monitor.method is None and status.install == "native" and not ctx.uses_native_detector:
            self.report.hint(
                f"veskquest can confirm detection if it starts {name} itself (it reads arRPC's log)."
            )
            if not ui.confirm(f"Restart {name} through veskquest now?"):
                return
            with self.report.busy(f"Closing {name}..."):
                if not clients.restart(status, self.s.paths):
                    self.report.error(f"{name} didn't close; try quitting it yourself.")
                    return
        else:
            return
        with self.report.busy(f"Waiting for {name} to start..."):
            clients.wait_for_start(status.spec)
            time.sleep(2)  # give arRPC a moment to come up
        ctx.refresh()
        ui.display_client_status(ctx.statuses, ctx.client, ctx.monitor.method, ctx.uses_native_detector)

    def handle_duration(self) -> None:
        """Change (and remember) the default duration for new hooks."""
        current = self.s.settings.duration_minutes
        answer = ui.ask(f"Default minutes per hook (most quests need 15; now {current}):")
        if not answer:
            return
        if not answer.isdigit() or int(answer) <= 0:
            self.report.error("Enter a whole number of minutes above 0.")
            return
        self.s.settings.set_duration(int(answer))
        self.s.launcher.cli_minutes = None
        self.report.success(
            f"New hooks will run for {answer} min, except games with their own remembered time."
        )

    def handle_exit(self) -> None:
        """Offer to keep this session's hooks running after exiting."""
        self.s.hooks.prune_finished()
        owned = [hook for hook in self.s.hooks.active.values() if hook.owned]
        if owned and ui.confirm(f"Keep {len(owned)} hook(s) running in the background?"):
            self.s.hooks.release_owned()
            self.report.info(
                "Hooks keep running until their timers end. "
                "Use 'veskquest --list' or '--stop' to manage them."
            )
            return
        self.s.hooks.stop_owned()
        if self.s.queue.state().runner_pid:
            self.report.info("The quest queue keeps running in the background.")
        self.report.info("Exiting. Cleaned up hooks.")

    # --- loop -------------------------------------------------------------------

    def run(self, offer_launch: bool = True) -> None:
        """Main loop."""
        ui.print_banner()
        self.handle_clients(offer_launch=offer_launch)
        found = self.s.hooks.discover()
        if found:
            self.report.info(f"{len(found)} background hook(s) still running.")
        handlers: Dict[str, Callable[[], None]] = {
            "1": self.handle_search,
            "2": self.handle_paste,
            "3": self.handle_recent,
            "4": self.handle_manual,
            "5": self.handle_now_playing,
            "6": self.handle_duration,
            "7": self.handle_clients,
            "s": self.handle_stream,
        }
        while True:
            for finished in self.s.hooks.prune_finished():
                self.report.hint(f"Hook '{finished.executable}' finished its timer.")
            self.s.hooks.discover()
            ui.print_menu(
                running=len(self.s.hooks.active),
                queued=len(self.s.queue.state().items),
                duration_minutes=self.s.launcher.cli_minutes or self.s.settings.duration_minutes,
            )
            choice = ui.choose("Action", list(handlers) + ["0"], default="1")
            if choice == "0":
                self.handle_exit()
                return
            handlers[choice]()
