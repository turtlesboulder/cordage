"""External links: detection, follow, dialog prefill (offscreen Qt)."""

import pytest

from gui.tabs import _is_external_url
from gui.insert import LinkTargetDialog
from page import PageDocument, TextBlock

pytestmark = pytest.mark.gui


def test_is_external_url():
    assert _is_external_url("https://example.com")
    assert _is_external_url("mailto:a@b.com")
    assert not _is_external_url("Cooking/Recipe")
    assert not _is_external_url("")


def test_link_target_dialog_url_and_page():
    d = LinkTargetDialog([("Apple", "Apple")], None, "Add Link")
    d._kind.setCurrentIndex(d._kind.findData("url"))
    d._url.setText("example.com")
    d._accept()
    assert d.result_target() == "https://example.com"  # scheme assumed

    d2 = LinkTargetDialog([("Apple", "Apple")], None)
    d2._kind.setCurrentIndex(d2._kind.findData("page"))
    d2._accept()
    assert d2.result_target() == "Apple"


def test_link_target_dialog_prefill():
    d = LinkTargetDialog([("Apple", "Apple")], None, "Change Target",
                         "https://x.com")
    assert d._kind.currentData() == "url" and d._url.text() == "https://x.com"
    d2 = LinkTargetDialog([("Apple", "Apple"), ("Banana", "Banana")], None,
                          "Change Target", "Banana")
    assert d2._kind.currentData() == "page" and d2._page.currentData() == "Banana"


def test_follow_external_opens_browser(main_window, monkeypatch):
    opened = {}
    from PySide6.QtGui import QDesktopServices
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        staticmethod(lambda u: opened.setdefault("u", u.toString())))
    main_window.tabs._follow("https://google.com")
    assert opened.get("u") == "https://google.com"


def test_follow_internal_opens_page(main_window, notebook):
    notebook.create_page("Target").write_document(
        PageDocument(blocks=[TextBlock(text="hi")]))
    main_window.tabs._follow("Target")
    assert main_window.tabs.current_editor().page.name == "Target"


def test_rename_leaves_external_link_untouched(notebook):
    from page import Link
    a = notebook.create_page("A")
    notebook.create_page("Apple")
    a.write_document(PageDocument(blocks=[TextBlock(
        text="x", links=[Link(0, 1, "https://e.com", manual=True)])]))
    notebook.rename_page(notebook.page_for_id("Apple"), "Apricot")
    links = [lk.target for tb in notebook.page_for_id("A").read_document().text_blocks()
             for lk in tb.links]
    assert "https://e.com" in links
