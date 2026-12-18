"""Rendering and input for the terminal.

Text that comes from outside (game names, clipboard text, paths, error
messages) is never parsed as markup: it goes into rich as ``Text`` objects
(see ``plain`` and ``line``). A name such as ``Weird [/] game`` used to be
read as markup and crash veskquest with a MarkupError; and ``escape()``
alone isn't enough, since rich still eats the backslash in ``a\\[b``.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator, List, Optional, Sequence, Tuple, Union

from rich.console import Console, RenderableType
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from ..domain.models import HistoryEntry
from ..infra.clients import ClientStatus
from ..infra.hooks import Hook
from ..services.launcher import format_remaining
from ..services.queue import QueueState

console = Console()

Part = Union[str, Tuple[str, str]]


def plain(value: object, style: str = "") -> Text:
    """External text as a rich renderable that is never parsed as markup."""
    return Text(str(value), style=style)


def line(*parts: Part) -> Text:
    """Join plain strings and (text, style) pairs into one markup-free line."""
    return Text.assemble(*parts)


BANNER = r"""
 __   _____ ___ _  _____  _   _ ___ ___ _____
 \ \ / / __/ __| |/ / _ \| | | | __/ __|_   _|
  \ V /| _|\__ \ ' < (_) | |_| | _|\__ \ | |
   \_/ |___|___/_|\_\__\_\\___/|___|___/ |_|
        Discord Quest helper for Linux and Windows
"""


class ConsoleReporter:
    """``Reporter`` that prints styled, escaped messages."""

    def __init__(self, out: Optional[Console] = None) -> None:
        self.out = out or console

    def _print(self, style: str, prefix: str, message: str) -> None:
        self.out.print(plain(prefix + message, style))

    def info(self, message: str) -> None:
        """Neutral progress."""
        self._print("cyan", "", message)

    def success(self, message: str) -> None:
        """Something worked."""
        self._print("bold green", "✓ ", message)

    def warn(self, message: str) -> None:
        """Something may not work."""
        self._print("yellow", "! ", message)

    def error(self, message: str) -> None:
        """Something failed."""
        self._print("red", "Error: ", message)

    def hint(self, message: str) -> None:
        """Low-priority tip."""
        self._print("dim", "", message)

    @contextmanager
    def busy(self, message: str) -> Iterator[None]:
        """Spinner while a slow step runs."""
        with self.out.status(plain(message, "cyan")):
            yield


# --- input ----------------------------------------------------------------------


def ask(message: str) -> str:
    """Free-text input, stripped."""
    return console.input(line((message, "bold cyan"), " ")).strip()


def confirm(message: str, default: bool = False) -> bool:
    """Yes/no question."""
    return Confirm.ask(plain(message, "bold cyan"), default=default, console=console)


def choose(message: str, choices: Sequence[str], default: str) -> str:
    """One of ``choices`` (case-insensitive)."""
    lowered = [c.lower() for c in choices]
    while True:
        answer = Prompt.ask(
            plain(message, "bold cyan"),
            choices=list(choices),
            default=default,
            console=console,
            case_sensitive=False,
        )
        if answer.lower() in lowered:
            return answer.lower()


# --- rendering -----------------------------------------------------------------


def print_banner() -> None:
    """The application banner."""
    console.print(Panel(Text(BANNER, style="bold magenta"), border_style="cyan"))


def print_menu(running: int = 0, queued: int = 0, duration_minutes: int = 30) -> None:
    """The main menu, with live counts."""
    table = Table(title="[bold yellow]Control Deck[/bold yellow]", border_style="cyan")
    table.add_column("Key", style="bold green", justify="center", width=6)
    table.add_column("Action", style="white")
    counts = ", ".join(
        c for c in (f"{running} playing" if running else "", f"{queued} queued" if queued else "") if c
    )
    counts_note = f" [green]({counts})[/green]" if counts else ""
    table.add_row("1", "Search & Spoof Game from Discord Database")
    table.add_row("2", "Paste Game from Clipboard [dim](name or quest text)[/dim]")
    table.add_row("3", "Recent & Favorite Games")
    table.add_row("4", "Manual Spoof (Direct Executable Name)")
    table.add_row("5", f"Now Playing & Queue{counts_note}")
    table.add_row("6", f"Set Default Duration [dim](now {duration_minutes} min)[/dim]")
    table.add_row("7", "Discord Status / Launch")
    table.add_row("s", "Stream Quest Helper [dim](game + window to screen-share)[/dim]")
    table.add_row("0", "Exit [dim](option to keep hooks running)[/dim]")
    console.print(table)


def _yes_no(value: object, good: str = "yes", bad: str = "no") -> str:
    if value is None:
        return "[yellow]unknown[/yellow]"
    return f"[green]{good}[/green]" if value else f"[red]{bad}[/red]"


def display_client_status(
    statuses: List[ClientStatus],
    selected: Optional[ClientStatus],
    unsupported_running: Sequence[str] = (),
) -> None:
    """Every Discord build found, and anything that would stop quests progressing."""
    if unsupported_running:
        console.print(
            plain(
                f"! {', '.join(unsupported_running)} is running, but only the official Discord app "
                "makes quest progress. Keep the Discord app open while quests run.",
                "yellow",
            )
        )
    if not statuses:
        console.print(
            plain(
                "The Discord desktop app wasn't found. Install it from https://discord.com/download "
                "(Arch: sudo pacman -S discord).",
                "red",
            )
        )
        return
    table = Table(title="[bold green]Discord[/bold green]")
    for column in ("App", "Installed", "Running"):
        table.add_column(column, style="bold" if column == "App" else None)
    for status in statuses:
        name = line(status.spec.name, (" ◀" if status is selected else "", "cyan"))
        table.add_row(name, _yes_no(status.install, good=str(status.install)), _yes_no(status.running))
    console.print(table)
    if selected and selected.ready:
        console.print(plain(f"✓ Ready: games started now will show up in {selected.spec.name}.", "green"))
    if selected:
        for issue in selected.problems():
            console.print(plain(f"! {issue}", "yellow"))


def _hook_row(hook: Hook, queue_path: Optional[str]) -> List[RenderableType]:
    if hook.executable == queue_path:
        source = "from queue"
    else:
        source = "started here" if hook.owned else "background"
    row: List[RenderableType] = [
        "▶",
        plain(hook.name),
        plain(hook.executable),
        f"{format_remaining(hook.remaining_seconds)} left",
        f"[green]playing[/green] [dim]{source}[/dim]",
    ]
    return row


def _queue_rows(queue: QueueState) -> List[List[RenderableType]]:
    rows: List[List[RenderableType]] = []
    for idx, item in enumerate(queue.items, start=1):
        if not queue.runner_pid:
            status = "[yellow]waiting (queue stopped)[/yellow]"
        else:
            status = "next" if idx == 1 else "waiting"
        row: List[RenderableType] = [
            str(idx),
            plain(item.name),
            plain(item.path),
            f"{item.duration_minutes} min",
            status,
        ]
        rows.append(row)
    return rows


def display_now_playing(
    hooks: List[Hook],
    queue: QueueState,
    log_lines: Sequence[str] = (),
) -> None:
    """The game(s) running now, then the games waiting in the queue."""
    if queue.last_error:
        console.print(plain(f"! Queue problem: {queue.last_error}", "yellow"))
        for log_line in log_lines:
            console.print(plain(f"  {log_line}", "dim"))
    if not hooks and not queue.items:
        console.print("[yellow]Nothing is playing and the queue is empty.[/yellow]")
        return

    table = Table(title="[bold green]Now Playing & Queue[/bold green]")
    table.add_column("#", style="bold green", justify="right")
    table.add_column("Game Name", style="bold cyan")
    table.add_column("Executable Hook", style="magenta")
    table.add_column("Time", justify="right")
    table.add_column("Status")

    queue_path = queue.current.path if queue.current else None
    for hook in hooks:
        table.add_row(*_hook_row(hook, queue_path))
    for row in _queue_rows(queue):
        table.add_row(*row)
    console.print(table)
    if queue.waiting_for and queue.items:
        console.print(plain(f"The queue starts its next game when '{queue.waiting_for}' finishes.", "dim"))
    elif queue.break_until and queue.items:
        resumes = time.strftime("%H:%M", time.localtime(queue.break_until))
        console.print(plain(f"Short break between games; the next one starts at {resumes}.", "dim"))


def display_history(entries: List[HistoryEntry], default_minutes: int = 30) -> None:
    """Recent and favorite games."""
    if not entries:
        console.print("[yellow]No recent games yet. Launch one with option 1, 2 or 4.[/yellow]")
        return
    table = Table(title="[bold green]Recent & Favorite Games[/bold green]")
    table.add_column("#", style="bold green", justify="right")
    table.add_column("", width=2)
    table.add_column("Game Name", style="bold cyan")
    table.add_column("Executable Hook", style="magenta")
    table.add_column("Minutes", justify="right")
    for idx, entry in enumerate(entries, start=1):
        minutes = (
            str(entry.duration_minutes)
            if entry.duration_minutes
            else f"[dim]{default_minutes} (default)[/dim]"
        )
        table.add_row(
            str(idx),
            "[yellow]★[/yellow]" if entry.favorite else "",
            plain(entry.name),
            plain(f"{entry.path} {entry.arguments}".strip()),
            minutes,
        )
    console.print(table)
