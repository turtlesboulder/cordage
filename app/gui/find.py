"""Search: a page-level find/replace bar and a notebook-wide search dialog.

The FindBar lives as a bottom toolbar on the main window. It attaches to the
current page editor (like the FormattingBar) and uses extraSelections to
highlight every match. The NotebookFindDialog runs across the whole notebook
and can open any page (passing the query so its matches highlight on open)
or replace across every page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolBar,
    QToolButton,
    QVBoxLayout,
)

if TYPE_CHECKING:
    from gui.tabs import PageEditor
    from notebook import Notebook


class FindBar(QToolBar):
    """Bottom-of-window find/replace bar for the current page."""

    def __init__(self, parent=None) -> None:
        super().__init__("Find", parent)
        self.setMovable(False)
        self._editor: "PageEditor | None" = None

        self._query = QLineEdit(self)
        self._query.setPlaceholderText("Find...")
        self._query.setMinimumWidth(180)

        prev_btn = QToolButton(self); prev_btn.setText("◀")
        prev_btn.setToolTip("Previous match (Shift+Enter)")
        next_btn = QToolButton(self); next_btn.setText("▶")
        next_btn.setToolTip("Next match (Enter)")

        self._case = QCheckBox("Aa", self)
        self._case.setToolTip("Match case")
        self._whole = QCheckBox("Wd", self)
        self._whole.setToolTip("Whole word")

        self._replace = QLineEdit(self)
        self._replace.setPlaceholderText("Replace...")
        self._replace.setMinimumWidth(160)

        replace_btn = QToolButton(self); replace_btn.setText("Replace")
        replace_all_btn = QToolButton(self); replace_all_btn.setText("All")
        replace_all_btn.setToolTip("Replace all matches in this page")

        self._status = QLabel("", self)

        close_btn = QToolButton(self); close_btn.setText("✕")
        close_btn.setToolTip("Close (Esc)")

        for w in (self._query, prev_btn, next_btn, self._case, self._whole,
                  self._replace, replace_btn, replace_all_btn,
                  self._status, close_btn):
            self.addWidget(w)

        self._query.textChanged.connect(self._refresh_highlights)
        self._case.toggled.connect(self._refresh_highlights)
        self._whole.toggled.connect(self._refresh_highlights)
        self._query.returnPressed.connect(self.find_next)
        next_btn.clicked.connect(self.find_next)
        prev_btn.clicked.connect(self.find_prev)
        replace_btn.clicked.connect(self.replace_one)
        replace_all_btn.clicked.connect(self.replace_all_in_page)
        close_btn.clicked.connect(self.hide_bar)

        QShortcut(QKeySequence("Shift+Return"), self._query, self.find_prev)
        QShortcut(QKeySequence("Esc"), self, self.hide_bar)

        self.setVisible(False)

    # ---- attach / state ----------------------------------------------

    def attach(self, editor: "PageEditor | None") -> None:
        # Clear old editor's highlights first.
        if self._editor is not None and self._editor is not editor:
            self._editor.set_highlights("")
        self._editor = editor
        if self.isVisible():
            self._refresh_highlights()

    def show_for_find(self, focus_replace: bool = False) -> None:
        self.setVisible(True)
        target = self._replace if focus_replace else self._query
        target.setFocus()
        target.selectAll()
        self._refresh_highlights()

    def hide_bar(self) -> None:
        if self._editor is not None:
            self._editor.set_highlights("")
        self.setVisible(False)

    # ---- helpers ------------------------------------------------------

    def _flags(self) -> QTextDocument.FindFlag:
        flags = QTextDocument.FindFlag(0)
        if self._case.isChecked():
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        if self._whole.isChecked():
            flags |= QTextDocument.FindFlag.FindWholeWords
        return flags

    def _refresh_highlights(self) -> None:
        if self._editor is None:
            return
        count = self._editor.set_highlights(
            self._query.text(),
            case_sensitive=self._case.isChecked(),
            whole_word=self._whole.isChecked(),
        )
        self._status.setText(f"{count} match{'es' if count != 1 else ''}"
                             if self._query.text() else "")

    def find_next(self) -> None:
        if self._editor is None or not self._query.text():
            return
        if not self._editor.find(self._query.text(), self._flags()):
            cursor = self._editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self._editor.setTextCursor(cursor)
            self._editor.find(self._query.text(), self._flags())

    def find_prev(self) -> None:
        if self._editor is None or not self._query.text():
            return
        flags = self._flags() | QTextDocument.FindFlag.FindBackward
        if not self._editor.find(self._query.text(), flags):
            cursor = self._editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self._editor.setTextCursor(cursor)
            self._editor.find(self._query.text(), flags)

    def replace_one(self) -> None:
        if self._editor is None or not self._query.text():
            return
        cursor = self._editor.textCursor()
        if cursor.hasSelection() and self._matches_selection(cursor.selectedText()):
            cursor.insertText(self._replace.text())
            self._editor.schedule_save()
        self.find_next()
        self._refresh_highlights()

    def replace_all_in_page(self) -> None:
        if self._editor is None or not self._query.text():
            return
        editor = self._editor
        cursor = editor.textCursor()
        cursor.beginEditBlock()
        try:
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            editor.setTextCursor(cursor)
            count = 0
            while editor.find(self._query.text(), self._flags()):
                c = editor.textCursor()
                c.insertText(self._replace.text())
                count += 1
        finally:
            cursor.endEditBlock()
        editor.schedule_save()
        self._refresh_highlights()
        self._status.setText(f"Replaced {count}")

    def _matches_selection(self, text: str) -> bool:
        query = self._query.text()
        if self._case.isChecked():
            return text == query
        return text.lower() == query.lower()


class NotebookFindDialog(QDialog):
    """Search every page in the notebook; offer to open a result or replace."""

    pageRequested = Signal(str, str, bool, bool)  # rel_id, query, case, whole_word
    replaced = Signal()                            # fired after a successful Replace All

    def __init__(self, notebook: "Notebook", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Find in Notebook")
        self.resize(460, 520)
        self._notebook = notebook

        self._query = QLineEdit(self)
        self._query.setPlaceholderText("Find in notebook...")
        self._case = QCheckBox("Match case", self)
        self._whole = QCheckBox("Whole word", self)

        opts_row = QHBoxLayout()
        opts_row.addWidget(self._case)
        opts_row.addWidget(self._whole)
        opts_row.addStretch(1)

        self._results = QListWidget(self)
        self._status = QLabel("", self)

        self._replace = QLineEdit(self)
        self._replace.setPlaceholderText("Replace with...")
        replace_all_btn = QPushButton("Replace All in Notebook", self)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)

        layout = QVBoxLayout(self)
        layout.addWidget(self._query)
        layout.addLayout(opts_row)
        layout.addWidget(self._results, 1)
        layout.addWidget(self._status)
        layout.addWidget(self._replace)
        layout.addWidget(replace_all_btn)
        layout.addWidget(buttons)

        self._query.returnPressed.connect(self._search)
        self._query.textChanged.connect(self._reset_status)
        self._case.toggled.connect(self._search)
        self._whole.toggled.connect(self._search)
        self._results.itemActivated.connect(self._open_result)
        replace_all_btn.clicked.connect(self._replace_all)
        buttons.rejected.connect(self.reject)

    def _reset_status(self) -> None:
        self._status.setText("")

    def _search(self) -> None:
        self._results.clear()
        query = self._query.text()
        if not query:
            self._status.setText("")
            return
        results = self._notebook.search(
            query,
            case_sensitive=self._case.isChecked(),
            whole_word=self._whole.isChecked(),
        )
        for rel, count in results:
            item = QListWidgetItem(f"{rel} — {count} match{'es' if count != 1 else ''}")
            item.setData(Qt.ItemDataRole.UserRole, rel)
            self._results.addItem(item)
        total = sum(c for _, c in results)
        self._status.setText(
            f"{len(results)} page{'s' if len(results) != 1 else ''}"
            f", {total} match{'es' if total != 1 else ''}"
            if results else "No matches."
        )

    def _open_result(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.ItemDataRole.UserRole)
        if rel:
            self.pageRequested.emit(rel, self._query.text(),
                                    self._case.isChecked(),
                                    self._whole.isChecked())

    def _replace_all(self) -> None:
        if not self._query.text():
            return
        count = self._notebook.replace_all(
            self._query.text(), self._replace.text(),
            case_sensitive=self._case.isChecked(),
            whole_word=self._whole.isChecked(),
        )
        self._status.setText(f"Replaced {count} occurrence{'s' if count != 1 else ''}.")
        if count:
            self.replaced.emit()
        self._search()
