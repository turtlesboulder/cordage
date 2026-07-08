"""Tests for Settings load/save against the sandboxed QSettings."""

import pytest

from settings import Settings

pytestmark = pytest.mark.gui  # QSettings store comes from the QApplication


@pytest.fixture
def clean_settings():
    from PySide6.QtCore import QSettings
    QSettings().clear()
    yield
    QSettings().clear()


def test_defaults(clean_settings):
    s = Settings()
    assert s.theme == "dark"
    assert s.link_follow == "single"
    assert s.trig_units == "radians"
    assert s.shortcuts == {}


def test_save_load_roundtrip(clean_settings):
    s = Settings(
        theme="light",
        variable_sigil="$",
        link_color="#123456",
        highlight_color="#abcdef",
        autosave_delay_ms=500,
        new_page_seed=True,
        new_page_template="Journal: {name} — {date}\n",
        auto_link=False,
        trig_units="degrees",
        auto_evaluate_expressions=True,
        shortcuts={"format.bold": "Ctrl+Shift+B"},
    )
    s.save()
    loaded = Settings.load()
    assert loaded.theme == "light"
    assert loaded.variable_sigil == "$"
    assert loaded.link_color == "#123456"
    assert loaded.autosave_delay_ms == 500
    assert loaded.new_page_seed is True
    assert loaded.new_page_template == "Journal: {name} — {date}\n"
    assert loaded.auto_link is False
    assert loaded.trig_units == "degrees"
    assert loaded.auto_evaluate_expressions is True
    assert loaded.shortcuts == {"format.bold": "Ctrl+Shift+B"}


def test_invalid_values_fall_back(clean_settings):
    from PySide6.QtCore import QSettings
    store = QSettings()
    store.setValue("preferences/theme", "neon")
    store.setValue("preferences/link_follow", "telepathy")
    store.setValue("preferences/trig_units", "gradians")
    loaded = Settings.load()
    assert loaded.theme == "dark"
    assert loaded.link_follow == "single"
    assert loaded.trig_units == "radians"


def test_defaults_factory_resolves_font_size(clean_settings):
    assert Settings.defaults().default_font_size > 0
