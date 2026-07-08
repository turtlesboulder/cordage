"""Preferences dialog: user-facing settings split across General and
Shortcuts tabs. The Shortcuts tab uses QKeySequenceEdit per action so the
user can rebind any registered action.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from settings import (
    LINK_FOLLOW_CTRL,
    LINK_FOLLOW_DOUBLE,
    LINK_FOLLOW_SINGLE,
    Settings,
    platform_default_font_size,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from notebookmodel import Notebook


def _swatch(color: QColor) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(color)
    return QIcon(pm)


class _ColorButton(QPushButton):
    def __init__(self, initial: str, title: str, parent=None) -> None:
        super().__init__(parent)
        self._title = title
        self._color = initial
        self._refresh()
        self.clicked.connect(self._pick)

    def color(self) -> str:
        return self._color

    def set_color(self, value: str) -> None:
        self._color = value
        self._refresh()

    def _refresh(self) -> None:
        self.setIcon(_swatch(QColor(self._color)))
        self.setText(self._color)

    def _pick(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color), self, self._title)
        if chosen.isValid():
            self._color = chosen.name()
            self._refresh()


class PreferencesDialog(QDialog):
    def __init__(self, settings: Settings,
                 shortcut_registry: list[tuple[str, str, str]],
                 parent=None,
                 notebook: "Notebook | None" = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.resize(540, 480)
        self._shortcut_registry = shortcut_registry  # [(id, default, label)]
        self._kse: dict[str, QKeySequenceEdit] = {}
        self._notebook = notebook
        self._home_combo: QComboBox | None = None
        self._home_initial: str = notebook.home_page if notebook is not None else ""

        tabs = QTabWidget(self)
        tabs.addTab(self._build_general(settings), "General")
        tabs.addTab(self._build_shortcuts(settings), "Shortcuts")

        reset_btn = QPushButton("Reset to Defaults", self)
        reset_btn.clicked.connect(self._reset_all)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(reset_btn)
        layout.addWidget(buttons)

    # ---- General -----------------------------------------------------

    def _build_general(self, settings: Settings) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)

        self._theme = QComboBox(page)
        self._theme.addItem("Dark", "dark")
        self._theme.addItem("Light", "light")
        index = self._theme.findData(settings.theme)
        if index >= 0:
            self._theme.setCurrentIndex(index)
        form.addRow("Theme:", self._theme)

        self._link_follow = QComboBox(page)
        for label, value in (
            ("Single click", LINK_FOLLOW_SINGLE),
            ("Ctrl + click", LINK_FOLLOW_CTRL),
            ("Double click", LINK_FOLLOW_DOUBLE),
        ):
            self._link_follow.addItem(label, value)
        index = self._link_follow.findData(settings.link_follow)
        if index >= 0:
            self._link_follow.setCurrentIndex(index)
        form.addRow("Follow links on:", self._link_follow)

        self._link_color = _ColorButton(settings.link_color, "Link Color", page)
        form.addRow("Link color:", self._link_color)

        self._highlight_color = _ColorButton(
            settings.highlight_color, "Search Highlight Color", page
        )
        form.addRow("Search highlight color:", self._highlight_color)

        self._font_size = QSpinBox(page)
        self._font_size.setRange(6, 72)
        # A stored size of 0 means "platform default"; show the resolved
        # value rather than 0 in the spinbox.
        size = settings.default_font_size
        if size <= 0:
            size = platform_default_font_size()
        self._font_size.setValue(size)
        form.addRow("Default font size:", self._font_size)

        self._autosave = QSpinBox(page)
        self._autosave.setRange(0, 10000)
        self._autosave.setSingleStep(100)
        self._autosave.setSuffix(" ms")
        self._autosave.setSpecialValueText("Off")  # only at value 0
        self._autosave.setValue(settings.autosave_delay_ms)
        form.addRow("Autosave delay:", self._autosave)

        self._auto_link = QCheckBox(
            "Automatically link page names typed in the text", page
        )
        self._auto_link.setChecked(settings.auto_link)
        self._auto_link.setToolTip(
            "When off, links are only created manually (right-click → "
            "Add Link…). Existing manual links are unaffected."
        )
        form.addRow("", self._auto_link)

        self._new_page_seed = QCheckBox(
            "Pre-fill new pages from the template below", page
        )
        self._new_page_seed.setChecked(settings.new_page_seed)
        form.addRow("", self._new_page_seed)

        from PySide6.QtWidgets import QPlainTextEdit
        self._new_page_template = QPlainTextEdit(page)
        self._new_page_template.setPlainText(settings.new_page_template)
        self._new_page_template.setFixedHeight(72)
        self._new_page_template.setToolTip(
            "{name} is replaced with the page name (styled as a heading); "
            "{date} with today's date."
        )
        self._new_page_template.setEnabled(settings.new_page_seed)
        self._new_page_seed.toggled.connect(
            self._new_page_template.setEnabled)
        form.addRow("New page template:", self._new_page_template)

        from PySide6.QtWidgets import QLineEdit
        self._variable_sigil = QLineEdit(page)
        self._variable_sigil.setMaxLength(4)
        self._variable_sigil.setPlaceholderText("(none)")
        self._variable_sigil.setText(settings.variable_sigil)
        form.addRow("Variable prefix (sigil):", self._variable_sigil)

        self._evaluate_key = QKeySequenceEdit(
            QKeySequence(settings.expr_evaluate_key), page
        )
        self._evaluate_key.setToolTip(
            "Key that converts the expression at the cursor into a value"
        )
        form.addRow("Evaluate expression key:", self._evaluate_key)

        self._auto_evaluate = QCheckBox(
            "Also evaluate expressions automatically on autosave", page
        )
        self._auto_evaluate.setChecked(settings.auto_evaluate_expressions)
        form.addRow("", self._auto_evaluate)

        self._trig_units = QComboBox(page)
        self._trig_units.addItem("Radians", "radians")
        self._trig_units.addItem("Degrees", "degrees")
        index = self._trig_units.findData(settings.trig_units)
        if index >= 0:
            self._trig_units.setCurrentIndex(index)
        form.addRow("Trig argument units:", self._trig_units)

        # Home page is per-notebook (stored in cordage.json, not Settings), so
        # the row only appears when a notebook is open and Reset to Defaults
        # leaves it alone.
        if self._notebook is not None:
            self._home_combo = QComboBox(page)
            self._home_combo.addItem("(none)", "")
            for label, rel in self._notebook.page_labels():
                self._home_combo.addItem(label, rel)
            index = self._home_combo.findData(self._home_initial)
            if index < 0:
                index = 0
            self._home_combo.setCurrentIndex(index)
            form.addRow("Home page:", self._home_combo)

        return page

    # ---- Shortcuts ---------------------------------------------------

    def _build_shortcuts(self, settings: Settings) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(
            "Click a shortcut to record a new key combination. "
            "Leave a row blank to disable the action."
        ))
        table = QTableWidget(len(self._shortcut_registry), 2, page)
        table.setHorizontalHeaderLabels(["Action", "Shortcut"])
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        rows = sorted(self._shortcut_registry, key=lambda row: row[2].lower())
        for row_index, (action_id, default, label) in enumerate(rows):
            label_item = QTableWidgetItem(label)
            label_item.setFlags(label_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            label_item.setData(Qt.ItemDataRole.UserRole, action_id)
            table.setItem(row_index, 0, label_item)
            sequence = settings.shortcuts.get(action_id, default)
            edit = QKeySequenceEdit(QKeySequence(sequence), page)
            self._kse[action_id] = edit
            table.setCellWidget(row_index, 1, edit)
        table.resizeColumnsToContents()
        layout.addWidget(table)

        reset_btn = QPushButton("Reset Shortcuts to Defaults", page)
        reset_btn.clicked.connect(self._reset_shortcuts)
        layout.addWidget(reset_btn)
        return page

    # ---- result + reset ----------------------------------------------

    def result_settings(self) -> Settings:
        shortcuts: dict[str, str] = {}
        registry = {aid: default for aid, default, _ in self._shortcut_registry}
        for action_id, edit in self._kse.items():
            sequence = edit.keySequence().toString()
            default = registry.get(action_id, "")
            # Only persist values the user explicitly changed.
            if sequence != default:
                shortcuts[action_id] = sequence
        return Settings(
            link_follow=self._link_follow.currentData(),
            link_color=self._link_color.color(),
            highlight_color=self._highlight_color.color(),
            default_font_size=self._font_size.value(),
            autosave_delay_ms=self._autosave.value(),
            new_page_seed=self._new_page_seed.isChecked(),
            new_page_template=(self._new_page_template.toPlainText()
                               or Settings().new_page_template),
            auto_link=self._auto_link.isChecked(),
            variable_sigil=self._variable_sigil.text(),
            expr_evaluate_key=self._evaluate_key.keySequence().toString(),
            auto_evaluate_expressions=self._auto_evaluate.isChecked(),
            trig_units=self._trig_units.currentData(),
            theme=self._theme.currentData(),
            shortcuts=shortcuts,
        )

    def result_home_page(self) -> str | None:
        """Selected home page id, or None if nothing changed (or no notebook)."""
        if self._home_combo is None:
            return None
        chosen = self._home_combo.currentData() or ""
        return chosen if chosen != self._home_initial else None

    def _reset_all(self) -> None:
        defaults = Settings.defaults()
        index = self._theme.findData(defaults.theme)
        if index >= 0:
            self._theme.setCurrentIndex(index)
        index = self._link_follow.findData(defaults.link_follow)
        if index >= 0:
            self._link_follow.setCurrentIndex(index)
        self._link_color.set_color(defaults.link_color)
        self._highlight_color.set_color(defaults.highlight_color)
        self._font_size.setValue(defaults.default_font_size)
        self._autosave.setValue(defaults.autosave_delay_ms)
        self._new_page_seed.setChecked(defaults.new_page_seed)
        self._new_page_template.setPlainText(defaults.new_page_template)
        self._auto_link.setChecked(defaults.auto_link)
        self._variable_sigil.setText(defaults.variable_sigil)
        self._evaluate_key.setKeySequence(QKeySequence(defaults.expr_evaluate_key))
        self._auto_evaluate.setChecked(defaults.auto_evaluate_expressions)
        index = self._trig_units.findData(defaults.trig_units)
        if index >= 0:
            self._trig_units.setCurrentIndex(index)
        self._reset_shortcuts()

    def _reset_shortcuts(self) -> None:
        registry = {aid: default for aid, default, _ in self._shortcut_registry}
        for action_id, edit in self._kse.items():
            edit.setKeySequence(QKeySequence(registry.get(action_id, "")))
