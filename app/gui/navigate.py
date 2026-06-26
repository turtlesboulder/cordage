"""Navigate menu helpers: the Go-to-Page dialog (closest-match jump)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QVBoxLayout,
)


class GoToPageDialog(QDialog):
    """Type a page name; the closest match opens. Labels match the notebook's
    page_labels (collisions are disambiguated by folder path)."""

    def __init__(self, labels: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Go to Page")
        self.resize(360, 80)
        self._labels = labels
        self.selected: str | None = None

        layout = QVBoxLayout(self)

        self._input = QLineEdit(self)
        self._input.setPlaceholderText("Page name...")
        completer = QCompleter([label for label, _ in labels], self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._input.setCompleter(completer)
        layout.addWidget(self._input)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Open
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._input.returnPressed.connect(self._accept)

    def _accept(self) -> None:
        query = self._input.text().strip()
        if not query:
            return
        rel = self._closest_match(query)
        if rel is not None:
            self.selected = rel
            self.accept()

    def _closest_match(self, query: str) -> str | None:
        query_lower = query.lower()
        # 1) exact case-sensitive label match
        for label, rel in self._labels:
            if label == query:
                return rel
        # 2) exact case-insensitive match
        for label, rel in self._labels:
            if label.lower() == query_lower:
                return rel
        # 3) case-insensitive prefix
        for label, rel in self._labels:
            if label.lower().startswith(query_lower):
                return rel
        # 4) case-insensitive substring
        for label, rel in self._labels:
            if query_lower in label.lower():
                return rel
        return None
