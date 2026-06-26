"""Structured table content for a page.

A page is an ordered list of *blocks* (see ``page/__init__.py``). A
``TableBlock`` is one such block: a grid of cells, each cell being its own
recursive list of blocks (so a cell holds rich text today and could nest
tables/charts later). Pure data — no Qt — so the domain layer stays headless.

Cell variables (a numeric cell publishing ``TableName_A1``) are derived in the
GUI/arithmetic layers, not here; this module only stores structure.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def cell_address(row: int, col: int) -> str:
    """Spreadsheet-style address for a zero-based ``(row, col)``: column as
    base-26 letters (A, B, ... Z, AA, ...), row as a 1-based number. So
    ``(0, 0) -> "A1"`` and ``(2, 27) -> "AB3"``."""
    letters = ""
    n = col
    while True:
        letters = chr(ord("A") + n % 26) + letters
        n = n // 26 - 1
        if n < 0:
            break
    return f"{letters}{row + 1}"


@dataclass
class CellContent:
    """One table cell: a recursive list of blocks. In v1 a cell is normally a
    single ``TextBlock``, but the structure already supports nesting."""

    blocks: list = field(default_factory=list)  # list[Block]


@dataclass
class TableBlock:
    """A table embedded in a page.

    ``col_widths`` are relative weights (one per column); an empty list means
    "all columns equal". ``cells`` is row-major: ``cells[row][col]``.
    ``name`` differentiates multiple tables on a page and seeds the cell
    variable names (``<name>_A1``)."""

    name: str = ""
    rows: int = 1
    cols: int = 1
    col_widths: list[float] = field(default_factory=list)
    cells: list[list[CellContent]] = field(default_factory=list)


__all__ = ["TableBlock", "CellContent", "cell_address"]
