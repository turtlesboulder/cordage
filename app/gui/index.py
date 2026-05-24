"""The Page Directory: a searchable, alphabetical list of every page in the
notebook (opened from the Tools menu).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


class PageDirectoryDialog(QDialog):
    """labels: list of (display label, link id), already sorted alphabetically."""

    def __init__(self, labels: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Page Directory")
        self.resize(380, 480)
        self.selected: str | None = None

        self._search = QLineEdit(self)
        self._search.setPlaceholderText("Search pages...")
        self._list = QListWidget(self)
        for label, rel in labels:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, rel)
            self._list.addItem(item)
        if self._list.count():
            self._list.setCurrentRow(0)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Open
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )

        layout = QVBoxLayout(self)
        layout.addWidget(self._search)
        layout.addWidget(self._list)
        layout.addWidget(buttons)

        self._search.textChanged.connect(self._filter)
        self._search.returnPressed.connect(self._accept)
        self._list.itemActivated.connect(lambda _item: self._accept())
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

    def _filter(self, text: str) -> None:
        needle = text.lower()
        first_visible = None
        for row in range(self._list.count()):
            item = self._list.item(row)
            hidden = needle not in item.text().lower()
            item.setHidden(hidden)
            if not hidden and first_visible is None:
                first_visible = row
        if first_visible is not None:
            self._list.setCurrentRow(first_visible)

    def _accept(self) -> None:
        item = self._list.currentItem()
        if item is not None and not item.isHidden():
            self.selected = item.data(Qt.ItemDataRole.UserRole)
            self.accept()
