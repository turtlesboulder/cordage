"""Inline video content for a page.

Like an image, a video lives inside a ``TextBlock`` as a single
object-replacement character (U+FFFC) with a ``VideoSpan`` recording where it
sits, the notebook-relative path of the stored copy, and the display size. The
editor draws a poster placeholder for it and overlays a player on click.

Pure data — no Qt — so the domain layer stays headless.
"""

from __future__ import annotations

from dataclasses import dataclass

# Same object-replacement character images use (U+FFFC).
VIDEO_CHAR = "￼"


@dataclass
class VideoSpan:
    """An inline video at offset ``start`` in the owning block's text. ``src``
    is the notebook-relative path of the stored copy; ``width`` / ``height``
    are the display size in pixels (0 = a default size)."""

    start: int
    src: str
    width: int = 0
    height: int = 0


__all__ = ["VideoSpan", "VIDEO_CHAR"]
