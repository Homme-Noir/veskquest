"""Text that is never parsed as rich markup.

Text from outside (game names, clipboard text, paths, error messages) goes
into rich as ``Text`` objects. A name such as ``Weird [/] game`` used to be
read as markup and crash veskquest with a MarkupError; and ``escape()``
alone isn't enough, since rich still eats the backslash in ``a\\[b``.
"""

from __future__ import annotations

from typing import Tuple, Union

from rich.text import Text

Part = Union[str, Tuple[str, str]]


def plain(value: object, style: str = "") -> Text:
    """External text as a rich renderable that is never parsed as markup."""
    return Text(str(value), style=style)


def line(*parts: Part) -> Text:
    """Join plain strings and (text, style) pairs into one markup-free line."""
    return Text.assemble(*parts)
