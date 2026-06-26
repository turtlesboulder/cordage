"""Harness smoke tests: prove the domain imports cleanly and the offscreen
QApplication + theme come up."""

import pytest


def test_domain_imports_and_roundtrip(tmp_path):
    from page import Page, PageDocument, TextBlock
    doc = PageDocument(blocks=[TextBlock(text="hello")])
    p = Page(tmp_path / "x.cordage")
    p.write_document(doc)
    assert p.read_document() == doc


def test_notebook_fixture(notebook, make_page):
    from page import PageDocument, TextBlock
    make_page("Home", PageDocument(blocks=[TextBlock(text="hi")]))
    assert any(pg.name == "Home" for pg in notebook.pages())


@pytest.mark.gui
def test_qapp_and_theme(qapp):
    from gui import theme
    assert qapp is not None
    theme.apply(qapp, "dark")
    assert theme.active() == "dark"


@pytest.mark.gui
def test_main_window_launches(main_window):
    assert "file.new_page" in main_window._actions
