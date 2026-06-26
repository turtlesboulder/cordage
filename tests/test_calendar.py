"""Tests for the Qt-free calendar helpers."""

import calendar as _stdcal

import pytest

from page.calendar import (
    MONDAY, SUNDAY, iso_date, month_name, month_weeks, shift_month,
    weekday_headers,
)


@pytest.mark.parametrize("year,month,start", [
    (2026, 6, SUNDAY), (2026, 2, MONDAY), (2024, 2, SUNDAY), (2026, 12, MONDAY),
])
def test_month_weeks_matches_stdlib(year, month, start):
    assert month_weeks(year, month, start) == \
        _stdcal.Calendar(start).monthdayscalendar(year, month)


def test_weekday_headers_order():
    assert weekday_headers(SUNDAY)[0] == "Sun"
    assert weekday_headers(MONDAY)[0] == "Mon"
    assert len(weekday_headers(SUNDAY)) == 7


def test_month_name():
    assert month_name(6) == "June"
    assert month_name(13) == ""


def test_iso_date():
    assert iso_date(2026, 6, 5) == "2026-06-05"


def test_shift_month_wraps_years():
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 1, -1) == (2025, 12)
    assert shift_month(2026, 6, 8) == (2027, 2)
    assert shift_month(2026, 6, -8) == (2025, 10)
