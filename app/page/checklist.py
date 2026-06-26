"""Inline checklist checkboxes for a page.

A checklist is just ordinary paragraphs that each begin with an interactive
checkbox. The checkbox is a single character in the block's text (a ballot-box
glyph) marked as interactive by a ``CheckboxSpan``; clicking it toggles the
checked state. Pure data — no Qt — so the domain layer stays headless.
"""

from __future__ import annotations

from dataclasses import dataclass

# Ballot-box glyphs used for the checkbox character in a block's text.
CHECKBOX_UNCHECKED = "☐"  # U+2610
CHECKBOX_CHECKED = "☑"    # U+2611


@dataclass
class CheckboxSpan:
    """An interactive checkbox: the single character at offset ``start`` in the
    owning block's text is a ballot-box glyph whose state is ``checked``."""

    start: int
    checked: bool = False


__all__ = ["CheckboxSpan", "CHECKBOX_UNCHECKED", "CHECKBOX_CHECKED"]
