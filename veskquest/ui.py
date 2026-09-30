"""Terminal UI presentation module using rich."""

from typing import List
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .spoofer import ActiveProcess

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


def print_menu() -> None:
    """Render the primary interactive menu."""
    table = Table(title="[bold yellow]Control Deck[/bold yellow]", border_style="cyan")
    table.add_column("Key", style="bold green", justify="center", width=6)
    table.add_column("Action", style="white")

    table.add_row("1", "Search & Spoof Game from Discord Database")
    table.add_row("2", "Manual Spoof (Direct Executable Name)")
    table.add_row("3", "View & Manage Active Processes")
    table.add_row("4", "Stop All Active Processes")
    table.add_row("5", "Exit")
    console.print(table)


def display_active_processes(processes: List[ActiveProcess]) -> None:
    """Print a table of running spoofed sessions.

    Args:
        processes (List[ActiveProcess]): Active process list.
    """
    if not processes:
        console.print("[yellow]No spoofed games are currently running.[/yellow]")
        return

    table = Table(title="[bold green]Running Spoof Sessions[/bold green]")
    table.add_column("PID", style="dim", justify="right")
    table.add_column("Game Name", style="bold cyan")
    table.add_column("Executable Hook", style="magenta")

    for proc in processes:
        table.add_row(str(proc.pid), proc.name, proc.executable)
    console.print(table)


def prompt(message: str) -> str:
    """Display an input prompt.

    Args:
        message (str): Message to display.

    Returns:
        str: User input stripped.
    """
    return console.input(f"[bold cyan]{message}[/bold cyan] ").strip()