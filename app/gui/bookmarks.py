"""Bookmark side panel.

Hidden by default and shown/hidden by a toggle button at the far right of the
main toolbar (the panel docks to the right of the splitter). Bookmarks are
per-notebook (stored in the notebook's ``cordage.json``); the panel is pure
view/controller over ``Notebook.bookmarks``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QVBoxLayout, QWidget,
)

if TYPE_CHECKING:
    from notebookmodel import Notebook

_PANEL_WIDTH = 220


class BookmarkPanel(QWidget):
    pageRequested = Signal(str)  # link id of the bookmark to open

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._notebook: "Notebook | None" = None
        self._current: str | None = None  # rel id of the page being viewed

        self.setFixedWidth(_PANEL_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        header = QLabel("Bookmarks", self)
        _hf = header.font()
        _hf.setBold(True)
        header.setFont(_hf)  # bold via font, not QSS (QSS would pin its color)
        self._mark_btn = QPushButton(self)
        self._mark_btn.clicked.connect(self._toggle_current_bookmark)
        self._list = QListWidget(self)
        self._list.itemClicked.connect(self._open_item)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(header)
        layout.addWidget(self._mark_btn)
        layout.addWidget(self._list, 1)

        self.setVisible(False)  # shown via the toolbar's Bookmarks button
        self._update_mark_button()

    # ---- public API ----------------------------------------------------

    def set_open(self, open_: bool) -> None:
        self.setVisible(open_)

    def toggle(self) -> None:
        self.setVisible(not self.isVisible())

    def set_notebook(self, notebook: "Notebook | None") -> None:
        self._notebook = notebook
        self._current = None
        self.refresh()

    def set_current(self, rel: str | None) -> None:
        """Tell the panel which page is being viewed (None when no page)."""
        self._current = rel or None
        self._update_mark_button()

    def refresh(self) -> None:
        """Rebuild the list from the notebook's bookmark store."""
        self._list.clear()
        if self._notebook is None:
            self._update_mark_button()
            return
        labels = dict()
        try:
            labels = {rel: label for label, rel in self._notebook.page_labels()}
        except OSError:
            pass
        for rel in self._notebook.bookmarks:
            item = QListWidgetItem(labels.get(rel, rel))
            item.setData(Qt.ItemDataRole.UserRole, rel)
            if rel not in labels:
                item.setToolTip(f"{rel} (missing)")
            self._list.addItem(item)
        self._update_mark_button()

    def is_expanded(self) -> bool:
        return self.isVisible()

    # ---- internals -----------------------------------------------------

    def _update_mark_button(self) -> None:
        has_page = self._notebook is not None and self._current is not None
        self._mark_btn.setEnabled(has_page)
        if has_page and self._notebook.is_bookmarked(self._current):
            self._mark_btn.setText("★ Remove Bookmark")
        else:
            self._mark_btn.setText("☆ Bookmark This Page")

    def _toggle_current_bookmark(self) -> None:
        if self._notebook is None or self._current is None:
            return
        if self._notebook.is_bookmarked(self._current):
            self._notebook.remove_bookmark(self._current)
        else:
            self._notebook.add_bookmark(self._current)
        self.refresh()

    def _open_item(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.ItemDataRole.UserRole)
        if rel:
            self.pageRequested.emit(rel)

    def _context_menu(self, point) -> None:
        item = self._list.itemAt(point)
        if item is None:
            return
        rel = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("Open", lambda: self.pageRequested.emit(rel))
        menu.addAction("Remove Bookmark", lambda: self._remove(rel))
        menu.exec(self._list.mapToGlobal(point))

    def _remove(self, rel: str) -> None:
        if self._notebook is not None:
            self._notebook.remove_bookmark(rel)
            self.refresh()
