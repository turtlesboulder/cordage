"""MainWindow smoke tests: actions registered, open notebook/page, toggles."""

from pathlib import Path

import pytest

from page import Link, PageDocument, TextBlock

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


def test_seed_document_uses_template(main_window):
    from datetime import date
    main_window.settings.new_page_template = "Log: {name} ({date})\n\n"
    doc = main_window._seed_document("Trip")
    today = date.today().isoformat()
    assert doc.text == f"Log: Trip ({today})\n\n"
    # The {name} substitution carries the heading style.
    span = doc.formats[0]
    assert doc.text[span.start:span.end] == "Trip"
    assert span.bold and span.font_size == 16


def test_seed_document_default_template_matches_original(main_window):
    from datetime import date
    doc = main_window._seed_document("Home")
    assert doc.text == f"Home\n{date.today().isoformat()}\n\n"
    assert doc.formats[0].start == 0 and doc.formats[0].end == 4


def test_bookmark_toolbar_toggle(main_window):
    assert main_window.bookmark_panel.isHidden()
    main_window.bookmark_action.setChecked(True)
    assert not main_window.bookmark_panel.isHidden()
    main_window.bookmark_action.setChecked(False)
    assert main_window.bookmark_panel.isHidden()


def test_print_export_actions_registered(main_window):
    assert "tools.print_page" in main_window._actions
    assert "tools.export_pdf" in main_window._actions


def test_export_pdf_writes_file(main_window, notebook, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtPrintSupport")
    notebook.create_page("Doc").write_document(
        PageDocument(blocks=[TextBlock(text="content to print")]))
    main_window.tabs.open_page(notebook.page_for_id("Doc"))

    out = tmp_path / "page.pdf"
    monkeypatch.setattr(
        "gui.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(out), "PDF files (*.pdf)"))
    monkeypatch.setattr("gui.QMessageBox.information",
                        lambda *a, **k: None)  # don't block on the "Saved" dialog
    main_window.export_pdf()

    assert out.exists() and out.stat().st_size > 0


def test_remember_recent_dedups_and_caps(main_window, tmp_path):
    paths = [str(tmp_path / f"NB{i}") for i in range(12)]
    for p in paths:
        main_window._remember_recent(p)
    recents = main_window._recent_notebooks()
    assert len(recents) == 10                       # capped at the max
    assert recents[0] == str(Path(paths[-1]))       # most-recent first
    main_window._remember_recent(paths[-1])         # re-add existing
    assert main_window._recent_notebooks().count(str(Path(paths[-1]))) == 1


def test_set_notebook_records_recent(main_window, notebook):
    main_window._set_notebook(notebook, remember=True)
    assert str(Path(notebook.path)) in main_window._recent_notebooks()


def test_open_notebook_opens_home_page(qapp, tmp_path, monkeypatch):
    from gui import MainWindow
    from notebookmodel import Notebook

    nb = Notebook.create(tmp_path / "Opened")
    home = nb.create_page("Landing")
    nb.home_page = nb.rel_id(home.path)
    nb.create_page("Other")

    window = MainWindow(restore_last=False)
    try:
        # Drive open_notebook past its dialog: accept with nb selected.
        def fake_exec(self):
            self.selected_path = str(nb.path)
            return True
        monkeypatch.setattr("gui.RecentNotebooksDialog.exec", fake_exec)
        window.open_notebook()
        editor = window.tabs.current_editor()
        assert editor is not None and editor.page.name == "Landing"
    finally:
        window.close()


def test_recent_dialog_select_open_and_remove(qapp, tmp_path):
    from gui.insert import RecentNotebooksDialog
    good = tmp_path / "Good"
    good.mkdir()
    missing = tmp_path / "Gone"  # never created

    dlg = RecentNotebooksDialog([str(good), str(missing)], None)
    dlg._list.setCurrentRow(0)
    dlg._open_selected()
    assert dlg.selected_path == str(good)

    dlg2 = RecentNotebooksDialog([str(missing)], None)
    dlg2._list.setCurrentRow(0)
    dlg2._open_selected()                # a missing folder can't be opened
    assert dlg2.selected_path is None
    dlg2._remove_selected()
    assert dlg2.kept_recents() == []


def test_reload_all_skips_deleted_page(main_window, notebook):
    """A tab whose file was deleted out from under it must not crash reload."""
    page = notebook.create_page("Ghost")
    main_window.tabs.open_page(page)
    page.path.unlink()                 # deleted in the file manager
    main_window.tabs.reload_all()      # should not raise


def test_remove_dead_links_reports_with_deleted_tab_open(
        main_window, notebook, monkeypatch):
    """Repro of the Zombie test: a still-open deleted page must not crash the
    cleanup, and the completion dialog should report the removal."""
    linker = notebook.create_page("Linker")
    linker.write_document(PageDocument(blocks=[TextBlock(
        text="go Zombie", links=[Link(3, 9, "Zombie", manual=True)])]))
    notebook.create_page("Zombie")
    main_window.tabs.open_page(notebook.page_for_id("Zombie"))
    main_window.tabs.open_page(notebook.page_for_id("Linker"))
    notebook.page_for_id("Zombie").path.unlink()  # delete in file manager

    shown = []
    monkeypatch.setattr("gui.QMessageBox.information",
                        lambda *a, **k: shown.append(a))
    main_window.remove_dead_links()

    assert shown, "completion dialog should be shown"
    doc = notebook.page_for_id("Linker").read_document()
    assert all(lk.target != "Zombie"
               for b in doc.text_blocks() for lk in b.links)
