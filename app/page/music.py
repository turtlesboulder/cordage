"""Inline music (audio) content for a page.

Like a video, a music file lives inside a ``TextBlock`` as a single
object-replacement character (U+FFFC) with a ``MusicSpan`` recording where it
sits, the notebook-relative path of the stored copy, and the placeholder size.
The editor draws a music-note poster for it and overlays a transport bar on
click. Pure data — no Qt — so the domain layer stays headless.
"""

from __future__ import annotations

from dataclasses import dataclass

# Same object-replacement character images/videos use (U+FFFC).
MUSIC_CHAR = "￼"


@dataclass
class MusicSpan:
    """An inline music file at offset ``start`` in the owning block's text.
    ``src`` is the notebook-relative path of the stored copy; ``width`` /
    ``height`` are the placeholder size in pixels (0 = a default size)."""

    start: int
    src: str
    width: int = 0
    height: int = 0


__all__ = ["MusicSpan", "MUSIC_CHAR"]
