"""Reading text from the clipboard: Wayland or X11 on Linux, PowerShell on Windows."""

from __future__ import annotations

import shutil
import subprocess

from ..errors import ClipboardError
from ..oscompat import IS_WINDOWS, hidden_window_kwargs

# Tried in order, Wayland first.
LINUX_READERS = (
    ("wl-paste", "--no-newline", "--type", "text"),
    ("xclip", "-selection", "clipboard", "-o"),
    ("xsel", "--clipboard", "--output"),
)
WINDOWS_READERS = (("powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"),)


def read_clipboard() -> str:
    """The current clipboard text.

    Raises:
        ClipboardError: If no reader is installed or nothing text-like is copied.
    """
    readers = WINDOWS_READERS if IS_WINDOWS else LINUX_READERS
    available = [cmd for cmd in readers if shutil.which(cmd[0])]
    if not available:
        hint = (
            "PowerShell isn't available." if IS_WINDOWS else "Install wl-clipboard (Wayland) or xclip (X11)."
        )
        raise ClipboardError(f"No clipboard tool found. {hint}")
    for cmd in available:
        try:
            result = subprocess.run(
                list(cmd),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
                check=False,
                **hidden_window_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    raise ClipboardError("The clipboard is empty or doesn't contain text.")
