#!/usr/bin/env python3
"""Main execution entry point for veskquest."""

import sys
from typing import Any, Dict, List
from rich.prompt import Prompt

from veskquest import ui
from veskquest.api import DiscordAPIError, DiscordClient
from veskquest.spoofer import ProcessSpoofer


class VeskquestApp:
    """Coordinates API interactions, process spoofing, and UI control flow."""

    def __init__(self) -> None:
        self.api = DiscordClient()
        self.spoofer = ProcessSpoofer()

    def handle_search(self) -> None:
        """Handle game search and launch flow."""
        query = ui.prompt("Search game name (e.g. Warframe, Genshin, Marathon):")
        if not query:
            return

        with ui.console.status("[cyan]Querying Discord API..."):
            try:
                results: List[Dict[str, Any]] = self.api.search_games(query)
            except DiscordAPIError as err:
                ui.console.print(f"[red]Error:[/red] {err}")
                return

        if not results:
            ui.console.print("[yellow]No matching games found on Discord.[/yellow]")
            return

        ui.console.print(f"\n[green]Found {len(results)} matches:[/green]")
        for idx, app in enumerate(results[:10], start=1):
            ui.console.print(f"[{idx}] [bold]{app.get('name')}[/bold]")

        choice_str = ui.prompt("Select game number (or press Enter to cancel):")
        if not choice_str.isdigit():
            return

        idx = int(choice_str) - 1
        if not 0 <= idx < min(len(results), 10):
            ui.console.print("[red]Invalid index selection.[/red]")
            return

        selected_app = results[idx]
        exes = self.spoofer.extract_executables(selected_app)
        if not exes:
            ui.console.print("[red]No executable mappings found for this game.[/red]")
            return

        chosen_exe = exes[0]
        if len(exes) > 1:
            ui.console.print("[cyan]Multiple executables available:[/cyan]")
            for e_idx, exe in enumerate(exes, start=1):
                ui.console.print(f"  [{e_idx}] {exe}")
            e_choice = ui.prompt("Select binary index (default 1):")
            if e_choice.isdigit() and 1 <= int(e_choice) <= len(exes):
                chosen_exe = exes[int(e_choice) - 1]

        active = self.spoofer.start_game(
            game_name=str(selected_app.get("name")),
            exe_name=chosen_exe,
        )
        ui.console.print(
            f"[bold green]✓ Launched hook '{active.executable}' "
            f"(PID {active.pid}) for '{active.name}'.[/bold green]"
        )

    def handle_manual(self) -> None:
        """Handle manual direct executable spoofing."""
        exe_name = ui.prompt("Enter exact executable name (e.g. Game.exe):")
        if not exe_name:
            return
        active = self.spoofer.start_game(
            game_name=exe_name,
            exe_name=exe_name,
        )
        ui.console.print(
            f"[bold green]✓ Launched manual hook '{active.executable}' "
            f"(PID {active.pid}).[/bold green]"
        )

    def handle_manage(self) -> None:
        """List active processes and allow stopping single hooks."""
        active_list = list(self.spoofer.active_processes.values())
        ui.display_active_processes(active_list)
        if not active_list:
            return

        target = ui.prompt("Enter executable name to stop (or Enter to go back):")
        if target:
            if self.spoofer.stop_game(target):
                ui.console.print(f"[green]Stopped {target}[/green]")
            else:
                ui.console.print(f"[red]Executable {target} not running.[/red]")

    def run(self) -> None:
        """Primary application event loop."""
        ui.print_banner()
        while True:
            ui.print_menu()
            choice = Prompt.ask(
                "[bold cyan]Action[/bold cyan]",
                choices=["1", "2", "3", "4", "5"],
                default="1",
            )
            if choice == "1":
                self.handle_search()
            elif choice == "2":
                self.handle_manual()
            elif choice == "3":
                self.handle_manage()
            elif choice == "4":
                self.spoofer.stop_all()
                ui.console.print("[green]All spoofed hooks terminated.[/green]")
            elif choice == "5":
                self.spoofer.stop_all()
                ui.console.print("[cyan]Exiting. Cleaned up hooks.[/cyan]")
                sys.exit(0)


def main() -> None:
    """Program execution wrapper."""
    app = VeskquestApp()
    try:
        app.run()
    except KeyboardInterrupt:
        app.spoofer.stop_all()
        ui.console.print("\n[yellow]Interrupted. Cleaned up all hooks.[/yellow]")
        sys.exit(0)


if __name__ == "__main__":
    main()