"""A plain window titled after a game, for screen-sharing during stream quests.

Run as a script by whichever Python has GTK bindings (PyGObject); it only
uses the standard library otherwise, so it does not need veskquest's
virtualenv. The window closes when the hook process ``--pid`` exits.

To stay out of the way, on Hyprland the window is started on a hidden
special workspace without taking focus; it can still be picked in a screen
share. Elsewhere it opens as a small window.

    python3 stream_window.py --title "Warframe" --pid 1234 --ends 1792730000
"""

import argparse
import html
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import List, Optional

MARKER = "veskquest-stream-window"
SPECIAL_WORKSPACE = "veskquest"
WINDOW_SIZE = (480, 270)


@dataclass
class WindowResult:
    """Outcome of opening the stream window."""

    opened: bool
    # Command that shows/hides the window when it was opened hidden.
    toggle_command: str = ""
    problem: str = ""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _remaining(ends_at: int) -> str:
    left = max(0, int(ends_at - time.time()))
    return f"{left // 60}:{left % 60:02d} left"


def _build_content(gtk, glib, title: str, ends_at: int, gtk4: bool) -> tuple:
    """Create the window's centered labels.

    Returns:
        tuple: (container widget, countdown label).
    """
    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=16)
    box.set_valign(gtk.Align.CENTER)
    heading = gtk.Label()
    escaped = glib.markup_escape_text(title)
    heading.set_markup(f"<span size='xx-large' weight='bold'>{escaped}</span>")
    hint = gtk.Label(label="Share this window in your Discord call to stream it.")
    timer = gtk.Label(label=_remaining(ends_at))
    for widget in (heading, hint, timer):
        if gtk4:
            box.append(widget)
        else:
            box.pack_start(widget, False, False, 0)
    return box, timer


def run(title: str, pid: int, ends_at: int) -> int:
    """Show the window until the hook exits or the window is closed."""
    # PyGObject is an optional system package, only needed for this window.
    import gi  # pylint: disable=import-outside-toplevel,import-error

    try:
        gi.require_version("Gtk", "4.0")
        gtk4 = True
    except ValueError:
        gi.require_version("Gtk", "3.0")
        gtk4 = False
    # pylint: disable-next=import-outside-toplevel,import-error,no-name-in-module
    from gi.repository import GLib, Gtk

    loop = GLib.MainLoop()
    window = Gtk.Window(title=title)
    window.set_default_size(*WINDOW_SIZE)
    box, timer = _build_content(Gtk, GLib, title, ends_at, gtk4)

    if gtk4:
        window.set_child(box)
        window.connect("close-request", lambda *_: loop.quit() or False)
    else:
        window.add(box)
        window.connect("delete-event", lambda *_: loop.quit() or False)

    def tick() -> bool:
        if not _alive(pid):
            loop.quit()
            return False
        timer.set_label(_remaining(ends_at))
        return True

    GLib.timeout_add_seconds(1, tick)
    if gtk4:
        window.present()
    else:
        window.show_all()
    loop.run()
    return 0


def _python_with_gtk() -> Optional[str]:
    """First Python interpreter that can import PyGObject."""
    candidates: List[str] = [sys.executable, "/usr/bin/python3"]
    found = shutil.which("python3")
    if found:
        candidates.append(found)
    for python in dict.fromkeys(candidates):
        try:
            result = subprocess.run(
                [python, "-I", "-c", "import gi"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return python
    return None


def _start_hidden_on_hyprland(command: List[str]) -> str:
    """Start ``command`` on a hidden special workspace without focusing it.

    Returns:
        str: The command that shows/hides the window, or "" if not on Hyprland
        or Hyprland refused.
    """
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not shutil.which("hyprctl"):
        return ""
    shell_command = shlex.join(command)
    rule = f"special:{SPECIAL_WORKSPACE} silent"
    attempts = [
        # Lua config (Hyprland 0.55 and newer)
        (
            ["hyprctl", "dispatch", f'hl.dsp.exec_cmd([==[{shell_command}]==], {{ workspace = "{rule}" }})'],
            f"hyprctl dispatch 'hl.dsp.workspace.toggle_special(\"{SPECIAL_WORKSPACE}\")'",
        ),
        # Classic config syntax
        (
            ["hyprctl", "dispatch", "exec", f"[workspace {rule}] {shell_command}"],
            f"hyprctl dispatch togglespecialworkspace {SPECIAL_WORKSPACE}",
        ),
    ]
    for dispatch, toggle in attempts:
        if "]==]" in shell_command and "hl.dsp" in dispatch[-1]:
            continue
        try:
            result = subprocess.run(dispatch, capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        if result.returncode == 0 and result.stdout.strip() == "ok":
            return toggle
    return ""


def open_window(title: str, pid: int, ends_at: int) -> WindowResult:
    """Open the stream window in the background, out of the way."""
    python = _python_with_gtk()
    if python:
        command = [
            python,
            "-I",
            os.path.abspath(__file__),
            "--title",
            title,
            "--pid",
            str(pid),
            "--ends",
            str(ends_at),
        ]
    elif shutil.which("yad"):
        width, height = WINDOW_SIZE
        command = [
            "yad",
            f"--title={title}",
            f"--text=<span size='large'>{html.escape(title)}</span>",
            "--no-buttons",
            "--center",
            f"--width={width}",
            f"--height={height}",
            f"--timeout={max(1, int(ends_at - time.time()))}",
            "--timeout-indicator=bottom",
        ]
    else:
        return WindowResult(
            False, problem="Install PyGObject (python-gobject) or yad to open a stream window."
        )

    toggle = _start_hidden_on_hyprland(command)
    if toggle:
        return WindowResult(True, toggle_command=toggle)
    # The window must outlive this process; pylint requires a suppression here
    subprocess.Popen(  # pylint: disable=consider-using-with
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return WindowResult(True)


def main(argv=None) -> int:
    """Parse arguments and show the window."""
    parser = argparse.ArgumentParser(prog=MARKER)
    parser.add_argument("--title", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--ends", type=int, required=True)
    args = parser.parse_args(argv)
    return run(args.title, args.pid, args.ends)


if __name__ == "__main__":
    sys.exit(main())
