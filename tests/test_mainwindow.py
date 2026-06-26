"""MainWindow smoke tests: actions registered, open notebook/page, toggles."""

import pytest

from page import PageDocument, TextBlock

pytestmark = pytest.mark.gui


def test_core_actions_registered(main_window):
    for action_id in ("file.new_page", "file.export_site", "file.preview_site",
                      "insert.table", "insert.calendar", "insert.chart",
                      "format.bold", "navigate.back"):
        assert action_id in main_window._actions, action_id


def test_export_action_enabled_with_notebook(main_window):
    assert main_window.export_site_action.isEnabled()
    assert not main_window.preview_site_action.isEnabled()  # until first export


def test_open_page(main_window, notebook):
    notebook.create_page("Hello").write_document(
        PageDocument(blocks=[TextBlock(text="hi there")]))
    main_window.tabs.open_page(notebook.page_for_id("Hello"))
    editor = main_window.tabs.current_editor()
    assert editor is not None and editor.page.name == "Hello"
    assert "hi there" in editor.toPlainText()


def test_bookmark_toolbar_toggle(main_window):
    assert main_window.bookmark_panel.isHidden()
    main_window.bookmark_action.setChecked(True)
    assert not main_window.bookmark_panel.isHidden()
    main_window.bookmark_action.setChecked(False)
    assert main_window.bookmark_panel.isHidden()
