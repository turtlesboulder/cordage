"""The formatting ribbon: the toolbar above the splitter that drives font
size, bold/italic/underline/strikethrough, text color and highlight color
on the active page editor.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QAction, QColor, QFont, QIcon, QKeySequence, QPixmap, QTextCharFormat,
)
from PySide6.QtWidgets import QColorDialog, QComboBox, QLabel, QToolBar

from gui.tabs import PROP_USER_FG, PROP_USER_UL

if TYPE_CHECKING:
    from gui.tabs import PageEditor

FONT_SIZES = [8, 9, 10, 11, 12, 14, 16, 18, 20, 22, 24, 28, 32, 36, 48, 72]
DEFAULT_TEXT_COLOR = QColor("#000000")
DEFAULT_HIGHLIGHT = QColor("#fff59d")


def _swatch(color: QColor) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(color)
    return QIcon(pm)


class FormattingBar(QToolBar):
    """Lives on the QMainWindow as a top toolbar; attach(editor) on tab change."""

    def __init__(self, parent=None) -> None:
        super().__init__("Format", parent)
        self.setMovable(False)
        self._editor: "PageEditor | None" = None
        # _sync sets the toggle states programmatically; _suspend keeps those
        # setChecked calls from firing the apply slots back at the editor.
        self._suspend = False
        self._last_text_color = QColor(DEFAULT_TEXT_COLOR)
        self._last_highlight = QColor(DEFAULT_HIGHLIGHT)

        self.addWidget(QLabel(" Size: "))
        self._size = QComboBox(self)
        self._size.setEditable(True)
        self._size.setFixedWidth(64)
        for s in FONT_SIZES:
            self._size.addItem(str(s))
        self._size.setCurrentText("")
        self.addWidget(self._size)
        self._size.activated.connect(self._size_chosen)
        self._size.lineEdit().returnPressed.connect(self._size_chosen)

        self.addSeparator()
        self._bold = self._toggle("B", "Bold (Ctrl+B)", self._apply_bold,
                                  QKeySequence.StandardKey.Bold)
        bold_font = QFont(); bold_font.setBold(True)
        self._bold.setFont(bold_font)

        self._italic = self._toggle("I", "Italic (Ctrl+I)", self._apply_italic,
                                    QKeySequence.StandardKey.Italic)
        italic_font = QFont(); italic_font.setItalic(True)
        self._italic.setFont(italic_font)

        self._underline = self._toggle(
            "U", "Underline (Ctrl+U)", self._apply_underline,
            QKeySequence.StandardKey.Underline,
        )
        underline_font = QFont(); underline_font.setUnderline(True)
        self._underline.setFont(underline_font)

        self._strike = self._toggle(
            "S", "Strikethrough (Ctrl+Shift+X)", self._apply_strike,
            "Ctrl+Shift+X",
        )
        strike_font = QFont(); strike_font.setStrikeOut(True)
        self._strike.setFont(strike_font)

        self.addSeparator()
        self._text_color_action = QAction(
            _swatch(self._last_text_color), "Text Color", self
        )
        self._text_color_action.triggered.connect(self._pick_text_color)
        self.addAction(self._text_color_action)

        self._hl_color_action = QAction(
            _swatch(self._last_highlight), "Highlight", self
        )
        self._hl_color_action.triggered.connect(self._pick_highlight)
        self.addAction(self._hl_color_action)

        self.addSeparator()
        self._clear_action = QAction("Clear", self)
        self._clear_action.setToolTip("Clear Formatting (Ctrl+\\)")
        self._clear_action.setShortcut("Ctrl+\\")
        self._clear_action.triggered.connect(self._clear_formatting)
        self.addAction(self._clear_action)

        self.setEnabled(False)

    def shortcut_actions(self) -> list[tuple[str, "QAction", str, str]]:
        """Actions on the ribbon that can be rebound by the user.

        Returns [(action_id, action, default_shortcut, label), ...].
        """
        return [
            ("format.bold", self._bold, "Ctrl+B", "Bold"),
            ("format.italic", self._italic, "Ctrl+I", "Italic"),
            ("format.underline", self._underline, "Ctrl+U", "Underline"),
            ("format.strikethrough", self._strike, "Ctrl+Shift+X",
             "Strikethrough"),
            ("format.clear", self._clear_action, "Ctrl+\\",
             "Clear Formatting"),
        ]

    def _toggle(self, text: str, tooltip: str, slot,
                shortcut=None) -> QAction:
        action = QAction(text, self)
        action.setToolTip(tooltip)
        action.setCheckable(True)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.toggled.connect(slot)
        self.addAction(action)
        return action

    # ---- attach / sync ------------------------------------------------

    def attach(self, editor: "PageEditor | None") -> None:
        if self._editor is not None:
            try:
                self._editor.currentCharFormatChanged.disconnect(self._sync)
            except (TypeError, RuntimeError):
                pass
        self._editor = editor
        if editor is None:
            self.setEnabled(False)
            self._suspend = True
            for action in (self._bold, self._italic, self._underline, self._strike):
                action.setChecked(False)
            self._size.setCurrentText("")
            self._suspend = False
            return
        self.setEnabled(True)
        editor.currentCharFormatChanged.connect(self._sync)
        self._sync(editor.currentCharFormat())

    def _sync(self, fmt: QTextCharFormat) -> None:
        self._suspend = True
        try:
            self._bold.setChecked(fmt.fontWeight() == QFont.Weight.Bold)
            self._italic.setChecked(fmt.fontItalic())
            self._underline.setChecked(fmt.fontUnderline())
            self._strike.setChecked(fmt.fontStrikeOut())
            size = fmt.fontPointSize()
            if size <= 0 and self._editor is not None:
                size = self._editor.font().pointSize()
            self._size.setCurrentText(str(int(size)) if size > 0 else "")
        finally:
            self._suspend = False

    # ---- apply --------------------------------------------------------

    def _merge(self, fmt: QTextCharFormat) -> None:
        if self._suspend or self._editor is None:
            return
        cursor = self._editor.textCursor()
        if cursor.hasSelection():
            cursor.mergeCharFormat(fmt)
            self._editor.schedule_save()
            return
        if self._editor.has_match_scope():
            # A match scope is active (the find bar's "Select Matches"):
            # apply the format to every match instead of nothing.
            self._editor.apply_format_to_scope(fmt)
            return
        # No selection: tag the cursor's current format so the next
        # characters the user types inherit the choice.
        self._editor.setCurrentCharFormat(fmt)
        self._editor.schedule_save()

    def _apply_bold(self, on: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)
        self._merge(fmt)

    def _apply_italic(self, on: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontItalic(on)
        self._merge(fmt)

    def _apply_underline(self, on: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontUnderline(on)
        # PROP_USER_UL marks this as an explicit user choice so link styling
        # doesn't overwrite it on the next autolink pass (PROP_USER_FG below
        # does the same for text color).
        fmt.setProperty(PROP_USER_UL, True)
        self._merge(fmt)

    def _apply_strike(self, on: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontStrikeOut(on)
        self._merge(fmt)

    def _size_chosen(self, *_args) -> None:
        if self._suspend or self._editor is None:
            return
        try:
            size = float(self._size.currentText())
        except ValueError:
            return
        if size <= 0:
            return
        fmt = QTextCharFormat()
        fmt.setFontPointSize(size)
        self._merge(fmt)

    def _pick_text_color(self) -> None:
        if self._editor is None:
            return
        color = QColorDialog.getColor(self._last_text_color, self, "Text Color")
        if not color.isValid():
            return
        self._last_text_color = color
        self._text_color_action.setIcon(_swatch(color))
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        fmt.setProperty(PROP_USER_FG, True)
        self._merge(fmt)

    def _pick_highlight(self) -> None:
        if self._editor is None:
            return
        color = QColorDialog.getColor(self._last_highlight, self, "Highlight")
        if not color.isValid():
            return
        self._last_highlight = color
        self._hl_color_action.setIcon(_swatch(color))
        fmt = QTextCharFormat()
        fmt.setBackground(color)
        self._merge(fmt)

    def _clear_formatting(self) -> None:
        if self._editor is None:
            return
        self._editor.clear_formatting()
