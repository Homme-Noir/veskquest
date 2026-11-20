"""Reading text from the Wayland or X11 clipboard."""

from __future__ import annotations

import shutil
import subprocess

from ..errors import ClipboardError

# Tried in order, Wayland first.
READERS = (
    ("wl-paste", "--no-newline", "--type", "text"),
    ("xclip", "-selection", "clipboard", "-o"),
    ("xsel", "--clipboard", "--output"),
)


def read_clipboard() -> str:
    """The current clipboard text.

    Raises:
        ClipboardError: If no reader is installed or nothing text-like is copied.
    """
    available = [cmd for cmd in READERS if shutil.which(cmd[0])]
    if not available:
        raise ClipboardError("No clipboard tool found. Install wl-clipboard (Wayland) or xclip (X11).")
    for cmd in available:
        try:
            result = subprocess.run(
                list(cmd), capture_output=True, text=True, errors="replace", timeout=3, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    raise ClipboardError("The clipboard is empty or doesn't contain text.")
