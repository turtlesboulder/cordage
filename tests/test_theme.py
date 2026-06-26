"""Theme engine: palettes, stylesheet, accent + chart colors (offscreen Qt)."""

import pytest
from PySide6.QtGui import QPalette

from gui import theme

pytestmark = pytest.mark.gui


def test_apply_sets_dark_then_light(qapp):
    theme.apply(qapp, "dark")
    assert theme.active() == "dark"
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() < 128
    theme.apply(qapp, "light")
    assert theme.active() == "light"
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 128


def test_invalid_theme_falls_back_to_default():
    assert theme.normalize("neon") == "dark"


def test_dark_palette_core_roles_are_dark():
    pal = theme.palette("dark")
    for role in ("Window", "Base", "Button", "AlternateBase"):
        c = pal.color(getattr(QPalette.ColorRole, role))
        assert c.lightness() < 128, role
    for role in ("Text", "WindowText", "ButtonText"):
        assert pal.color(getattr(QPalette.ColorRole, role)).lightness() > 128


def test_editor_and_chart_colors_differ_per_theme():
    assert theme.editor_colors("dark").expression != \
        theme.editor_colors("light").expression
    assert theme.chart_colors("dark")["bg"] != theme.chart_colors("light")["bg"]


def test_stylesheet_per_theme():
    dark = theme.stylesheet("dark")
    light = theme.stylesheet("light")
    assert "QToolBar" in dark and "QTabBar::tab" in dark
    assert dark != light


def test_editor_resolves_theme_accents(editor):
    # default settings -> editor uses the theme's expression color
    from gui import theme as t
    assert editor._expr_color.name() == t.editor_colors(editor._settings.theme).expression
