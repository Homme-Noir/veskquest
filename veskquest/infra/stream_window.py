"""A plain window titled after a game, for screen-sharing during stream quests.

veskquest starts itself with ``--stream-window`` to show it (tkinter, which
ships inside the executable), so it needs nothing installed. The window
closes when the hook process exits.

On Hyprland it opens on a hidden special workspace without taking focus;
it can still be picked in a screen share. Elsewhere it opens as a small window.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import List

from ..oscompat import detached_kwargs
from .hooks import self_command, self_env
from .processes import get_process

STREAM_WINDOW_FLAG = "--stream-window"
SPECIAL_WORKSPACE = "veskquest"
WINDOW_SIZE = (480, 270)


@dataclass
class WindowResult:
    """Outcome of opening the stream window."""

    opened: bool
    # Command that shows/hides the window when it was opened hidden.
    toggle_command: str = ""
    problem: str = ""


def _remaining(ends_at: int) -> str:
    left = max(0, int(ends_at - time.time()))
    return f"{left // 60}:{left % 60:02d} left"


def run(title: str, pid: int, ends_at: int) -> int:
    """Show the window until the hook exits or the window is closed (runs in a helper process)."""
    try:
        import tkinter  # pylint: disable=import-outside-toplevel
    except ImportError:
        return 1
    root = tkinter.Tk()
    root.title(title)
    root.geometry(f"{WINDOW_SIZE[0]}x{WINDOW_SIZE[1]}")
    frame = tkinter.Frame(root)
    frame.pack(expand=True)
    tkinter.Label(frame, text=title, font=("TkDefaultFont", 20, "bold")).pack(pady=8)
    tkinter.Label(frame, text="Share this window in your Discord call to stream it.").pack()
    timer = tkinter.Label(frame, text=_remaining(ends_at))
    timer.pack(pady=8)

    def tick() -> None:
        if get_process(pid) is None:
            root.destroy()
            return
        timer.config(text=_remaining(ends_at))
        root.after(1000, tick)

    root.after(1000, tick)
    root.mainloop()
    return 0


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
        (  # Lua config (Hyprland 0.55 and newer)
            ["hyprctl", "dispatch", f'hl.dsp.exec_cmd([==[{shell_command}]==], {{ workspace = "{rule}" }})'],
            f"hyprctl dispatch 'hl.dsp.workspace.toggle_special(\"{SPECIAL_WORKSPACE}\")'",
        ),
        (  # Classic config syntax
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


def tkinter_available() -> bool:
    """Whether this Python (or executable) can draw windows."""
    try:
        import tkinter  # pylint: disable=import-outside-toplevel,unused-import  # noqa: F401
    except ImportError:
        return False
    return True


def open_window(title: str, pid: int, ends_at: int) -> WindowResult:
    """Open the stream window in the background, out of the way."""
    if not tkinter_available():
        return WindowResult(
            False, problem="This Python has no tkinter (install `tk`), so no window can open."
        )
    command = self_command(STREAM_WINDOW_FLAG, title, str(pid), str(ends_at))
    if shutil.which("env"):
        # Hyprland starts it with its own environment; pass on what this helper needs.
        extra = {k: v for k, v in self_env().items() if k in ("PYTHONPATH", "PYINSTALLER_RESET_ENVIRONMENT")}
        command = ["env", *(f"{k}={v}" for k, v in extra.items()), *command]
    toggle = _start_hidden_on_hyprland(command)
    if toggle:
        return WindowResult(True, toggle_command=toggle)
    try:
        # The window must outlive this process; pylint wants a `with` otherwise.
        subprocess.Popen(command, env=self_env(), **detached_kwargs())  # pylint: disable=consider-using-with
    except OSError as err:
        return WindowResult(False, problem=f"Couldn't open the stream window: {err}")
    return WindowResult(True)
