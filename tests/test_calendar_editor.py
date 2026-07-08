"""Calendar editor behavior: insert, month memory, no variables, regions."""

import pytest
from PySide6.QtGui import QTextTable

from gui.tabs import PROP_CALENDAR_KIND
from page import (
    CalendarBlock, CellContent, PageDocument, TableBlock, TextBlock,
)

pytestmark = pytest.mark.gui


def _find_calendar(editor):
    frame = editor.document().rootFrame()
    it = frame.begin()
    while not it.atEnd():
        child = it.currentFrame()
        if isinstance(child, QTextTable) and \
                child.format().boolProperty(PROP_CALENDAR_KIND):
            return child
        it += 1
    return None


def test_insert_calendar(editor):
    editor.insert_calendar()
    cals = [b for b in editor.to_document().blocks
            if isinstance(b, CalendarBlock)]
    assert len(cals) == 1


def test_month_navigation_remembers_offscreen_content(editor):
    cal = CalendarBlock(year=2026, month=6, entries={
        "2026-06-15": CellContent(blocks=[TextBlock(text="A")])})
    editor.set_document(PageDocument(blocks=[cal]))
    table = _find_calendar(editor)
    editor._navigate_calendar(table, +1)            # -> July
    c = editor._extract_calendar(table)
    assert (c.year, c.month) == (2026, 7)
    assert c.entries["2026-06-15"].blocks[0].text == "A"  # June remembered
    editor._navigate_calendar(table, -1)            # back to June
    assert editor._extract_calendar(table).month == 6


def test_calendar_publishes_no_variables_but_table_does(editor):
    table = TableBlock(name="T", rows=1, cols=1,
                       cells=[[CellContent(blocks=[TextBlock(text="7")])]])
    cal = CalendarBlock(year=2026, month=6, entries={
        "2026-06-10": CellContent(blocks=[TextBlock(text="5")])})
    editor.set_document(PageDocument(blocks=[TextBlock(text="x"), table, cal]))
    env = editor._build_env()
    assert any("T_A1" in k for k in env)
    assert not any("Calendar" in k for k in env)


def test_today_cell_has_thicker_border(editor):
    """Today's day cell gets a visually distinct (thicker) border; every other
    day cell doesn't, and the border follows month navigation."""
    import datetime
    from PySide6.QtGui import QTextTableCellFormat
    from page.calendar import iso_date, month_weeks

    editor.insert_calendar()
    table = _find_calendar(editor)
    today = datetime.date.today()
    weeks = month_weeks(today.year, today.month, 6)

    def bordered_dates():
        found = set()
        for w, week in enumerate(weeks):
            for c, day in enumerate(week):
                if day == 0:
                    continue
                cell = table.cellAt(w + 2, c)
                cf = QTextTableCellFormat(cell.format())
                if cf.topBorder() > 0:
                    found.add(iso_date(today.year, today.month, day))
        return found

    assert bordered_dates() == {today.isoformat()}

    # Navigating away clears the stale border; navigating back restores it.
    editor._navigate_calendar(table, +1)
    any_border = any(
        QTextTableCellFormat(table.cellAt(r, c).format()).topBorder() > 0
        for r in range(2, table.rows()) for c in range(table.columns())
    )
    assert any_border is False

    editor._navigate_calendar(table, -1)
    assert bordered_dates() == {today.isoformat()}


def test_calendar_region_classification(editor):
    cal = CalendarBlock(year=2026, month=6, entries={
        "2026-06-15": CellContent(blocks=[TextBlock(text="meeting")])})
    editor.set_document(PageDocument(blocks=[cal]))
    table = _find_calendar(editor)
    title = table.cellAt(0, 1).firstCursorPosition().position()
    weekday = table.cellAt(1, 2).firstCursorPosition().position()
    pad = table.cellAt(2, 0).firstCursorPosition().position()  # June wk0 col0
    num = table.cellAt(4, 1).firstCursorPosition().position() + 1  # in "15"
    note = editor._day_note_start(table.cellAt(4, 1)).position()
    assert editor._calendar_region(title) == "protected"
    assert editor._calendar_region(weekday) == "protected"
    assert editor._calendar_region(pad) == "protected"
    assert editor._calendar_region(num) == "daynum"
    assert editor._calendar_region(note) == "entry"
