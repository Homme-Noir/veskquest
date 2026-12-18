"""The interactive menu: screens come from ``screens``, real work from the services.

Flow: Home → Start a quest → (search / clipboard / recent / .exe) → confirm
card → start (then Watch progress) or queue. Queue, Settings and Help hang
off Home. Every screen redraws in place; messages from the last step are
shown again on the next screen so nothing scrolls away unread.
"""

from __future__ import annotations

import dataclasses
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from rich.console import Group
from rich.live import Live

from ..app import Services
from ..domain.executables import sanitize_executable_path
from ..domain.models import GameExecutable, HistoryEntry, Target
from ..infra import clients
from ..infra.hooks import Hook
from ..services.clipboard_input import read_pasted
from . import console as ui
from . import screens

App = Dict[str, Any]
MAX_LISTED = 9
MAX_RECENT = 5
BACK = ("b", "back")


def looks_like_exe(text: str) -> bool:
    """Whether typed text is an executable name rather than a game to search for."""
    lowered = text.lower()
    return lowered.endswith(".exe") or "/" in text or "\\" in text


class Menu:
    """Interactive controller over the services."""

    def __init__(self, services: Services) -> None:
        self.s = services
        self.report = services.reporter

    # --- helpers ----------------------------------------------------------------

    def _notices(self) -> List[screens.Notice]:
        take: Optional[Callable[[], List[screens.Notice]]] = getattr(self.report, "take_notices", None)
        return take() if take else []

    def _show(self, renderable: Any) -> None:
        """Draw a screen with the last step's messages under it."""
        ui.show(renderable)
        shown = screens.notices(self._notices())
        if shown is not None:
            ui.console.print(shown)
            ui.console.print()

    def _playing(self) -> List[Hook]:
        self.s.launcher.refresh_running()
        return list(self.s.hooks.active.values())

    def _pick(self, prompt: str, valid: Sequence[str], default: str = "") -> str:
        """Ask until the answer is one of ``valid`` (Enter gives ``default``)."""
        while True:
            answer = ui.ask(prompt).lower()
            if not answer and default:
                return default
            if answer in valid:
                return answer
            keys = ", ".join(k for k in valid if k)
            ui.console.print(ui.plain(f"Type one of: {keys}", screens.WARN))

    def _target_for_exe(self, text: str, minutes: Optional[int] = None) -> Optional[Target]:
        try:
            path = sanitize_executable_path(text)
        except ValueError as err:
            self.report.error(str(err))
            return None
        return Target(path.rsplit("/", 1)[-1], GameExecutable(path), minutes)

    # --- home -------------------------------------------------------------------

    def home(self) -> str:
        """Draw Home and return the chosen key."""
        for finished in self.s.hooks.prune_finished():
            self.report.success(f"{finished.name} finished.")
        ctx = self.s.clients
        ctx.refresh()
        hooks = self._playing()
        state = self.s.queue.state()
        ui.show(screens.home(ctx.client, ctx.unsupported_running, hooks, state, self._notices()))
        valid = ["1", "2", "3", "4", "?", "q"]
        if ctx.client is not None and ctx.client.install and not ctx.client.running:
            valid.append("d")
        return self._pick("Choose:", valid, default="1")

    # --- start a quest ----------------------------------------------------------

    def start_quest(self, queue: bool = False) -> None:
        """One entry point for every way of naming a game."""
        recent = self.s.history.entries()[:MAX_RECENT]
        self._show(screens.start_prompt(recent))
        answer = ui.ask("Game, recent number, or Enter for copied text (b = back):")
        if answer.lower() in BACK:
            return
        target = self._target_from_answer(answer, recent)
        if target is not None:
            self.confirm_and_go(target, queue)

    def _target_from_answer(self, answer: str, recent: Sequence[HistoryEntry]) -> Optional[Target]:
        if not answer:
            pasted = read_pasted(self.report)
            if pasted is None:
                return None
            return self.pick_game(pasted[0], pasted[1], from_clipboard=True)
        if answer.isdigit() and 1 <= int(answer) <= len(recent):
            entry = recent[int(answer) - 1]
            return Target(entry.name, GameExecutable(entry.path, entry.arguments))
        if looks_like_exe(answer):
            return self._target_for_exe(answer)
        return self.pick_game(answer)

    def pick_game(
        self, query: str, minutes: Optional[int] = None, from_clipboard: bool = False
    ) -> Optional[Target]:
        """Search until a game is picked or the user backs out.

        Copied quest text with an unambiguous match skips the list.
        """
        finder = self.s.finder
        while True:
            ui.show(Group(screens.header("Start a quest"), ""))
            outcome = finder.find(query)
            if outcome.results and from_clipboard:
                target, confident = finder.auto_target(outcome, minutes, from_clipboard=True)
                if confident:
                    if target:
                        self.report.success(f"Matched '{target.name}'.")
                    return target
            from_clipboard = False
            shown = outcome.results[:MAX_LISTED]
            if shown:
                rows = [
                    (str(app.get("name")), next(iter(finder.ranked_executables(app)), None)) for app in shown
                ]
                ui.console.print(screens.search_results(outcome.used_query, rows, len(outcome.results)))
                answer = ui.ask("Number to pick, or a new search (Enter = back):")
            else:
                answer = ui.ask("Try another name, or an exact .exe (Enter = back):")
            if not answer or answer.lower() in BACK:
                return None
            if shown and answer.isdigit():
                chosen = self._choose_result(shown, int(answer), minutes)
                if chosen is not None:
                    return chosen
                continue
            if looks_like_exe(answer):
                return self._target_for_exe(answer, minutes)
            query = answer

    def _choose_result(self, shown: List[App], number: int, minutes: Optional[int]) -> Optional[Target]:
        if not 1 <= number <= len(shown):
            self.report.warn(f"Pick a number from 1 to {len(shown)}.")
            return None
        app = shown[number - 1]
        exes = self.s.finder.ranked_executables(app)
        if not exes:
            self.s.finder.report_unspoofable(app)
            return None
        return Target(str(app.get("name")), exes[0], minutes, exes[1:])

    def confirm_and_go(self, target: Target, queue: bool = False) -> None:
        """Show what will happen; start, queue, or adjust it first."""
        while True:
            playing = sorted({hook.name for hook in self._playing()})
            minutes = self.s.launcher.resolve_minutes(target)
            card = screens.confirm_card(
                target.name,
                exe=target.exe,
                minutes=minutes,
                relaxed=not self.s.launcher.exact,
                playing=playing,
                alternatives=len(target.alternatives),
                queue_first=queue,
            )
            self._show(Group(screens.header("Start a quest"), "", card))
            queue_first = queue or bool(playing)
            valid = ["s" if queue_first else "q", "w", "m", "b"] + (["e"] if target.alternatives else [])
            choice = self._pick("Choose:", valid, default="enter")
            if choice == "b":
                return
            if choice == "m":
                target = self._ask_minutes(target)
                continue
            if choice == "e":
                target = self._choose_exe(target)
                continue
            self._notices()  # what's next replaces the search chatter
            if choice == "q" or (choice == "enter" and queue_first):
                self.s.launcher.enqueue(target)
                return
            if self.s.launcher.launch(target, stream=choice == "w"):
                self.watch()
            return

    def _ask_minutes(self, target: Target) -> Target:
        answer = ui.ask(f"Minutes for {target.name} (most quests need 15):")
        if answer.isdigit() and int(answer) > 0:
            return dataclasses.replace(target, minutes=int(answer))
        if answer:
            self.report.warn("Enter a whole number of minutes above 0.")
        return target

    def _choose_exe(self, target: Target) -> Target:
        options = target.executables
        for idx, exe in enumerate(options, start=1):
            ui.console.print(
                ui.line(
                    (f"  {idx}  ", screens.KEY),
                    (exe.path, ""),
                    ("  (current)" if idx == 1 else "", screens.MUTED),
                )
            )
        answer = ui.ask("Which one? (Enter = keep current):")
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            chosen = options[int(answer) - 1]
            rest = [exe for exe in options if exe is not chosen]
            return dataclasses.replace(target, exe=chosen, alternatives=rest)
        return target

    # --- watch ------------------------------------------------------------------

    def watch(self) -> None:
        """Live progress until everything finishes or Ctrl+C."""
        seen: List[str] = []

        def frame() -> Any:
            hooks = self._playing()
            seen.extend(hook.name for hook in hooks if hook.name not in seen)
            return screens.watch(hooks, self.s.queue.state()), hooks

        view, hooks = frame()
        if ui.console.is_terminal:
            ui.console.clear()
        try:
            with Live(view, console=ui.console, refresh_per_second=2, transient=False) as live:
                while True:
                    time.sleep(1)
                    view, hooks = frame()
                    live.update(view)
                    state = self.s.queue.state()
                    if not hooks and (not state.items or not state.runner_pid):
                        break
        except KeyboardInterrupt:
            return
        if seen:
            self.report.success(
                f"{', '.join(seen)} finished. Claim the rewards in Discord: Discover → Quests."
            )

    # --- queue ------------------------------------------------------------------

    def queue_screen(self) -> None:
        """See and edit the queue."""
        actions: Dict[str, Callable[[], None]] = {
            "a": lambda: self.start_quest(queue=True),
            "c": lambda: self.report.success(f"Removed {self.s.queue.clear()} waiting game(s)."),
            "x": self._stop_everything,
            "r": self._resume_queue,
            "s": self._stop_current,
        }
        while True:
            state = self.s.queue.state()
            logs = self.s.queue.last_log_lines(3) if state.last_error else []
            self._show(screens.queue_screen(self._playing(), state, logs))
            answer = ui.ask("Choose (Enter = back):").lower()
            if answer in ("",) + BACK:
                return
            if answer.isdigit():
                self._remove_from_queue(int(answer))
            elif answer in actions:
                actions[answer]()
            else:
                self.report.warn("Type a game's number, or one of the letters shown.")

    def _remove_from_queue(self, number: int) -> None:
        removed = self.s.queue.remove(number - 1)
        if removed:
            self.report.success(f"Removed {removed.name} from the queue.")
        else:
            self.report.warn(f"There's no game {number} in the queue.")

    def _stop_current(self) -> None:
        """Stop the playing game (asking which, if several are running)."""
        playing = self._playing()
        if not playing:
            self.report.warn("Nothing is playing.")
            return
        hook = playing[0]
        if len(playing) > 1:
            for idx, each in enumerate(playing, start=1):
                ui.console.print(ui.line((f"  {idx}  ", screens.KEY), (each.name, "")))
            answer = ui.ask("Which one? (Enter = cancel):")
            if not (answer.isdigit() and 1 <= int(answer) <= len(playing)):
                return
            hook = playing[int(answer) - 1]
        if self.s.hooks.stop(hook.executable):
            self.report.success(f"Stopped {hook.name}.")
            if self.s.queue.state().items:
                self.report.hint("The queue starts its next game shortly.")
        else:
            self.report.warn(f"{hook.name} had already stopped.")

    def _stop_everything(self) -> None:
        if ui.confirm("Stop the queue and every game?", default=False):
            self.s.launcher.stop_everything()
            self.report.success("Stopped the queue and every game.")

    def _resume_queue(self) -> None:
        if self.s.queue.resume(self.s.launcher.notify):
            self.report.success("The queue is running again.")
        else:
            self.report.info("The queue is already running (or empty).")

    # --- settings, Discord, help -----------------------------------------------------

    def settings_screen(self) -> None:
        """Change the default minutes, extra time and breaks, or check Discord."""
        settings = self.s.settings
        while True:
            ctx = self.s.clients
            ctx.refresh()
            minutes = self.s.launcher.cli_minutes or settings.duration_minutes
            self._show(
                screens.settings_screen(
                    minutes, not self.s.launcher.exact, ctx.client, ctx.unsupported_running
                )
            )
            answer = ui.ask("Choose (Enter = back):").lower()
            if answer in ("",) + BACK:
                return
            if answer == "1":
                self._set_default_minutes()
            elif answer == "2":
                settings.set_relaxed(self.s.launcher.exact)
                self.s.launcher.exact = not settings.relaxed
                self.report.success("Extra time and breaks are " + ("on." if settings.relaxed else "off."))
            elif answer == "3":
                self.discord_screen()
            else:
                self.report.warn("Type 1, 2, 3 or b.")

    def _set_default_minutes(self) -> None:
        answer = ui.ask("Minutes per quest (most quests need 15):")
        if not answer:
            return
        if not answer.isdigit() or int(answer) <= 0:
            self.report.warn("Enter a whole number of minutes above 0.")
            return
        self.s.settings.set_duration(int(answer))
        self.s.launcher.cli_minutes = None
        self.report.success(f"New games run for {answer} min, except games with their own time.")

    def discord_screen(self) -> None:
        """Every Discord build found, with an offer to start the chosen one."""
        ctx = self.s.clients
        ctx.refresh()
        ui.show(Group(screens.header("Discord"), ""))
        ui.display_client_status(ctx.statuses, ctx.client, ctx.unsupported_running)
        ui.console.print()
        if ctx.client is not None and ctx.client.install and not ctx.client.running:
            self.start_discord(ask_first=True)
            return
        ui.ask("Enter to go back:")

    def start_discord(self, ask_first: bool = False) -> None:
        """Start the official Discord app and wait for it."""
        ctx = self.s.clients
        ctx.refresh()
        status = ctx.client
        if status is None or not status.install or status.running:
            return
        name = status.spec.name
        if ask_first and not ui.confirm(
            f"{name} isn't running, and quests only count while it's open. Start it now?", default=True
        ):
            return
        if not clients.launch(status):
            self.report.error(f"Couldn't start {name}.")
            return
        with self.report.busy(f"Starting {name}..."):
            clients.wait_for_start(status.spec)
        ctx.refresh()
        if ctx.client and ctx.client.running:
            self.report.success(
                f"{name} is running. Log in if it asks: quests only count while you're signed in."
            )
        else:
            self.report.warn(f"{name} didn't start yet. Give it a moment, or start it yourself.")

    def help_screen(self) -> None:
        """How veskquest works, briefly."""
        ui.show(screens.help_screen())
        ui.ask("Enter to go back:")

    def quit(self) -> None:
        """Leave, keeping games running unless the user says otherwise."""
        self.s.hooks.prune_finished()
        owned = [hook for hook in self.s.hooks.active.values() if hook.owned]
        if owned:
            names = ", ".join(hook.name for hook in owned)
            if ui.confirm(f"Keep {names} running after you close veskquest?", default=True):
                self.s.hooks.release_owned()
            else:
                self.s.hooks.stop_owned()
                self.report.info(f"Stopped {names}.")
        still = self.s.hooks.discover() or self.s.hooks.active
        if still or self.s.queue.state().runner_pid:
            self.report.info("Games keep running in the background. Open veskquest again to check on them.")

    # --- loop -------------------------------------------------------------------

    def run(self, offer_launch: bool = True) -> None:
        """Main loop."""
        if offer_launch:
            self.start_discord(ask_first=True)
        found = self.s.hooks.discover()
        if found:
            self.report.info(f"{len(found)} game(s) from an earlier session are still running.")
        handlers: Dict[str, Callable[[], None]] = {
            "1": self.start_quest,
            "2": self.watch,
            "3": self.queue_screen,
            "4": self.settings_screen,
            "?": self.help_screen,
            "d": self.start_discord,
        }
        while True:
            choice = self.home()
            if choice == "q":
                self.quit()
                return
            handlers[choice]()
