"""Editor build/extract round-trips and autolink (offscreen Qt)."""

import pytest

from page import (
    CellContent, CheckboxSpan, FormatSpan, ImageSpan, Link, PageDocument,
    TableBlock, TextBlock,
)

pytestmark = pytest.mark.gui


def _set_get(editor, doc):
    editor.set_document(doc)
    return editor.to_document()


def test_text_table_checklist_roundtrip(editor):
    table = TableBlock(name="T", rows=1, cols=2, col_widths=[50.0, 50.0],
                       cells=[[CellContent(blocks=[TextBlock(text="5")]),
                               CellContent(blocks=[TextBlock(text="hi")])]])
    doc = PageDocument(blocks=[
        TextBlock(text="Hello world",
                  formats=[FormatSpan(0, 5, bold=True)]),
        table,
    ])
    out = _set_get(editor, doc)
    assert out == doc


def test_image_roundtrip(editor, notebook, tmp_path):
    from PySide6.QtGui import QImage, QColor
    img = QImage(20, 10, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    src = tmp_path / "pic.png"
    img.save(str(src))
    rel = notebook.add_attachment(str(src))
    doc = PageDocument(blocks=[TextBlock(
        text="￼", images=[ImageSpan(0, rel, 20, 10)])])
    out = _set_get(editor, doc)
    imgs = [im for b in out.blocks if isinstance(b, TextBlock) for im in b.images]
    assert len(imgs) == 1 and imgs[0].src == rel


def test_checkbox_roundtrip(editor):
    from page import CHECKBOX_UNCHECKED
    doc = PageDocument(blocks=[TextBlock(
        text=f"{CHECKBOX_UNCHECKED} task",
        checkboxes=[CheckboxSpan(0, checked=False)])])
    out = _set_get(editor, doc)
    cbs = [cb for b in out.blocks if isinstance(b, TextBlock) for cb in b.checkboxes]
    assert len(cbs) == 1 and cbs[0].checked is False


def test_autolink_derives_link_from_page_name(editor, notebook, qtbot):
    notebook.create_page("Banana")
    editor.set_document(PageDocument(blocks=[TextBlock(text="")]))
    cursor = editor.textCursor()
    cursor.insertText("I love Banana")
    qtbot.wait(10)  # let the textChanged-driven autolink run
    links = [lk for b in editor.to_document().blocks
             if isinstance(b, TextBlock) for lk in b.links]
    assert any(lk.target == "Banana" and not lk.manual for lk in links)


def test_manual_link_survives_roundtrip(editor, notebook):
    notebook.create_page("Other")
    doc = PageDocument(blocks=[TextBlock(
        text="go Other", links=[Link(3, 8, "Other", manual=True)])])
    out = _set_get(editor, doc)
    links = [lk for b in out.blocks if isinstance(b, TextBlock) for lk in b.links]
    assert any(lk.target == "Other" and lk.manual for lk in links)
