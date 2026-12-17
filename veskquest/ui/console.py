"""Rendering and input for the terminal.

Text that comes from outside (game names, clipboard text, paths, error
messages) is never parsed as markup: it goes into rich as ``Text`` objects
(see ``plain`` and ``line``). A name such as ``Weird [/] game`` used to be
read as markup and crash veskquest with a MarkupError; and ``escape()``
alone isn't enough, since rich still eats the backslash in ``a\\[b``.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Callable, Iterator, List, Optional, Sequence, Tuple, Union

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
        Linux Vesktop Quest Engine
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
    table.add_row("7", "Discord Client Status / Launch [dim](Vesktop, Equibop)[/dim]")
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
    detection_method: Optional[str],
    native_detector: bool = False,
) -> None:
    """Every supported client found, and how detection is checked."""
    if not statuses:
        console.print(
            "[red]No supported Discord client found. Install Vesktop or Equibop "
            "(native package, not Flatpak).[/red]"
        )
        return
    table = Table(title="[bold green]Discord Clients[/bold green]")
    for column in ("Client", "Installed", "Running", "Rich Presence (arRPC)"):
        table.add_column(column, style="bold" if column == "Client" else None)
    for status in statuses:
        name = line(status.spec.name, (" ◀" if status is selected else "", "cyan"))
        table.add_row(
            name,
            _yes_no(status.install, good=str(status.install)),
            _yes_no(status.running),
            _yes_no(status.rich_presence, "enabled", "disabled"),
        )
    console.print(table)
    if selected and selected.ready:
        console.print(plain(f"✓ Ready: spoofed games will show up in {selected.spec.name}.", "green"))
    if selected:
        for issue in selected.problems():
            console.print(plain(f"! {issue}", "yellow"))
    if native_detector:
        console.print(
            plain("Game detection: Vesktop's native detector (Windows games run as Wine-style hooks).", "dim")
        )
    if detection_method:
        console.print(plain(f"✓ Detection check: on ({detection_method}).", "green"))
    elif native_detector:
        console.print(plain("Detection check: off. Install Node.js (pacman -S nodejs) to turn it on.", "dim"))
    else:
        console.print("[dim]Detection check: off (veskquest can't see what arRPC detected).[/dim]")


def _detected_cell(value: Optional[bool]) -> str:
    return {True: "[green]✓[/green]", False: "[red]✗[/red]"}.get(value, "[dim]?[/dim]")  # type: ignore[arg-type]


def _hook_row(hook: Hook, queue_path: Optional[str], detected: Optional[str]) -> List[RenderableType]:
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
    return row + ([detected] if detected is not None else [])


def _queue_rows(queue: QueueState, with_detected: bool) -> List[List[RenderableType]]:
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
        rows.append(row + ([""] if with_detected else []))
    return rows


def display_now_playing(
    hooks: List[Hook],
    queue: QueueState,
    is_detected: Optional[Callable[[Hook], Optional[bool]]] = None,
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
    if is_detected:
        table.add_column("Detected", justify="center")

    queue_path = queue.current.path if queue.current else None
    for hook in hooks:
        detected = _detected_cell(is_detected(hook)) if is_detected else None
        table.add_row(*_hook_row(hook, queue_path, detected))
    for row in _queue_rows(queue, is_detected is not None):
        table.add_row(*row)
    console.print(table)
    if queue.waiting_for and queue.items:
        console.print(plain(f"The queue starts its next game when '{queue.waiting_for}' finishes.", "dim"))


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
