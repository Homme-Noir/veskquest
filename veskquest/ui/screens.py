"""What each screen shows, as rich renderables. Nothing here reads input.

Every function returns something to print (or to hand to ``rich.live``),
so screens can be checked in tests by rendering them to text.
"""

from __future__ import annotations

import time
from typing import List, Optional, Sequence, Tuple

from rich import box
from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

from .. import __version__
from ..domain.durations import BREAK_SECONDS, EXTRA_SECONDS
from ..domain.models import GameExecutable, HistoryEntry, QueueItem
from ..infra.clients import ClientStatus
from ..infra.hooks import Hook
from ..services.launcher import format_remaining
from ..services.queue import QueueState
from .text import line, plain

# One accent colour plus status colours, used the same way everywhere.
ACCENT = "magenta"
KEY = f"bold {ACCENT}"
OK, WARN, BAD, MUTED = "green", "yellow", "red", "grey62"

Notice = Tuple[str, str]  # (level, message): level is info/success/warn/error/hint

NOTICE_STYLE = {
    "success": ("✓ ", OK),
    "warn": ("! ", WARN),
    "error": ("✗ ", BAD),
    "info": ("", ""),
    "hint": ("", MUTED),
}


# --- building blocks -------------------------------------------------------------


def header(subtitle: str = "") -> Text:
    """Top line of every screen."""
    title = line(("veskquest", f"bold {ACCENT}"), (f"  v{__version__}", MUTED))
    if subtitle:
        title.append_text(line(("  ›  ", MUTED), (subtitle, "bold")))
    return title


def rule() -> Text:
    """A thin divider."""
    return Text("─" * 60, style=MUTED)


def notices(items: Sequence[Notice]) -> Optional[RenderableType]:
    """Messages from the last action, so a redrawn screen doesn't lose them."""
    if not items:
        return None
    lines = []
    for level, message in items:
        prefix, style = NOTICE_STYLE.get(level, ("", ""))
        lines.append(plain(prefix + message, style))
    return Padding(Group(*lines), (0, 0, 0, 2))


def key_list(rows: Sequence[Tuple[str, str, str]]) -> Table:
    """Menu entries: key, label, short description."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(justify="right", style=KEY, no_wrap=True)
    grid.add_column(style="bold", no_wrap=True)
    grid.add_column(style=MUTED)
    for key, label, note in rows:
        grid.add_row(key, label, note)
    return grid


def progress_bar(hook: Hook, width: int = 24) -> ProgressBar:
    """Progress of one running game."""
    total = max(1, hook.duration_seconds or 1)
    done = int(total * hook.progress) if hook.duration_seconds else 0
    return ProgressBar(total=total, completed=done, width=width, complete_style=OK, finished_style=OK)


def _minutes(minutes: int, relaxed: bool) -> str:
    extra = f" + {EXTRA_SECONDS[0] // 60}–{EXTRA_SECONDS[1] // 60} min extra" if relaxed else " exactly"
    return f"{minutes} min{extra}"


# --- status ---------------------------------------------------------------------


def discord_status(selected: Optional[ClientStatus], unsupported: Sequence[str] = ()) -> Text:
    """One line saying whether quests can progress right now."""
    if selected is None:
        status = line(("● Not installed", BAD), ("  get it from discord.com/download", MUTED))
    elif selected.ready:
        status = line(("● Ready", OK), (f"  {selected.spec.name}", MUTED))
    elif selected.install and not selected.running:
        status = line(("● Not running", WARN), ("  press ", MUTED), ("d", KEY), (" to start it", MUTED))
    else:
        problems = selected.problems()
        status = line(("● Not ready", WARN), (f"  {problems[0] if problems else ''}", MUTED))
    if unsupported:
        status.append_text(
            line(("\n", ""), (f"  {', '.join(unsupported)} can't earn quests; keep Discord open too", WARN))
        )
    return status


def playing_status(hooks: Sequence[Hook]) -> RenderableType:
    """What's playing, with a small progress bar each."""
    if not hooks:
        return plain("Nothing", MUTED)
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column()
    grid.add_column(style=MUTED, no_wrap=True)
    for hook in hooks:
        grid.add_row(
            plain(f"▶ {hook.name}", "bold"),
            progress_bar(hook, 16),
            f"{format_remaining(hook.remaining_seconds)} left",
        )
    return grid


def queue_status(queue: QueueState) -> Text:
    """How many games are waiting, and what happens next."""
    if not queue.items:
        return plain("Empty", MUTED)
    count = len(queue.items)
    text = line((f"{count} waiting", "bold"), (f"  ·  next: {queue.items[0].name}", MUTED))
    if not queue.runner_pid:
        text.append_text(line(("  (paused: open Queue to restart it)", WARN)))
    elif queue.break_until:
        resumes = time.strftime("%H:%M", time.localtime(queue.break_until))
        text.append_text(line((f"  at {resumes}", MUTED)))
    return text


def status_strip(
    selected: Optional[ClientStatus],
    unsupported: Sequence[str],
    hooks: Sequence[Hook],
    queue: QueueState,
) -> Table:
    """Discord, playing and queue status, aligned."""
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style=MUTED, no_wrap=True)
    grid.add_column()
    grid.add_row("Discord", discord_status(selected, unsupported))
    grid.add_row("Playing", playing_status(hooks))
    grid.add_row("Queue", queue_status(queue))
    return grid


# --- screens --------------------------------------------------------------------


def home(
    selected: Optional[ClientStatus],
    unsupported: Sequence[str],
    hooks: Sequence[Hook],
    queue: QueueState,
    recent_notices: Sequence[Notice] = (),
) -> RenderableType:
    """The home screen."""
    rows = [
        ("1", "Start a quest", "game name, copied quest text, or a recent game"),
        ("2", "Watch progress", "live timers for what's playing"),
        ("3", "Queue", f"{len(queue.items)} waiting" if queue.items else "run games one after another"),
        ("4", "Settings", "minutes, extra time, Discord app"),
    ]
    if selected is not None and selected.install and not selected.running:
        rows.append(("d", "Start Discord", "quests only count while it's open"))
    rows += [("?", "Help", "how it works, what counts"), ("q", "Quit", "games keep running")]
    parts: List[RenderableType] = [header(), "", status_strip(selected, unsupported, hooks, queue)]
    shown = notices(recent_notices)
    if shown is not None:
        parts += ["", shown]
    parts += ["", rule(), "", key_list(rows), ""]
    return Group(*parts)


def start_prompt(recent: Sequence[HistoryEntry]) -> RenderableType:
    """The start-a-quest screen, before anything is typed."""
    parts: List[RenderableType] = [
        header("Start a quest"),
        "",
        line(("Type a game name", "bold"), (" (as on the quest card), or press ", ""), ("Enter", KEY)),
        line(("to use the quest text you copied from Discord.", "")),
        plain("You can also type an exact .exe name, like game.exe.", MUTED),
    ]
    if recent:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(justify="right", style=KEY)
        grid.add_column(style="bold")
        grid.add_column(style=MUTED)
        for idx, entry in enumerate(recent, start=1):
            note = f"{entry.duration_minutes} min" if entry.duration_minutes else ""
            grid.add_row(str(idx), plain(("★ " if entry.favorite else "") + entry.name), note)
        parts += ["", plain("Recent", MUTED), grid]
    parts.append("")
    return Group(*parts)


def search_results(
    query: str, results: Sequence[Tuple[str, Optional[GameExecutable]]], total: int
) -> RenderableType:
    """Matches for a search: name, and what it would run as."""
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style=MUTED)
    table.add_column("#", justify="right", style=KEY)
    table.add_column("Game", style="bold")
    table.add_column("Runs as", style=MUTED)
    for idx, (name, exe) in enumerate(results, start=1):
        table.add_row(
            str(idx), plain(name), plain(exe.path) if exe else plain("can't be used (no PC .exe)", BAD)
        )
    more = f"  (showing {len(results)} of {total})" if total > len(results) else ""
    title = line(
        (f"{total} match{'es' if total != 1 else ''} for ", MUTED), (f"'{query}'", "bold"), (more, MUTED)
    )
    return Group(title, "", table, "")


def confirm_card(
    name: str,
    *,
    exe: GameExecutable,
    minutes: int,
    relaxed: bool,
    playing: Sequence[str],
    alternatives: int,
    queue_first: bool = False,
) -> RenderableType:
    """What's about to happen, and the keys to change it.

    ``queue_first`` makes "add to queue" the Enter default (something is
    playing, or the user came from the queue screen).
    """
    queue_first = queue_first or bool(playing)
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style=MUTED, no_wrap=True)
    grid.add_column()
    grid.add_row("Runs as", plain(exe.path))
    grid.add_row("Time", plain(_minutes(minutes, relaxed)))
    if playing:
        grid.add_row(
            "Then", line((f"{', '.join(playing)} is playing", WARN), (", so this joins the queue", ""))
        )
    elif queue_first:
        grid.add_row("Then", plain("joins the queue (starts right away if nothing's playing)", OK))
    else:
        grid.add_row("Then", plain("starts straight away", OK))
    card = Panel(
        grid,
        title=plain(name, "bold"),
        title_align="left",
        border_style=ACCENT,
        box=box.ROUNDED,
        expand=False,
        padding=(0, 2),
    )
    rows = [("Enter", "Add to queue" if queue_first else "Start", "")]
    if queue_first:
        rows.append(("s", "Start now", "alongside what's playing" if playing else "skip the queue"))
    else:
        rows.append(("q", "Add to queue", "start after the others"))
    rows.append(("w", "Start with a stream window", "for 'stream' quests: share that window"))
    rows.append(("m", "Change minutes", "remembered for this game"))
    if alternatives:
        rows.append(
            ("e", "Use another .exe", f"{alternatives} other{'s' if alternatives != 1 else ''} listed")
        )
    rows.append(("b", "Back", ""))
    return Group(card, "", key_list(rows), "")


def watch(hooks: Sequence[Hook], queue: QueueState) -> RenderableType:
    """Live progress for running games and the queue."""
    parts: List[RenderableType] = [header("Watch progress"), ""]
    if hooks:
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold", no_wrap=True)
        table.add_column()
        table.add_column(justify="right", no_wrap=True)
        table.add_column(style=MUTED, no_wrap=True)
        for hook in hooks:
            pct = f"{int(hook.progress * 100)}%" if hook.duration_seconds else ""
            table.add_row(
                plain(f"▶ {hook.name}"),
                progress_bar(hook, 32),
                pct,
                f"{format_remaining(hook.remaining_seconds)} left",
            )
        parts.append(table)
    else:
        parts.append(plain("Nothing is playing right now.", MUTED))
    if queue.items:
        parts += ["", plain("Up next", MUTED)]
        if queue.break_until:
            resumes = time.strftime("%H:%M", time.localtime(queue.break_until))
            parts.append(plain(f"  short break, next game starts at {resumes}", MUTED))
        for idx, item in enumerate(queue.items, start=1):
            parts.append(
                line((f"  {idx}. ", MUTED), (item.name, ""), (f"  {item.duration_minutes} min", MUTED))
            )
    parts += ["", plain("Ctrl+C to go back. Games keep running.", MUTED)]
    return Group(*parts)


def queue_table(hooks: Sequence[Hook], queue: QueueState) -> RenderableType:
    """The queue: what's playing from it, then what's waiting."""
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style=MUTED)
    table.add_column("#", justify="right", style=KEY)
    table.add_column("Game", style="bold")
    table.add_column("Time", justify="right")
    table.add_column("Status")
    current = queue.current.path if queue.current else None
    for hook in hooks:
        source = "from queue" if hook.executable == current else "started by hand"
        table.add_row(
            "▶",
            plain(hook.name),
            f"{format_remaining(hook.remaining_seconds)} left",
            line(("playing", OK), (f"  {source}", MUTED)),
        )
    for idx, item in enumerate(queue.items, start=1):
        if not queue.runner_pid:
            status = plain("waiting (queue stopped)", WARN)
        else:
            status = plain("next" if idx == 1 else "waiting", "" if idx == 1 else MUTED)
        table.add_row(str(idx), plain(item.name), f"{item.duration_minutes} min", status)
    return table


def queue_screen(hooks: Sequence[Hook], queue: QueueState, log_lines: Sequence[str] = ()) -> RenderableType:
    """The queue screen."""
    parts: List[RenderableType] = [header("Queue"), ""]
    parts += queue_body(hooks, queue, log_lines)
    rows = [("a", "Add a game", "")]
    if hooks:
        rows.append(("s", "Stop what's playing", "the queue moves on to its next game"))
    if queue.items:
        rows.append(("1-9", "Remove that game", "type its number"))
        rows.append(("c", "Clear the waiting games", "what's playing keeps going"))
    if hooks or queue.items:
        rows.append(("x", "Stop everything", "the queue and every game"))
    if queue.items and not queue.runner_pid:
        rows.append(("r", "Restart the queue", ""))
    rows.append(("b", "Back", ""))
    parts += ["", key_list(rows), ""]
    return Group(*parts)


def queue_body(
    hooks: Sequence[Hook], queue: QueueState, log_lines: Sequence[str] = ()
) -> List[RenderableType]:
    """Queue problems, the table, and what the runner is waiting for."""
    parts: List[RenderableType] = []
    if queue.last_error:
        parts.append(plain(f"! Queue problem: {queue.last_error}", WARN))
        parts += [plain(f"  {log_line}", MUTED) for log_line in log_lines]
        parts.append("")
    if not hooks and not queue.items:
        parts.append(plain("Nothing is playing and the queue is empty.", MUTED))
        return parts
    parts.append(queue_table(hooks, queue))
    if queue.waiting_for and queue.items:
        parts.append(plain(f"The queue starts its next game when '{queue.waiting_for}' finishes.", MUTED))
    elif queue.break_until and queue.items:
        resumes = time.strftime("%H:%M", time.localtime(queue.break_until))
        parts.append(plain(f"Short break between games; the next one starts at {resumes}.", MUTED))
    return parts


def settings_screen(
    minutes: int, relaxed: bool, selected: Optional[ClientStatus], unsupported: Sequence[str]
) -> RenderableType:
    """Settings, each with its current value."""
    extra = (
        f"On  (+{EXTRA_SECONDS[0] // 60}–{EXTRA_SECONDS[1] // 60} min per game, "
        f"{BREAK_SECONDS[0] // 60}–{BREAK_SECONDS[1] // 60} min breaks in the queue)"
        if relaxed
        else "Off  (exact times, no breaks)"
    )
    grid = Table.grid(padding=(0, 2))
    grid.add_column(justify="right", style=KEY)
    grid.add_column(style="bold", no_wrap=True)
    grid.add_column()
    grid.add_row(
        "1",
        "Minutes per quest",
        line((f"{minutes}", "bold"), ("  games you've timed yourself keep their own", MUTED)),
    )
    grid.add_row("2", "Extra time and breaks", plain(extra))
    grid.add_row("3", "Discord app", discord_status(selected, unsupported))
    return Group(header("Settings"), "", grid, "", key_list([("b", "Back", "")]), "")


HELP_TEXT = """\
How it works
  Discord counts a quest when its desktop app sees the game running.
  veskquest starts a tiny stand-in program with the game's name, so you
  don't need the game installed. It uses no login and no Discord API.

What you need
  • The official Discord desktop app, open and logged in. Vesktop and the
    browser can't earn play quests.
  • The quest accepted first: Discover → Quests → Accept.
  • One game at a time: Discord seems to count only one. Use the queue.

When it's done
  Claim the reward in Discord: Discover → Quests.

Account risk
  Discord has been cracking down on quest automation since April 2026.
  This could cost you access to Quests or your account. Only use it on an
  account you're prepared to lose. See the README for details.
"""


def help_screen() -> RenderableType:
    """Short explanation of how veskquest works and its risks."""
    body = Text(HELP_TEXT)
    for heading in ("How it works", "What you need", "When it's done", "Account risk"):
        start = HELP_TEXT.index(heading)
        body.stylize("bold " + (WARN if heading == "Account risk" else ACCENT), start, start + len(heading))
    return Group(header("Help"), "", body, key_list([("b", "Back", "")]), "")


def client_table(statuses: Sequence[ClientStatus], selected: Optional[ClientStatus]) -> Table:
    """Every Discord build found (for --check and Settings)."""
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style=MUTED)
    for column in ("App", "Installed", "Running"):
        table.add_column(column)
    for status in statuses:
        name = line((status.spec.name, "bold"), ("  ◀ used" if status is selected else "", ACCENT))
        installed = plain(status.install or "no", OK if status.install else MUTED)
        running = plain("yes" if status.running else "no", OK if status.running else MUTED)
        table.add_row(name, installed, running)
    return table


def finished_summary(names: Sequence[str]) -> Text:
    """Shown when the last game ends."""
    games = ", ".join(names) if names else "Everything"
    return line(
        ("✓ ", OK), (f"{games} finished. ", "bold"), ("Claim the rewards in Discord: Discover → Quests.", "")
    )


def queue_item_label(item: QueueItem) -> str:
    """'Name (16 min)' for messages."""
    return f"{item.name} ({item.duration_minutes} min)"
