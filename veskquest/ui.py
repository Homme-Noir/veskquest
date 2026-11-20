"""Terminal UI presentation module using rich."""

from typing import Callable, List, Optional
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .history import HistoryEntry
from .questqueue import QueueState
from .spoofer import ActiveProcess
from .clients import ClientStatus

console = Console()


def print_banner() -> None:
    """Print the application banner."""
    ascii_banner = Text(
        r"""
 __   _____ ___ _  _____  _   _ ___ ___ _____
 \ \ / / __/ __| |/ / _ \| | | | __/ __|_   _|
  \ V /| _|\__ \ ' < (_) | |_| | _|\__ \ | |
   \_/ |___|___/_|\_\__\_\\___/|___|___/ |_|
        Linux Vesktop Quest Engine
        """,
        style="bold magenta",
    )
    console.print(Panel(ascii_banner, border_style="cyan"))


def print_menu(running: int = 0, queued: int = 0, duration_minutes: int = 30) -> None:
    """Render the primary interactive menu.

    Args:
        running (int): Number of games currently running.
        queued (int): Games waiting in the queue.
        duration_minutes (int): Default timer for newly started hooks.
    """
    table = Table(title="[bold yellow]Control Deck[/bold yellow]", border_style="cyan")
    table.add_column("Key", style="bold green", justify="center", width=6)
    table.add_column("Action", style="white")

    counts = [f"{running} playing" if running else "", f"{queued} queued" if queued else ""]
    counts_note = ", ".join(c for c in counts if c)
    counts_note = f" [green]({counts_note})[/green]" if counts_note else ""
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
    """Colored yes/no/unknown cell."""
    if value is None:
        return "[yellow]unknown[/yellow]"
    return f"[green]{good}[/green]" if value else f"[red]{bad}[/red]"


def display_client_status(
    statuses: List[ClientStatus],
    selected: Optional[ClientStatus],
    detection_method: Optional[str],
) -> None:
    """Print every supported client found, and how detection is checked.

    Args:
        statuses (List[ClientStatus]): Installed or running clients.
        selected (Optional[ClientStatus]): The client veskquest works with.
        detection_method (Optional[str]): How detection is confirmed, if it can be.
    """
    if not statuses:
        console.print(
            "[red]No supported Discord client found. Install Vesktop or Equibop "
            "(native package, not Flatpak).[/red]"
        )
        return

    table = Table(title="[bold green]Discord Clients[/bold green]")
    table.add_column("Client", style="bold")
    table.add_column("Installed")
    table.add_column("Running")
    table.add_column("Rich Presence (arRPC)")
    for status in statuses:
        name = status.spec.name + (" [cyan]◀[/cyan]" if status is selected else "")
        table.add_row(
            name,
            _yes_no(status.install, good=str(status.install)),
            _yes_no(status.running),
            _yes_no(status.rich_presence, "enabled", "disabled"),
        )
    console.print(table)

    if selected and selected.ready:
        console.print(
            f"[green]✓ Ready: spoofed games will show up in {selected.spec.name}.[/green]"
        )
    if selected:
        for issue in selected.problems():
            console.print(f"[yellow]! {issue}[/yellow]")
    if detection_method:
        console.print(f"[green]✓ Detection check: on ({detection_method}).[/green]")
    else:
        console.print("[dim]Detection check: off (veskquest can't see what arRPC detected).[/dim]")


def format_remaining(seconds: int) -> str:
    """Format seconds as '12m 05s' or '1h 02m'."""
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {secs:02d}s"


def _detected_cell(value: Optional[bool]) -> str:
    return {True: "[green]✓[/green]", False: "[red]✗[/red]"}.get(value, "[dim]?[/dim]")


def display_now_playing(
    processes: List[ActiveProcess],
    queue: QueueState,
    is_detected: Optional[Callable[[ActiveProcess], Optional[bool]]] = None,
) -> None:
    """Print the game(s) running now, then the games waiting in the queue.

    Args:
        processes (List[ActiveProcess]): Running hooks.
        queue (QueueState): Current queue contents.
        is_detected: Optional check whether the client detected a hook.
    """
    if not processes and not queue.items:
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
    for proc in processes:
        if proc.executable == queue_path:
            source = "from queue"
        else:
            source = "started here" if proc.owned else "background"
        row = [
            "▶", proc.name, proc.executable,
            f"{format_remaining(proc.remaining_seconds)} left",
            f"[green]playing[/green] [dim]{source}[/dim]",
        ]
        if is_detected:
            row.append(_detected_cell(is_detected(proc)))
        table.add_row(*row)

    for idx, item in enumerate(queue.items, start=1):
        if not queue.runner_pid:
            status = "[yellow]waiting (queue stopped)[/yellow]"
        else:
            status = "next" if idx == 1 else "waiting"
        row = [str(idx), item.name, item.path, f"{item.duration_minutes} min", status]
        if is_detected:
            row.append("")
        table.add_row(*row)
    console.print(table)

    if queue.waiting_for and queue.items:
        console.print(
            f"[dim]The queue starts its next game when '{queue.waiting_for}' finishes.[/dim]"
        )


def display_history(entries: List[HistoryEntry], default_minutes: int = 30) -> None:
    """Print recent and favorite games.

    Args:
        entries (List[HistoryEntry]): Entries, favorites first.
        default_minutes (int): Duration used when a game has none remembered.
    """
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
        exe = f"{entry.path} {entry.arguments}".strip()
        minutes = (
            str(entry.duration_minutes)
            if entry.duration_minutes
            else f"[dim]{default_minutes} (default)[/dim]"
        )
        table.add_row(
            str(idx), "[yellow]★[/yellow]" if entry.favorite else "", entry.name, exe, minutes
        )
    console.print(table)


def prompt(message: str) -> str:
    """Display an input prompt.

    Args:
        message (str): Message to display.

    Returns:
        str: User input stripped.
    """
    return console.input(f"[bold cyan]{message}[/bold cyan] ").strip()
