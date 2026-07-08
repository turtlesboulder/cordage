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


def _links(editor):
    return [lk for b in editor.to_document().blocks
            if isinstance(b, TextBlock) for lk in b.links]


def test_auto_link_setting_off_and_on(editor, notebook):
    import dataclasses
    notebook.create_page("Banana")
    # Off: a fresh pass derives nothing and strips prior auto links.
    editor.apply_settings(dataclasses.replace(editor._settings,
                                              auto_link=False))
    editor.set_document(PageDocument(blocks=[TextBlock(text="I love Banana")]))
    assert not any(lk.target == "Banana" for lk in _links(editor))
    # A manual link is untouched by the switch.
    doc = PageDocument(blocks=[TextBlock(
        text="go Banana", links=[Link(3, 9, "Banana", manual=True)])])
    editor.set_document(doc)
    assert any(lk.target == "Banana" and lk.manual for lk in _links(editor))
    # Back on: the settings change itself re-derives the auto link.
    editor.set_document(PageDocument(blocks=[TextBlock(text="I love Banana")]))
    editor.apply_settings(dataclasses.replace(editor._settings,
                                              auto_link=True))
    assert any(lk.target == "Banana" and not lk.manual
               for lk in _links(editor))


def test_manual_link_survives_roundtrip(editor, notebook):
    notebook.create_page("Other")
    doc = PageDocument(blocks=[TextBlock(
        text="go Other", links=[Link(3, 8, "Other", manual=True)])])
    out = _set_get(editor, doc)
    links = [lk for b in out.blocks if isinstance(b, TextBlock) for lk in b.links]
    assert any(lk.target == "Other" and lk.manual for lk in links)


def _place(editor, pos):
    cursor = editor.textCursor()
    cursor.setPosition(pos)
    editor.setTextCursor(cursor)


def test_evaluate_key_collapses_definition_rhs(editor):
    """The evaluate key on the RHS of a ``name = expr`` definition collapses the
    RHS to its value (as a reference) while leaving the declarative name alone;
    the named value still cascades to other expressions."""
    editor.set_document(PageDocument(blocks=[TextBlock(text="")]))
    editor.textCursor().insertText("x = 5\ny = x + 3")

    # Cursor in the RHS -> the expression collapses to its value.
    _place(editor, len("x = 5\ny = x + 3"))
    assert editor.evaluate_at_cursor() is True
    assert editor.toPlainText() == "x = 5\ny = 8"

    # The collapsed definition still publishes y, so a later reference cascades.
    assert editor._build_env()["y"] == 8


def test_evaluate_key_leaves_definition_name_alone(editor):
    """On the LHS (the variable name) the evaluate key is a no-op, so the name
    is never rewritten into its value and Enter can start a new line."""
    editor.set_document(PageDocument(blocks=[TextBlock(text="")]))
    editor.textCursor().insertText("x = 5\ny = x + 3")
    _place(editor, len("x = 5\n") + 1)  # just after the 'y'
    assert editor.evaluate_at_cursor() is False
    assert editor.toPlainText() == "x = 5\ny = x + 3"


def test_media_kind_classifies_by_extension():
    from gui.tabs import _media_kind
    assert _media_kind("a/b/pic.PNG") == "image"
    assert _media_kind("clip.mov") == "video"
    assert _media_kind("song.flac") == "music"
    assert _media_kind("notes.txt") is None
    assert _media_kind("noext") is None


def test_drop_image_file_inserts_attachment(editor, notebook, tmp_path):
    """A dropped/pasted image file is copied into the notebook and inserted as
    a real ImageSpan, not dropped as raw path text."""
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QColor, QImage
    img = QImage(8, 8, QImage.Format.Format_RGB32)
    img.fill(QColor("blue"))
    src = tmp_path / "dropped.png"
    img.save(str(src))

    editor.set_document(PageDocument(blocks=[TextBlock(text="")]))
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(src))])
    assert editor.canInsertFromMimeData(mime)
    editor.insertFromMimeData(mime)

    out = editor.to_document()
    imgs = [im for b in out.blocks if isinstance(b, TextBlock) for im in b.images]
    assert len(imgs) == 1
    assert notebook.attachment_path(imgs[0].src).exists()


def test_paste_image_data_inserts_attachment(editor, notebook):
    """Raw clipboard image data (a screenshot, no file URL) is saved as a PNG
    attachment and inserted, not left as a transient inline image."""
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QColor, QImage
    img = QImage(6, 6, QImage.Format.Format_RGB32)
    img.fill(QColor("green"))

    editor.set_document(PageDocument(blocks=[TextBlock(text="")]))
    mime = QMimeData()
    mime.setImageData(img)
    editor.insertFromMimeData(mime)

    out = editor.to_document()
    imgs = [im for b in out.blocks if isinstance(b, TextBlock) for im in b.images]
    assert len(imgs) == 1
    stored = notebook.attachment_path(imgs[0].src)
    assert stored.exists() and stored.suffix == ".png"


def _first_image_size(doc):
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().isImageFormat():
                fmt = frag.charFormat().toImageFormat()
                return fmt.width(), fmt.height()
            it += 1
        block = block.next()
    return None


def _wide_png(notebook, tmp_path, w, h, name):
    from PySide6.QtGui import QColor, QImage
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    src = tmp_path / name
    img.save(str(src))
    return notebook.add_attachment(str(src))


def test_printable_document_shrinks_wide_images(editor, notebook, tmp_path):
    """A clone for printing scales an over-wide image down to the page width,
    so it isn't clipped off the right edge; the live document is untouched."""
    qps = pytest.importorskip("PySide6.QtPrintSupport")
    from page import ImageSpan
    rel = _wide_png(notebook, tmp_path, 4000, 100, "wide.png")
    editor.set_document(PageDocument(blocks=[TextBlock(
        text="￼", images=[ImageSpan(0, rel, 4000, 100)])]))

    doc = editor.printable_document(qps.QPrinter())
    w, _ = _first_image_size(doc)
    assert 0 < w < 4000
    assert _first_image_size(editor.document())[0] == 4000


def test_printable_document_shrinks_tall_natural_image(editor, notebook, tmp_path):
    """A tall natural-size image (no explicit width/height) is clamped to the
    page height via its resource size, so it isn't cut at the page break."""
    qps = pytest.importorskip("PySide6.QtPrintSupport")
    from page import ImageSpan
    rel = _wide_png(notebook, tmp_path, 100, 4000, "tall.png")
    editor.set_document(PageDocument(blocks=[TextBlock(
        text="￼", images=[ImageSpan(0, rel, 0, 0)])]))  # natural size

    doc = editor.printable_document(qps.QPrinter())
    w, h = _first_image_size(doc)
    assert 0 < h < 4000 and 0 < w < 100  # scaled down, aspect preserved


def test_can_insert_image_data_enables_context_paste(editor):
    """canInsertFromMimeData must accept image data so the context-menu Paste
    isn't greyed out (the editor is setAcceptRichText(False), which otherwise
    makes Qt reject images)."""
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QColor, QImage
    img = QImage(4, 4, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    mime = QMimeData()
    mime.setImageData(img)
    assert editor.canInsertFromMimeData(mime)
