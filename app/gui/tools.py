"""Tools menu helpers: word count and the incoming / outgoing link reports."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


def count_words(text: str) -> int:
    """Count whitespace-delimited tokens in ``text``."""
    return len(text.split())


class LinkReportDialog(QDialog):
    """Lists pages with a header label. Activating a row opens that page."""

    pageRequested = Signal(str)  # rel_id

    def __init__(self, title: str, header: str,
                 items: list[tuple[str, str | None]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(380, 420)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(header))

        self._list = QListWidget(self)
        if not items:
            placeholder = QListWidgetItem("(None)")
            placeholder.setFlags(placeholder.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self._list.addItem(placeholder)
        else:
            for display, rel in items:
                item = QListWidgetItem(display)
                if rel:
                    item.setData(Qt.ItemDataRole.UserRole, rel)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                self._list.addItem(item)
        self._list.itemActivated.connect(self._activated)
        layout.addWidget(self._list)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _activated(self, item: QListWidgetItem) -> None:
        rel = item.data(Qt.ItemDataRole.UserRole)
        if rel:
            self.pageRequested.emit(rel)
            self.accept()


class WordCountDialog(QDialog):
    def __init__(self, current_label: str, current_count: int,
                 page_count: int, total_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Word Count")
        layout = QFormLayout(self)
        layout.addRow(QLabel("Current page:"), QLabel(current_label))
        layout.addRow(QLabel("Words on this page:"), QLabel(f"{current_count}"))
        layout.addRow(QLabel("Pages in notebook:"), QLabel(f"{page_count}"))
        layout.addRow(QLabel("Notebook total:"), QLabel(f"{total_count}"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
