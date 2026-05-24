"""The tabbed page area: one PageEditor per open page.

PageEditor is a rich-text view of a page. Links are real character-format
anchors (like an <a>): auto-links are derived from notebook page names and
are ephemeral (recomputed on every edit); manual links and explicit
un-links ("suppressed" spans) are stored in the page document and never
auto-removed.
"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QTextCharFormat, QTextCursor, QTextFormat,
)
from PySide6.QtWidgets import QInputDialog, QMessageBox, QTabWidget, QTextEdit

from notebook import Notebook
from page import FormatSpan, Link, Page, PageDocument

AUTOSAVE_DELAY_MS = 1000
LINK_COLOR = QColor("#2a6dd6")

PROP_MANUAL = QTextFormat.Property.UserProperty
PROP_SUPPRESSED = QTextFormat.Property.UserProperty + 1
# Mark fragments where the user explicitly set foreground / underline, so
# link styling doesn't blow them away on the next autolink pass.
PROP_USER_FG = QTextFormat.Property.UserProperty + 2
PROP_USER_UL = QTextFormat.Property.UserProperty + 3

_WORD = re.compile(r"\w", re.UNICODE)


def _link_format(target: str, manual: bool) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setAnchor(True)
    fmt.setAnchorHref(target)
    fmt.setForeground(LINK_COLOR)
    fmt.setFontUnderline(True)
    fmt.setProperty(PROP_MANUAL, manual)
    return fmt


def _suppressed_format() -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setProperty(PROP_SUPPRESSED, True)
    fmt.setProperty(PROP_MANUAL, True)
    return fmt


def _plain_format() -> QTextCharFormat:
    return QTextCharFormat()


def _format_from_span(span: FormatSpan) -> QTextCharFormat:
    """Build a QTextCharFormat that sets exactly the user attrs in ``span``.
    Sets PROP_USER_FG/UL markers when color/underline are explicitly set so
    link styling won't override them later."""
    fmt = QTextCharFormat()
    if span.bold: fmt.setFontWeight(QFont.Weight.Bold)
    if span.italic: fmt.setFontItalic(True)
    if span.underline is not None:
        fmt.setFontUnderline(span.underline)
        fmt.setProperty(PROP_USER_UL, True)
    if span.strikethrough: fmt.setFontStrikeOut(True)
    if span.font_size is not None: fmt.setFontPointSize(span.font_size)
    if span.color is not None:
        fmt.setForeground(QColor(span.color))
        fmt.setProperty(PROP_USER_FG, True)
    if span.background is not None: fmt.setBackground(QColor(span.background))
    return fmt


def _user_only_format(fmt: QTextCharFormat) -> QTextCharFormat:
    """Strip link/suppressed visuals (anchor, link blue, link underline) but
    keep user formatting — including foreground/underline if the user
    explicitly set them (PROP_USER_FG/UL)."""
    new = QTextCharFormat()
    if fmt.fontWeight() != QFont.Weight.Normal:
        new.setFontWeight(fmt.fontWeight())
    if fmt.fontItalic(): new.setFontItalic(True)
    if fmt.fontStrikeOut(): new.setFontStrikeOut(True)
    sz = fmt.fontPointSize()
    if sz > 0: new.setFontPointSize(sz)
    if fmt.background().style() != Qt.BrushStyle.NoBrush:
        new.setBackground(fmt.background())
    if fmt.boolProperty(PROP_USER_FG):
        new.setForeground(fmt.foreground())
        new.setProperty(PROP_USER_FG, True)
    if fmt.boolProperty(PROP_USER_UL):
        new.setFontUnderline(fmt.fontUnderline())
        new.setProperty(PROP_USER_UL, True)
    return new


def _user_span(start: int, end: int, fmt: QTextCharFormat,
               is_anchor: bool) -> FormatSpan | None:
    """Extract a FormatSpan of the user attrs from a fragment. Anchor frags
    contribute foreground/underline only when the user explicitly set them
    (PROP_USER_FG / PROP_USER_UL)."""
    span = FormatSpan(start, end)
    if fmt.fontWeight() == QFont.Weight.Bold: span.bold = True
    if fmt.fontItalic(): span.italic = True
    user_ul = fmt.boolProperty(PROP_USER_UL)
    if user_ul:
        span.underline = fmt.fontUnderline()
    elif not is_anchor and fmt.fontUnderline():
        span.underline = True
    if fmt.fontStrikeOut(): span.strikethrough = True
    sz = fmt.fontPointSize()
    if sz > 0: span.font_size = sz
    user_fg = fmt.boolProperty(PROP_USER_FG)
    fg = fmt.foreground()
    if user_fg and fg.style() != Qt.BrushStyle.NoBrush:
        span.color = fg.color().name()
    elif not is_anchor and fg.style() != Qt.BrushStyle.NoBrush:
        span.color = fg.color().name()
    bg = fmt.background()
    if bg.style() != Qt.BrushStyle.NoBrush:
        span.background = bg.color().name()
    return None if span.is_empty() else span


class PageEditor(QTextEdit):
    linkActivated = Signal(str)  # target id

    def __init__(self, page: Page, doc: PageDocument, notebook: Notebook,
                 parent=None) -> None:
        super().__init__(parent)
        self.page = page
        self.notebook = notebook
        self._suspend = False
        self.setAcceptRichText(False)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(AUTOSAVE_DELAY_MS)
        self._timer.timeout.connect(self._on_idle)
        self.textChanged.connect(self._on_text_changed)

        self.set_document(doc)

    # ---- load / save --------------------------------------------------

    def set_document(self, doc: PageDocument) -> None:
        self._suspend = True
        self.setPlainText(doc.text)
        # Formatting first, then links: merge so link styling layers on top of
        # user formatting without wiping it.
        for span in doc.formats:
            self._span_cursor(span.start, span.end).mergeCharFormat(
                _format_from_span(span)
            )
        for link in doc.links:
            cursor = self._span_cursor(link.start, link.end)
            if link.suppressed:
                cursor.mergeCharFormat(_suppressed_format())
            else:
                cursor.mergeCharFormat(_link_format(link.target, link.manual))
        self._suspend = False
        self._autolink()
        self.document().setModified(False)

    def reload(self) -> None:
        self.set_document(self.page.read_document())

    def to_document(self) -> PageDocument:
        text = self.toPlainText()
        link_spans: list[Link] = []
        format_spans: list[FormatSpan] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    start = frag.position()
                    end = start + frag.length()
                    is_anchor = fmt.isAnchor()
                    if is_anchor:
                        link_spans.append(Link(
                            start, end, fmt.anchorHref(),
                            bool(fmt.property(PROP_MANUAL)),
                        ))
                    elif fmt.boolProperty(PROP_SUPPRESSED):
                        link_spans.append(Link(start, end, "", True))
                    span = _user_span(start, end, fmt, is_anchor)
                    if span is not None:
                        format_spans.append(span)
                it += 1
            block = block.next()
        return PageDocument(
            text=text,
            links=self._merge_links(link_spans),
            formats=self._merge_formats(format_spans),
        )

    @staticmethod
    def _merge_links(spans: list[Link]) -> list[Link]:
        spans.sort(key=lambda lk: lk.start)
        merged: list[Link] = []
        for span in spans:
            prev = merged[-1] if merged else None
            if (prev is not None and prev.end == span.start
                    and prev.target == span.target
                    and prev.manual == span.manual):
                prev.end = span.end
            else:
                merged.append(span)
        return merged

    @staticmethod
    def _merge_formats(spans: list[FormatSpan]) -> list[FormatSpan]:
        spans.sort(key=lambda fs: fs.start)
        merged: list[FormatSpan] = []
        for span in spans:
            prev = merged[-1] if merged else None
            same = (prev is not None and prev.end == span.start
                    and prev.bold == span.bold
                    and prev.italic == span.italic
                    and prev.underline == span.underline
                    and prev.strikethrough == span.strikethrough
                    and prev.font_size == span.font_size
                    and prev.color == span.color
                    and prev.background == span.background)
            if same:
                prev.end = span.end
            else:
                merged.append(span)
        return merged

    def schedule_save(self) -> None:
        """Run the idle handler soon (used by formatting changes which don't
        emit textChanged on their own)."""
        self._timer.start()

    def set_highlights(self, query: str, *, case_sensitive: bool = True,
                       whole_word: bool = False) -> int:
        """Paint a yellow background behind every match of ``query`` in this
        page using extraSelections. Returns the number of matches."""
        selections: list[QTextEdit.ExtraSelection] = []
        if query:
            flags = 0 if case_sensitive else re.IGNORECASE
            body = re.escape(query)
            if whole_word:
                body = r"(?<!\w)" + body + r"(?!\w)"
            try:
                pattern = re.compile(body, flags)
            except re.error:
                pattern = None
            if pattern is not None:
                fmt = QTextCharFormat()
                fmt.setBackground(QColor("#fff176"))
                for match in pattern.finditer(self.toPlainText()):
                    sel = QTextEdit.ExtraSelection()
                    sel.cursor = self._span_cursor(match.start(), match.end())
                    sel.format = fmt
                    selections.append(sel)
        self.setExtraSelections(selections)
        return len(selections)

    def save(self) -> bool:
        if not self.document().isModified():
            return True
        try:
            self.page.write_document(self.to_document())
        except OSError as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save page:\n{exc}")
            return False
        self.document().setModified(False)
        return True

    # ---- auto-linking -------------------------------------------------

    def _on_text_changed(self) -> None:
        if self._suspend:
            return
        # Run autolink synchronously so link styling doesn't bleed into the
        # next-typed character; save is still debounced.
        self._autolink()
        fmt = self.currentCharFormat()
        if fmt.isAnchor() and not fmt.boolProperty(PROP_MANUAL):
            self.setCurrentCharFormat(_user_only_format(fmt))
        self._timer.start()

    def _on_idle(self) -> None:
        self.save()

    def _protected_ranges(self) -> list[tuple[int, int]]:
        ranges: list[tuple[int, int]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().boolProperty(PROP_MANUAL):
                    start = frag.position()
                    ranges.append((start, start + frag.length()))
                it += 1
            block = block.next()
        return ranges

    def _clear_auto_links(self) -> None:
        block = self.document().begin()
        clears: list[tuple[int, int, QTextCharFormat]] = []
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    if fmt.isAnchor() and not fmt.boolProperty(PROP_MANUAL):
                        start = frag.position()
                        clears.append((start, start + frag.length(),
                                       _user_only_format(fmt)))
                it += 1
            block = block.next()
        for start, end, fmt in clears:
            self._span_cursor(start, end).setCharFormat(fmt)

    def _autolink(self) -> None:
        self._suspend = True
        try:
            self._clear_auto_links()
            index = self.notebook.name_index_from(self.page.path)
            try:
                self_id = self.notebook.rel_id(self.page.path)
                index = {n: i for n, i in index.items() if i != self_id}
            except ValueError:
                pass
            if not index:
                return
            protected = self._protected_ranges()
            text = self.toPlainText()
            names = sorted(index, key=len, reverse=True)
            pattern = re.compile("|".join(re.escape(n) for n in names))
            for match in pattern.finditer(text):
                start, end = match.start(), match.end()
                if self._word_boundary(text, start, end) and not any(
                    start < pe and end > ps for ps, pe in protected
                ):
                    self._apply_link_over(start, end,
                                          index[match.group()], False)
        finally:
            self._suspend = False

    def _apply_link_over(self, start: int, end: int, target: str,
                         manual: bool) -> None:
        """Apply link styling over [start, end) per-fragment, respecting any
        user-set foreground/underline (so a user-colored link stays that
        color)."""
        actions: list[tuple[int, int, QTextCharFormat]] = []
        block = self.document().findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fs = max(frag.position(), start)
                    fe = min(frag.position() + frag.length(), end)
                    if fs < fe:
                        existing = frag.charFormat()
                        fmt = QTextCharFormat()
                        fmt.setAnchor(True)
                        fmt.setAnchorHref(target)
                        fmt.setProperty(PROP_MANUAL, manual)
                        if not existing.boolProperty(PROP_USER_FG):
                            fmt.setForeground(LINK_COLOR)
                        if not existing.boolProperty(PROP_USER_UL):
                            fmt.setFontUnderline(True)
                        actions.append((fs, fe, fmt))
                it += 1
            block = block.next()
        for fs, fe, fmt in actions:
            self._span_cursor(fs, fe).mergeCharFormat(fmt)

    @staticmethod
    def _word_boundary(text: str, start: int, end: int) -> bool:
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        return not _WORD.match(before) and not _WORD.match(after)

    # ---- helpers ------------------------------------------------------

    def _span_cursor(self, start: int, end: int) -> QTextCursor:
        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def _link_at(self, position: int) -> tuple[int, int, str, bool] | None:
        """(start, end, target, manual) of the link covering a position."""
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    start = frag.position()
                    end = start + frag.length()
                    fmt = frag.charFormat()
                    if fmt.isAnchor() and start <= position < end:
                        return (start, end, fmt.anchorHref(),
                                bool(fmt.property(PROP_MANUAL)))
                it += 1
            block = block.next()
        return None

    # ---- interactions -------------------------------------------------

    def mouseReleaseEvent(self, event) -> None:
        # Single click on a link follows it (a setting will make this
        # configurable later). A drag-selection still just selects.
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.textCursor().hasSelection()):
            pos = self.cursorForPosition(event.position().toPoint()).position()
            link = self._link_at(pos)
            if link and link[2]:
                self.linkActivated.emit(link[2])
                return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = self.createStandardContextMenu()
        pos = self.cursorForPosition(event.pos()).position()
        link = self._link_at(pos)
        cursor = self.textCursor()
        menu.addSeparator()
        if link is not None:
            start, end, target, _ = link
            menu.addAction("Open Link",
                           lambda: self.linkActivated.emit(target))
            menu.addAction("Change Target...",
                           lambda: self._change_target(start, end))
            menu.addAction("Edit Display Text...",
                           lambda: self._edit_display(start, end))
            menu.addAction("Remove Link",
                           lambda: self._remove_link(start, end))
        elif cursor.hasSelection():
            menu.addAction("Add Link...", self.add_link)
        menu.exec(event.globalPos())

    def _choose_target(self, title: str) -> str | None:
        labels = self.notebook.page_labels()
        if not labels:
            QMessageBox.information(self, "No pages", "No pages to link to.")
            return None
        mapping = dict(labels)
        choice, ok = QInputDialog.getItem(self, title, "Target page:",
                                          [lbl for lbl, _ in labels], 0,
                                          editable=False)
        return mapping.get(choice) if ok else None

    def _set_manual_link(self, start: int, end: int, target: str) -> None:
        self._suspend = True
        self._apply_link_over(start, end, target, True)
        self._suspend = False
        self.document().setModified(True)
        self.save()

    def _replace_format(self, start: int, end: int,
                        transform) -> None:
        """Walk fragments in [start,end) and replace each with transform(fmt).
        Lets us swap link styling for suppressed/plain while keeping user
        formatting that varies across the range."""
        actions: list[tuple[int, int, QTextCharFormat]] = []
        block = self.document().findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fs = max(frag.position(), start)
                    fe = min(frag.position() + frag.length(), end)
                    if fs < fe:
                        actions.append((fs, fe, transform(frag.charFormat())))
                it += 1
            block = block.next()
        self._suspend = True
        for fs, fe, fmt in actions:
            self._span_cursor(fs, fe).setCharFormat(fmt)
        self._suspend = False
        self.document().setModified(True)
        self.save()

    def add_link(self) -> None:
        """Public entry point so a menu/shortcut can call into the editor."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            QMessageBox.information(self, "Add Link",
                                    "Select some text to make into a link.")
            return
        target = self._choose_target("Add Link")
        if target:
            self._set_manual_link(cursor.selectionStart(),
                                  cursor.selectionEnd(), target)

    def _change_target(self, start: int, end: int) -> None:
        target = self._choose_target("Change Target")
        if target:
            self._set_manual_link(start, end, target)

    def _edit_display(self, start: int, end: int) -> None:
        link = self._link_at(start)
        if link is None:
            return
        current = self.toPlainText()[start:end]
        text, ok = QInputDialog.getText(self, "Edit Display Text",
                                        "Display text:", text=current)
        if not ok or not text or text == current:
            return
        self._suspend = True
        cursor = self._span_cursor(start, end)
        # Replace text using only the user formatting at the start of the span,
        # then re-apply link styling so user formatting (bold etc.) is kept.
        base = _user_only_format(cursor.charFormat())
        cursor.insertText(text, base)
        new_end = start + len(text)
        self._apply_link_over(start, new_end, link[2], True)
        self._suspend = False
        self.document().setModified(True)
        self.save()

    def clear_formatting(self) -> None:
        """Strip all user formatting from the selection (or the current
        paragraph if nothing is selected). Links keep their default styling."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            if not cursor.hasSelection():
                return
        start, end = cursor.selectionStart(), cursor.selectionEnd()

        def transform(fmt: QTextCharFormat) -> QTextCharFormat:
            if fmt.isAnchor():
                new = QTextCharFormat()
                new.setAnchor(True)
                new.setAnchorHref(fmt.anchorHref())
                if fmt.boolProperty(PROP_MANUAL):
                    new.setProperty(PROP_MANUAL, True)
                new.setForeground(LINK_COLOR)
                new.setFontUnderline(True)
                return new
            if fmt.boolProperty(PROP_SUPPRESSED):
                new = QTextCharFormat()
                new.setProperty(PROP_SUPPRESSED, True)
                new.setProperty(PROP_MANUAL, True)
                return new
            return QTextCharFormat()

        self._replace_format(start, end, transform)

    def _remove_link(self, start: int, end: int) -> None:
        # Strip the link's anchor/visuals but keep the user's formatting, and
        # mark the span suppressed so auto-linking won't immediately re-add it.
        def transform(fmt: QTextCharFormat) -> QTextCharFormat:
            new = _user_only_format(fmt)
            new.setProperty(PROP_SUPPRESSED, True)
            new.setProperty(PROP_MANUAL, True)
            return new
        self._replace_format(start, end, transform)


class PageTabs(QTabWidget):
    statusMessage = Signal(str)
    currentPageChanged = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setDocumentMode(True)
        self.notebook: Notebook | None = None
        self._editors: dict[str, PageEditor] = {}
        self.tabCloseRequested.connect(self._close_tab)
        self.currentChanged.connect(self._current_changed)

    def set_notebook(self, notebook: Notebook) -> None:
        self.close_all()
        self.notebook = notebook

    @staticmethod
    def _key(page: Page) -> str:
        return str(page.path.resolve())

    def open_page(self, page: Page) -> None:
        if self.notebook is None:
            return
        key = self._key(page)
        existing = self._editors.get(key)
        if existing is not None:
            self.setCurrentWidget(existing)
            existing.setFocus()
            return
        try:
            doc = page.read_document()
        except OSError as exc:
            QMessageBox.critical(self, "Open failed", f"Could not open page:\n{exc}")
            return
        editor = PageEditor(page, doc, self.notebook, self)
        self._editors[key] = editor
        self.addTab(editor, page.name)
        editor.document().modificationChanged.connect(
            lambda modified, e=editor: self._modification_changed(e, modified)
        )
        editor.linkActivated.connect(self._follow)
        self.setCurrentWidget(editor)
        editor.setFocus()

    def _follow(self, target: str) -> None:
        if not target or self.notebook is None:
            return
        page = self.notebook.page_for_id(target)
        if page.exists():
            self.open_page(page)
        else:
            self.statusMessage.emit(f"Missing linked page: {target}")

    def current_editor(self) -> PageEditor | None:
        widget = self.currentWidget()
        return widget if isinstance(widget, PageEditor) else None

    def open_paths(self) -> list[Path]:
        return [self.widget(i).page.path for i in range(self.count())]

    def active_path(self) -> Path | None:
        editor = self.current_editor()
        return editor.page.path if editor is not None else None

    def flush_all(self) -> None:
        for editor in list(self._editors.values()):
            editor.save()

    def close_all(self) -> None:
        self.flush_all()
        while self.count():
            self.removeTab(0)
        self._editors.clear()

    def close_path(self, path: Path | str) -> bool:
        key = str(Path(path).resolve())
        editor = self._editors.pop(key, None)
        if editor is None:
            return False
        editor.save()
        index = self.indexOf(editor)
        if index != -1:
            self.removeTab(index)
        return True

    def close_under(self, folder: Path | str) -> None:
        root = Path(folder).resolve()
        for key, editor in list(self._editors.items()):
            if Path(key).is_relative_to(root):
                editor.save()
                index = self.indexOf(editor)
                if index != -1:
                    self.removeTab(index)
                del self._editors[key]

    # ---- internal -----------------------------------------------------

    def _modification_changed(self, editor: PageEditor, modified: bool) -> None:
        index = self.indexOf(editor)
        if index != -1:
            self.setTabText(index, ("*" if modified else "") + editor.page.name)
        if editor is self.currentWidget():
            self._emit_status(editor)

    def _current_changed(self, index: int) -> None:
        widget = self.widget(index)
        if isinstance(widget, PageEditor):
            self._emit_status(widget)
            self.currentPageChanged.emit(widget.page.path)
        else:
            self.statusMessage.emit("")
            self.currentPageChanged.emit(None)

    def _emit_status(self, editor: PageEditor) -> None:
        state = "modified" if editor.document().isModified() else "saved"
        self.statusMessage.emit(f"{editor.page.name} — {state}")

    def _close_tab(self, index: int) -> None:
        widget = self.widget(index)
        if isinstance(widget, PageEditor):
            widget.save()
            self._editors.pop(self._key(widget.page), None)
        self.removeTab(index)
