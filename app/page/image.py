"""Inline image content for a page.

An image lives inside a ``TextBlock`` as a single object-replacement character
(U+FFFC) in the block's text, with an ``ImageSpan`` recording where it sits and
how to render it. The bytes themselves are a copy stored in the notebook (under
``_attachments/``); ``src`` is that copy's notebook-relative posix path.

Pure data — no Qt — so the domain layer stays headless.
"""

from __future__ import annotations

from dataclasses import dataclass

# The object-replacement character Qt uses for inline objects (images).
IMAGE_CHAR = "￼"


@dataclass
class ImageSpan:
    """An inline image at offset ``start`` in the owning block's text (the
    char there is U+FFFC). ``src`` is the notebook-relative path of the stored
    copy; ``width`` / ``height`` are the display size in pixels (0 = natural)."""

    start: int
    src: str
    width: int = 0
    height: int = 0


__all__ = ["ImageSpan", "IMAGE_CHAR"]
