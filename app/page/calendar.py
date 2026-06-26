"""Calendar content for a page.

A ``CalendarBlock`` is a top-level block (like ``TableBlock``): a month grid
whose day cells hold rich content. Unlike a table it is a **view over a
date-keyed model** — ``entries`` maps an ISO date (``"YYYY-MM-DD"``) to that
day's :class:`~page.table.CellContent`, for *every* date the user has touched,
not just the displayed month. The editor renders one month at a time; switching
month/year just re-projects the same ``entries``, so content placed on an
off-screen month is remembered.

Calendars deliberately publish **no cell variables** (that distinction is
enforced in the GUI/arithmetic layers). Pure data — no Qt — so the domain layer
stays headless.
"""

from __future__ import annotations

import calendar as _calendar
from dataclasses import dataclass, field

from page.table import CellContent

# Same object-replacement character other inline objects use is *not* needed
# here — a calendar is a block-level structure, rendered as its own table.

# Default first-day-of-week: Sunday. stdlib ``calendar`` uses 0=Mon..6=Sun.
SUNDAY = 6
MONDAY = 0


def month_weeks(year: int, month: int, week_start: int = SUNDAY) -> list[list[int]]:
    """The weeks of ``month``/``year`` as rows of 7 day-numbers, ``0`` for
    days that fall outside the month (leading/trailing padding). Thin wrapper
    over stdlib :class:`calendar.Calendar` so layout stays canonical."""
    cal = _calendar.Calendar(firstweekday=week_start)
    return cal.monthdayscalendar(year, month)


def weekday_headers(week_start: int = SUNDAY) -> list[str]:
    """Short weekday labels (``"Sun"`` … ) ordered to match ``week_start``."""
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return [names[(week_start + i) % 7] for i in range(7)]


def month_name(month: int) -> str:
    """Full English month name for ``month`` (1-12)."""
    if 1 <= month <= 12:
        return _calendar.month_name[month]
    return ""


def iso_date(year: int, month: int, day: int) -> str:
    """``"YYYY-MM-DD"`` key for a calendar cell."""
    return f"{year:04d}-{month:02d}-{day:02d}"


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """``(year, month)`` moved ``delta`` months (may be negative)."""
    index = (year * 12 + (month - 1)) + delta
    return index // 12, index % 12 + 1


@dataclass
class CalendarBlock:
    """A month calendar embedded in a page.

    ``year``/``month`` are the currently displayed month. ``entries`` is the
    full model: ISO-date -> :class:`CellContent`, only for dates that carry
    content. ``week_start`` is 0=Mon..6=Sun (default Sunday)."""

    year: int = 2000
    month: int = 1
    entries: dict[str, CellContent] = field(default_factory=dict)
    week_start: int = SUNDAY
    col_widths: list[float] = field(default_factory=list)  # 7 column %s; [] = equal


__all__ = ["CalendarBlock", "month_weeks", "weekday_headers", "month_name",
           "iso_date", "shift_month", "SUNDAY", "MONDAY"]
