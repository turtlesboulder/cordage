"""Application light/dark theming.

Qt's native styles largely ignore ``QPalette`` for backgrounds, so a dark
palette wouldn't actually paint dark. The app instead sets the **Fusion**
style once and drives every surface from a ``QPalette`` (Fusion honours it
fully), which themes menus, toolbars, the tree, tabs, scrollbars, dialogs, and
the editor chrome uniformly. Light mode is Fusion + a light palette — close to
the native look, not pixel-identical.

The editor's accent colors (link / computed-reference / search highlight) are
not palette roles, so they're provided here per theme via :func:`editor_colors`
and read by the editor (a user override in Settings still wins for link and
highlight).
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

THEMES = ("dark", "light")
DEFAULT_THEME = "dark"


@dataclass(frozen=True)
class EditorColors:
    """Editor accent colors that aren't covered by the palette."""
    link: str
    expression: str
    highlight: str


_EDITOR_COLORS = {
    # Dark: a lighter green for computed references (the light-mode #2e7d32 is
    # unreadable on a dark page) and an amber search highlight that reads with
    # light text on top.
    "dark": EditorColors(link="#4ea1ff", expression="#81c784", highlight="#6b5d1f"),
    "light": EditorColors(link="#2a6dd6", expression="#2e7d32", highlight="#fff176"),
}

# QPalette role values per theme. What each role paints under Fusion:
#   Window / WindowText     window chrome (toolbars, status bar, dialog bodies)
#                           and its text (labels, dialog prose)
#   Base / AlternateBase    content backgrounds (editor page, file tree, input
#                           fields); AlternateBase is the zebra-stripe row color
#                           in views that enable it
#   Text / PlaceholderText  text on Base surfaces (editor, tree) / grey hint
#                           text in empty inputs
#   Button / ButtonText     button + toolbar-item face and label
#   Highlight / HighlightedText  selected item background/text in views and
#                           inputs (search highlights are separate — the editor
#                           paints those via EditorColors)
#   BrightText              contrast text on dark/colored fills (rarely hit)
#   ToolTipBase/ToolTipText tooltip fill/text
#   Link                    default anchor color (the editor overrides links
#                           with EditorColors/Settings)
#   _disabled               not a Qt role — applied to the Disabled color group
#                           for text roles in palette() below
# Surfaces the palette can't reach (hover states, tab chrome, input-field
# contrast) are handled by the QSS stylesheet further down.
_PALETTES = {
    "dark": {
        "Window": "#252625", "WindowText": "#cacaca",
        "Base": "#1e1e1e", "AlternateBase": "#2d2d2d",
        "Text": "#d8d8d8", "PlaceholderText": "#9a9a9a",
        "Button": "#333333", "ButtonText": "#cacaca",
        "BrightText": "#ff6b68",
        "Highlight": "#2f5fb0", "HighlightedText": "#ffffff",
        "ToolTipBase": "#2d2d30", "ToolTipText": "#e6e6e6",
        "Link": "#4ea1ff",
        "_disabled": "#6a6a6a",
    },
    "light": {
        "Window": "#f0f0f0", "WindowText": "#1a1a1a",
        "Base": "#ffffff", "AlternateBase": "#f5f5f5",
        "Text": "#1a1a1a", "PlaceholderText": "#6a6a6a",
        "Button": "#f0f0f0", "ButtonText": "#1a1a1a",
        "BrightText": "#d00000",
        "Highlight": "#3874d8", "HighlightedText": "#ffffff",
        "ToolTipBase": "#ffffdc", "ToolTipText": "#1a1a1a",
        "Link": "#2a6dd6",
        "_disabled": "#a0a0a0",
    },
}
# Native title bars (main window + dialogs) are not palette-driven: Qt themes
# them itself from the color-scheme hint set in apply() below.

_active = DEFAULT_THEME


def normalize(theme: str) -> str:
    return theme if theme in THEMES else DEFAULT_THEME


def active() -> str:
    return _active


def editor_colors(theme: str) -> EditorColors:
    return _EDITOR_COLORS[normalize(theme)]


def palette(theme: str) -> QPalette:
    spec = _PALETTES[normalize(theme)]
    pal = QPalette()
    disabled = QColor(spec["_disabled"])
    for name, value in spec.items():
        if name == "_disabled":
            continue
        role = getattr(QPalette.ColorRole, name)
        pal.setColor(role, QColor(value))
    # Dim the obvious text/button roles in the Disabled group so disabled
    # actions read as disabled in both themes.
    for role_name in ("WindowText", "Text", "ButtonText"):
        pal.setColor(QPalette.ColorGroup.Disabled,
                     getattr(QPalette.ColorRole, role_name), disabled)
    return pal


# ---------------------------------------------------------------------------
# QSS color tokens, per theme — feed _QSS_TEMPLATE below. Tweak a value here to
# recolor that token everywhere. (Window/text/selection that the palette drives
# live in _PALETTES above, not here.)
#   base/text        page bg / default text      hover       row hover (tree/list)
#   menu_hover       menu bar + dropdown hover    sel/sel_text selected row bg / text
#   input_bg         combo/spin/line-edit field   pane        tab pane + tab borders
#   tab_bg/tab_sel   unselected / selected tab    border      status-bar + splitter line
#   sep              soft divider above toolbars
# ---------------------------------------------------------------------------
_QSS_COLORS = {
    "dark": {
        "base": "#1e1e1e", "text": "#e6e6e6", "hover": "#3a3a3d",
        "menu_hover": "#4a4a52", "sel": "#2f5fb0", "sel_text": "#ffffff",
        "border": "#3f3f43", "pane": "#3f3f43", "input_bg": "#2b2b2e",
        "tab_bg": "#2a2a2c", "tab_sel": "#1e1e1e", "sep": "#303033",
    },
    "light": {
        "base": "#ffffff", "text": "#1a1a1a", "hover": "#e6ecf5",
        "menu_hover": "#d4ddee", "sel": "#3874d8", "sel_text": "#ffffff",
        "border": "#c4c4c4", "pane": "#c4c4c4", "input_bg": "#ffffff",
        "tab_bg": "#e4e4e6", "tab_sel": "#ffffff", "sep": "#dcdcdc",
    },
}

# App-wide stylesheet. Each block is one widget area — edit freely; the {token}
# placeholders are filled from _QSS_COLORS for the active theme.
_QSS_TEMPLATE = """
/* --- Menu bar (File/Edit/...) + dropdown menus: spacing + clear hover --- */
QMenuBar {{ padding: 2px 6px; }}
QMenuBar::item {{ padding: 5px 6px; margin: 0px 0px; background: transparent;
                  border-radius: 0px; }}
QMenuBar::item:selected, QMenuBar::item:pressed {{ background: {menu_hover}; }}
QMenu::item {{ padding: 5px 26px 5px 20px; }}
QMenu::item:selected {{ background: {menu_hover}; }}

/* --- Toolbars (ribbon + main): drop Fusion's harsh frame; put a soft divider
   on TOP of each toolbar only, so there's no line below the last one (i.e.
   none above the tabs). For a fully flat look, set `border: none;`. --- */
QToolBar {{ border: none; border-top: 1px solid {sep};
            padding-left: 4px; spacing: 3px; }}

/* --- Tree / list rows: padding + a hover highlight everywhere --- */
QTreeView::item {{ padding-top: 3px; padding-bottom: 3px; }}
QListView::item, QListWidget::item {{ padding: 4px 4px; }}
QTreeView::item:hover, QListView::item:hover, QListWidget::item:hover,
QTableView::item:hover {{ background: {hover}; }}
QTreeView::item:selected, QListView::item:selected, QListWidget::item:selected,
QTableView::item:selected {{ background: {sel}; color: {sel_text}; }}

/* --- Input fields: readable field bg/text (covers the font-size combo and
   its embedded line edit). --- */
QComboBox, QSpinBox, QAbstractSpinBox, QLineEdit, QComboBox QLineEdit {{
    background: {input_bg}; color: {text}; }}


QTabWidget::pane {{ border: none; }} /* set e.g. `border-top: 1px solid {pane};` if you want a divider under the tabs */
QTabBar {{ background: transparent; }} /* --- The area behind the tabs. --- */
QTabBar::tab {{ background: {tab_bg}; color: {text}; /* --- The actual tabs. --- */
                border: 1px solid {pane}; border-bottom: none;
                padding: 5px 12px; margin-right: 2px;
                border-top-left-radius: 4px; border-top-right-radius: 4px; }}
QTabBar::tab:selected {{ background: {tab_sel}; }}
QTabBar::tab:hover {{ background: {hover}; }}

/* --- Separators between major containers. --- */
QStatusBar {{ border-top: 1px solid {border}; }}
QSplitter::handle {{ background: {border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
"""


def stylesheet(theme: str) -> str:
    """App-wide QSS for what the palette can't express: hover feedback on the
    tree/lists/menus, toolbar/menu spacing, themed tabs + inputs, and visible
    separators between containers (tab pane, status bar, splitter)."""
    return _QSS_TEMPLATE.format(**_QSS_COLORS[normalize(theme)])


_CHART_COLORS = {
    "dark": {"bg": "#1e1e1e", "fg": "#e6e6e6", "grid": "#3f3f43"},
    "light": {"bg": "#ffffff", "fg": "#1a1a1a", "grid": "#c4c4c4"},
}


def chart_colors(theme: str) -> dict:
    """Background / foreground / grid colors for matplotlib charts so they match
    the page instead of being a white card on a dark page."""
    return dict(_CHART_COLORS[normalize(theme)])


def apply(app, theme: str) -> str:
    """Apply ``theme`` to the whole application. Returns the normalized name.

    The native window title bars (main window *and* every dialog) are themed
    by Qt itself via the color-scheme hint. Order matters: the hint must be set
    BEFORE the palette, or Qt regenerates a standard palette for the new scheme
    over the custom one. Qt has to own the title bar — painting it directly
    (e.g. through DWM) gets reset every time a window is activated."""
    global _active
    name = normalize(theme)
    app.setStyle("Fusion")
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8+
        hints.setColorScheme(
            Qt.ColorScheme.Dark if name == "dark" else Qt.ColorScheme.Light)
    app.setPalette(palette(name))
    app.setStyleSheet(stylesheet(name))
    _active = name
    return name


__all__ = ["THEMES", "DEFAULT_THEME", "EditorColors", "editor_colors",
           "palette", "stylesheet", "apply", "active", "normalize",
           "chart_colors"]
