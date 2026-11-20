"""Exceptions shared across layers.

Every error veskquest expects to happen in normal use derives from
``VeskquestError``, so the command line can report it cleanly instead of
showing a traceback.
"""


class VeskquestError(Exception):
    """Base class for expected, user-facing failures."""


class CatalogError(VeskquestError):
    """Discord's detectable games list could not be loaded."""


class ClipboardError(VeskquestError):
    """No clipboard tool is available, or the clipboard holds no text."""


class HookError(VeskquestError):
    """A dummy game process could not be started."""
