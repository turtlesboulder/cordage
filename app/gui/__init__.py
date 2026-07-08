"""The gui package: assembles the Cordage main window.

Layout follows the original sketch (test.ui): a horizontal splitter with the
notebook folder tree on the left and the open pages as tabs on the right,
plus a toolbar, a menu bar, and a status bar.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QUrl
from PySide6.QtGui import (
    QAction, QCursor, QDesktopServices, QKeySequence, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gui import theme
from gui.bookmarks import BookmarkPanel
from gui.directory import NotebookTree
from gui.find import FindBar, NotebookFindDialog
from gui.formatting import FormattingBar
from gui.graph import GraphDialog
from gui.index import PageDirectoryDialog
from gui.insert import (
    ChartDialog, ExportSiteDialog, InsertTableDialog, InsertVariableDialog,
    RandomDialog, RecentNotebooksDialog,
)
from gui.navigate import GoToPageDialog
from gui.preferences import PreferencesDialog
from gui.tabs import PageTabs
from gui.tools import LinkReportDialog, WordCountDialog, count_words
from notebookmodel import Notebook
from page import FormatSpan, PageDocument
from settings import Settings

__all__ = ["MainWindow"]

_LAST_NOTEBOOK_KEY = "last_notebook"
_RECENT_NOTEBOOKS_KEY = "recent_notebooks"
_RECENT_NOTEBOOKS_MAX = 10


def _valid_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name


class MainWindow(QMainWindow):
    def __init__(self, restore_last: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("Cordage")
        self._restore_last = restore_last

        self.notebook: Notebook | None = None
        self._history: list[Path] = []
        self._history_pos: int = -1
        self._navigating: bool = False
        self._preview_server = None        # local website-preview HTTP server
        self._last_export_dir: str | None = None
        self._graph_dialog: GraphDialog | None = None

        self.settings = Settings.load()
        # Apply the theme to the whole application before building chrome so
        # the first paint is themed (dark by default).
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, self.settings.theme)

        # Action registry for rebindable shortcuts.
        self._actions: dict[str, QAction] = {}
        self._action_defaults: dict[str, str] = {}
        self._action_labels: dict[str, str] = {}

        self.tree = NotebookTree(self)
        self.tabs = PageTabs(self)
        self.tabs.apply_settings(self.settings)
        self.tree.pageActivated.connect(self._open_path)
        self.tree.newPageRequested.connect(self._new_page_in)
        self.tree.newFolderRequested.connect(self._new_folder_in)
        self.tree.renameRequested.connect(self._rename)
        self.tree.deleteRequested.connect(self._delete)
        self.tabs.statusMessage.connect(self._show_status)
        self.tabs.currentPageChanged.connect(self._on_current_page)

        splitter = QSplitter(self)
        splitter.addWidget(self.tree)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([240, 760])

        # Bookmark side panel, docked right of the splitter. Hidden by
        # default; the 🔖 toggle at the far right of the main toolbar
        # (built in _build_toolbar) shows and hides it.
        self.bookmark_panel = BookmarkPanel(self)
        self.bookmark_panel.pageRequested.connect(self._open_bookmark)

        # The find bar lives below the splitter (two rows, hidden by default).
        self.find_bar = FindBar(self)
        central = QWidget(self)
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        row = QWidget(central)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        row_layout.addWidget(splitter, 1)
        row_layout.addWidget(self.bookmark_panel)
        central_layout.addWidget(row, 1)
        central_layout.addWidget(self.find_bar)
        self.setCentralWidget(central)

        self.statusBar().showMessage("No notebook open")
        self._build_menus()
        # Formatting ribbon on its own row above the New Page / Save toolbar.
        self.format_bar = FormattingBar(self)
        self.addToolBar(self.format_bar)
        self.addToolBarBreak()
        self._build_toolbar()
        # Register the ribbon's actions so they show up in the Shortcuts
        # preference and respect user overrides.
        for action_id, action, default, label in self.format_bar.shortcut_actions():
            self._register_action(action_id, action, default, label)
        self._apply_shortcuts()
        self.resize(1000, 700)

        # Dev style inspector: hover any widget and press Ctrl+Alt+I to print its
        # class chain / objectName / QSS selectors / parents to the console — for
        # figuring out how to target it in gui/theme.py.
        self._inspect_shortcut = QShortcut(QKeySequence("Ctrl+Alt+I"), self)
        self._inspect_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._inspect_shortcut.activated.connect(self._inspect_at_cursor)

        if self._restore_last:
            self._restore_last_notebook()

    @staticmethod
    def _inspect_at_cursor() -> None:
        """Print the widget under the cursor and how QSS can target it."""
        widget = QApplication.widgetAt(QCursor.pos())
        if widget is None:
            print("[inspect] no widget under cursor")
            return
        mo, chain = widget.metaObject(), []
        while mo:
            chain.append(mo.className())
            mo = mo.superClass()
        print(f"\n[inspect] {chain[0]}  objectName={widget.objectName()!r}")
        print("  QSS class selectors (most specific first):", "  ".join(chain))
        if widget.objectName():
            print("  precise selector:", f"{chain[0]}#{widget.objectName()}")
        props = [bytes(p).decode() for p in widget.dynamicPropertyNames()]
        if props:
            print("  dynamic properties (-> [prop=...]):", props)
        parents, parent = [], widget.parentWidget()
        while parent is not None:
            parents.append(parent.metaObject().className())
            parent = parent.parentWidget()
        print("  parents (-> ancestor selectors):", " < ".join(parents) or "(none)")
        pal = widget.palette()
        print("  palette Base/Text/Window:",
              pal.base().color().name(), pal.text().color().name(),
              pal.window().color().name())

    # ---- chrome -------------------------------------------------------

    def _build_menus(self) -> None:
        # Every action goes through _add with a stable action_id so the
        # Shortcuts preference can list it and apply user overrides.
        # Actions that need a notebook/page start disabled and are enabled
        # by _set_notebook / _on_current_page.
        bar = self.menuBar()

        file_menu = bar.addMenu("&File")
        self._add(file_menu, "file.new_notebook", "&New Notebook...",
                  self.new_notebook, "Ctrl+Shift+N")
        self._add(file_menu, "file.open_notebook", "Open &Notebook...",
                  self.open_notebook, "Ctrl+Shift+O")
        file_menu.addSeparator()
        self.new_page_action = self._add(
            file_menu, "file.new_page", "New &Page...", self.new_page,
            QKeySequence.StandardKey.New,
        )
        self.open_page_action = self._add(
            file_menu, "file.open_page", "&Open Page...", self.open_page,
            QKeySequence.StandardKey.Open,
        )
        self.new_page_action.setEnabled(False)
        self.open_page_action.setEnabled(False)
        file_menu.addSeparator()
        self.new_folder_action = self._add(
            file_menu, "file.new_folder", "New &Folder...",
            self._new_folder_active,
        )
        self.rename_page_action = self._add(
            file_menu, "file.rename_page", "&Rename Page...",
            self._rename_active,
        )
        self.delete_page_action = self._add(
            file_menu, "file.delete_page", "&Delete Page",
            self._delete_active,
        )
        for action in (self.new_folder_action, self.rename_page_action,
                       self.delete_page_action):
            action.setEnabled(False)
        file_menu.addSeparator()
        self._add(file_menu, "file.save", "&Save", self._save_current,
                  QKeySequence.StandardKey.Save)
        file_menu.addSeparator()
        self.export_site_action = self._add(
            file_menu, "file.export_site", "Export to &Website...",
            self.export_website,
        )
        self.preview_site_action = self._add(
            file_menu, "file.preview_site", "Preview &Website",
            self.preview_website,
        )
        self.export_site_action.setEnabled(False)
        self.preview_site_action.setEnabled(False)
        file_menu.addSeparator()
        self.open_in_explorer_action = self._add(
            file_menu, "file.open_in_explorer",
            "Open Notebook in File &Explorer", self.open_in_explorer,
        )
        self.open_in_explorer_action.setEnabled(False)
        file_menu.addSeparator()
        self._add(file_menu, "file.quit", "&Quit", self.close,
                  QKeySequence.StandardKey.Quit)

        edit_menu = bar.addMenu("&Edit")
        self._add(edit_menu, "edit.undo", "&Undo",
                  lambda: self._on_editor("undo"),
                  QKeySequence.StandardKey.Undo)
        self._add(edit_menu, "edit.redo", "&Redo",
                  lambda: self._on_editor("redo"),
                  QKeySequence.StandardKey.Redo)
        edit_menu.addSeparator()
        self._add(edit_menu, "edit.cut", "Cu&t",
                  lambda: self._on_editor("cut"),
                  QKeySequence.StandardKey.Cut)
        self._add(edit_menu, "edit.copy", "&Copy",
                  lambda: self._on_editor("copy"),
                  QKeySequence.StandardKey.Copy)
        self._add(edit_menu, "edit.paste", "&Paste",
                  lambda: self._on_editor("paste"),
                  QKeySequence.StandardKey.Paste)
        self._add(edit_menu, "edit.select_all", "Select &All",
                  lambda: self._on_editor("selectAll"),
                  QKeySequence.StandardKey.SelectAll)
        edit_menu.addSeparator()
        self._add(edit_menu, "edit.preferences", "&Preferences...",
                  self.open_preferences,
                  QKeySequence.StandardKey.Preferences)

        insert_menu = bar.addMenu("&Insert")
        self._add(insert_menu, "insert.link", "&Link...", self.insert_link,
                  "Ctrl+K")
        self._add(insert_menu, "insert.table", "&Table...",
                  self.insert_table, "Ctrl+Shift+T")
        self._add(insert_menu, "insert.checklist", "&Checklist",
                  self.insert_checklist, "Ctrl+Shift+L")
        self._add(insert_menu, "insert.chart", "C&hart...",
                  self.insert_chart, "Ctrl+Shift+G")
        self._add(insert_menu, "insert.calendar", "Ca&lendar",
                  self.insert_calendar, "Ctrl+Shift+E")
        self._add(insert_menu, "insert.random", "Ran&dom Tool...",
                  self.insert_random, "Ctrl+Shift+D")
        self._add(insert_menu, "insert.image", "&Image...",
                  self.insert_image, "Ctrl+Shift+I")
        self._add(insert_menu, "insert.video", "&Video...",
                  self.insert_video)
        self._add(insert_menu, "insert.music", "&Music...",
                  self.insert_music)
        self._add(insert_menu, "insert.variable", "External &Variable...",
                  self.insert_variable, "Ctrl+Shift+V")
        tools_menu = bar.addMenu("&Tools")
        self._add(tools_menu, "tools.page_directory", "Page &Directory...",
                  self.open_page_directory, "Ctrl+P")
        self._add(tools_menu, "tools.word_count", "&Word Count...",
                  self.open_word_count, "Ctrl+Shift+W")
        self._add(tools_menu, "tools.prune_attachments",
                  "Remove &Unused Attachments", self.prune_attachments)
        self._add(tools_menu, "tools.remove_dead_links",
                  "Remove &Dead Links", self.remove_dead_links)
        tools_menu.addSeparator()
        self._add(tools_menu, "tools.print_page", "&Print Page...",
                  self.print_page)
        self._add(tools_menu, "tools.export_pdf", "Export Page to P&DF...",
                  self.export_pdf)
        tools_menu.addSeparator()
        self._add(tools_menu, "tools.find", "&Find...", self.show_find,
                  QKeySequence.StandardKey.Find)
        self._add(tools_menu, "tools.replace", "Find && &Replace...",
                  self.show_replace, QKeySequence.StandardKey.Replace)
        self._add(tools_menu, "tools.find_in_notebook", "Find in &Notebook...",
                  self.find_in_notebook, "Ctrl+Shift+F")
        tools_menu.addSeparator()
        self.incoming_links_action = self._add(
            tools_menu, "tools.incoming_links", "&Incoming Links",
            self.show_incoming_links, "Ctrl+Alt+I",
        )
        self.outgoing_links_action = self._add(
            tools_menu, "tools.outgoing_links", "&Outgoing Links",
            self.show_outgoing_links, "Ctrl+Alt+O",
        )
        self.incoming_links_action.setEnabled(False)
        self.outgoing_links_action.setEnabled(False)
        self._add(tools_menu, "tools.notebook_graph", "Notebook &Graph...",
                  self.show_notebook_graph)
        nav_menu = bar.addMenu("&Navigate")
        self.back_action = self._add(nav_menu, "navigate.back", "&Back",
                                     self.back, "Alt+Left")
        self.forward_action = self._add(nav_menu, "navigate.forward",
                                        "&Forward", self.forward, "Alt+Right")
        nav_menu.addSeparator()
        self._add(nav_menu, "navigate.go_to_page", "&Go to Page...",
                  self.go_to_page, "Ctrl+G")
        self.home_action = self._add(nav_menu, "navigate.home", "&Home",
                                     self.go_home, "Alt+Home")
        self.home_action.setEnabled(False)
        help_menu = bar.addMenu("&Help")
        self._add(help_menu, "help.user_guide", "&User Guide",
                  self.open_user_guide, "F1")
        self.back_action.setEnabled(False)
        self.forward_action.setEnabled(False)

    def _build_toolbar(self) -> None:
        toolbar = self.addToolBar("Main")
        toolbar.setMovable(False)
        back_btn = QAction("◀", self)
        back_btn.setToolTip("Back (Alt+Left)")
        back_btn.triggered.connect(self.back)
        toolbar.addAction(back_btn)
        forward_btn = QAction("▶", self)
        forward_btn.setToolTip("Forward (Alt+Right)")
        forward_btn.triggered.connect(self.forward)
        toolbar.addAction(forward_btn)
        home_btn = QAction("⌂", self)
        home_btn.setToolTip("Home (Alt+Home)")
        home_btn.triggered.connect(self.go_home)
        toolbar.addAction(home_btn)
        self._back_tb = back_btn
        self._forward_tb = forward_btn
        self._home_tb = home_btn
        self._back_tb.setEnabled(False)
        self._forward_tb.setEnabled(False)
        self._home_tb.setEnabled(False)
        # The nav glyphs are small click targets — enlarge their tool buttons.
        for action in (back_btn, forward_btn, home_btn):
            button = toolbar.widgetForAction(action)
            if button is not None:
                button.setMinimumSize(36, 30)
                font = button.font()
                font.setPointSize(max(font.pointSize() + 4, 14))
                button.setFont(font)
        toolbar.addSeparator()
        new_page = QAction("New Page", self)
        new_page.triggered.connect(self.new_page)
        toolbar.addAction(new_page)
        save = QAction("Save", self)
        save.triggered.connect(self._save_current)
        toolbar.addAction(save)
        toolbar.addSeparator()
        prefs = QAction("Preferences", self)
        prefs.setToolTip("Preferences (Ctrl+,)")
        prefs.triggered.connect(self.open_preferences)
        toolbar.addAction(prefs)
        # Push the Bookmarks toggle to the far right of the toolbar.
        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        self.bookmark_action = QAction("🔖", self)
        self.bookmark_action.setCheckable(True)
        self.bookmark_action.setToolTip("Bookmarks")
        self.bookmark_action.toggled.connect(self.bookmark_panel.set_open)
        toolbar.addAction(self.bookmark_action)
        button = toolbar.widgetForAction(self.bookmark_action)
        if button is not None:
            button.setMinimumSize(36, 30)

    def _add(self, menu, action_id, text, slot, shortcut=None) -> QAction:
        """Add a menu action and register it (by ``action_id``) for the
        Shortcuts preference. The given shortcut is the factory default;
        _apply_shortcuts overlays any user override from Settings."""
        action = QAction(text, self)
        action.triggered.connect(slot)
        default_str = ""
        if shortcut is not None:
            seq = QKeySequence(shortcut)
            action.setShortcut(seq)
            default_str = seq.toString()
        if action_id:
            label = text.replace("&", "").replace("...", "").strip()
            self._register_action(action_id, action, default_str, label)
        menu.addAction(action)
        return action

    def _register_action(self, action_id: str, action: QAction,
                         default: str, label: str) -> None:
        action.setObjectName(action_id)
        self._actions[action_id] = action
        self._action_defaults[action_id] = default
        self._action_labels[action_id] = label

    def _apply_shortcuts(self) -> None:
        for action_id, action in self._actions.items():
            override = self.settings.shortcuts.get(action_id)
            if override is not None:
                action.setShortcut(QKeySequence(override))
            else:
                default = self._action_defaults.get(action_id, "")
                action.setShortcut(QKeySequence(default))

    def _shortcut_registry(self) -> list[tuple[str, str, str]]:
        return [(aid, self._action_defaults[aid], self._action_labels[aid])
                for aid in self._actions]

    # ---- helpers ------------------------------------------------------

    def _on_editor(self, method: str) -> None:
        editor = self.tabs.current_editor()
        if editor is not None:
            getattr(editor, method)()

    def _save_current(self) -> None:
        editor = self.tabs.current_editor()
        if editor is not None:
            editor.save()

    def _active_page_path(self) -> Path | None:
        editor = self.tabs.current_editor()
        return editor.page.path if editor is not None else None

    def _new_folder_active(self) -> None:
        path = self._active_page_path()
        if path is not None:
            self._new_folder_in(path.parent)

    def _rename_active(self) -> None:
        path = self._active_page_path()
        if path is not None:
            self._rename(path)

    def _delete_active(self) -> None:
        path = self._active_page_path()
        if path is not None:
            self._delete(path)

    def _on_current_page(self, path) -> None:
        self.tree.select_path(path)
        enabled = path is not None
        for action in (self.new_folder_action, self.rename_page_action,
                       self.delete_page_action, self.incoming_links_action,
                       self.outgoing_links_action):
            action.setEnabled(enabled)
        self.format_bar.attach(self.tabs.current_editor())
        self.find_bar.attach(self.tabs.current_editor())
        rel = None
        if path is not None and self.notebook is not None:
            try:
                rel = self.notebook.rel_id(Path(path))
            except ValueError:
                pass
        self.bookmark_panel.set_current(rel)
        if self._graph_dialog is not None:
            self._graph_dialog.set_current(rel)
        if path is not None and not self._navigating:
            self._record_visit(Path(path))
        self._update_history_actions()

    def _record_visit(self, path: Path) -> None:
        # Browser-style history: visiting a page while positioned mid-history
        # discards the forward entries.
        if (self._history_pos >= 0
                and self._history[self._history_pos] == path):
            return
        self._history = self._history[: self._history_pos + 1]
        self._history.append(path)
        self._history_pos = len(self._history) - 1

    def _update_history_actions(self) -> None:
        can_back = self._history_pos > 0
        can_fwd = self._history_pos < len(self._history) - 1
        self.back_action.setEnabled(can_back)
        self.forward_action.setEnabled(can_fwd)
        self._back_tb.setEnabled(can_back)
        self._forward_tb.setEnabled(can_fwd)

    def back(self) -> None:
        if self._history_pos <= 0 or self.notebook is None:
            return
        self._history_pos -= 1
        self._navigate_to_history()

    def forward(self) -> None:
        if (self._history_pos >= len(self._history) - 1
                or self.notebook is None):
            return
        self._history_pos += 1
        self._navigate_to_history()

    def _navigate_to_history(self) -> None:
        target = self._history[self._history_pos]
        if not target.exists():
            return
        # _navigating suppresses _record_visit: a back/forward jump moves
        # within the history rather than appending to it.
        self._navigating = True
        try:
            self.tabs.open_page(self.notebook.page_at(target))
        finally:
            self._navigating = False
        self._update_history_actions()

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message or (
            self.notebook.name if self.notebook else "No notebook open"
        ))

    def _set_notebook(self, notebook: Notebook, remember: bool = True) -> None:
        self.tabs.set_notebook(notebook)
        self.notebook = notebook
        self._history = []
        self._history_pos = -1
        self.tree.set_notebook(notebook.path)
        self.new_page_action.setEnabled(True)
        self.open_page_action.setEnabled(True)
        self.open_in_explorer_action.setEnabled(True)
        self.export_site_action.setEnabled(True)
        self.setWindowTitle(f"{notebook.name} - Cordage")
        self.statusBar().showMessage(f"Notebook: {notebook.name}")
        if remember:
            QSettings().setValue(_LAST_NOTEBOOK_KEY, str(notebook.path))
            self._remember_recent(str(notebook.path))
        self.bookmark_panel.set_notebook(notebook)
        self._update_home_action()
        self._refresh_graph()

    @staticmethod
    def _recent_notebooks() -> list[str]:
        """The recent-notebook paths, most-recent first."""
        val = QSettings().value(_RECENT_NOTEBOOKS_KEY)
        if not val:
            return []
        if isinstance(val, str):
            return [val]
        return [str(p) for p in val]

    def _remember_recent(self, path: str) -> None:
        norm = str(Path(path))
        recents = [p for p in self._recent_notebooks() if str(Path(p)) != norm]
        recents.insert(0, norm)
        del recents[_RECENT_NOTEBOOKS_MAX:]
        QSettings().setValue(_RECENT_NOTEBOOKS_KEY, recents)

    def _update_home_action(self) -> None:
        target = self._home_page_path()
        enabled = target is not None and target.exists()
        self.home_action.setEnabled(enabled)
        if hasattr(self, "_home_tb"):
            self._home_tb.setEnabled(enabled)

    def _home_page_path(self) -> Path | None:
        if self.notebook is None or not self.notebook.home_page:
            return None
        return self.notebook.page_for_id(self.notebook.home_page).path

    def _restore_last_notebook(self) -> None:
        last = QSettings().value(_LAST_NOTEBOOK_KEY)
        if not last:
            return
        path = Path(str(last))
        if not path.is_dir():
            return
        self._set_notebook(Notebook.open(path))
        self._open_home_page()

    def _open_home_page(self) -> None:
        """Open the current notebook's home page (if any) as a landing tab."""
        target = self._home_page_path()
        if target is not None and target.exists():
            self.tabs.open_page(self.notebook.page_at(target))

    def _open_path(self, path: Path) -> None:
        if self.notebook is not None:
            self.tabs.open_page(self.notebook.page_at(path))

    def _open_bookmark(self, rel: str) -> None:
        if self.notebook is None:
            return
        page = self.notebook.page_for_id(rel)
        if page.exists():
            self.tabs.open_page(page)
        else:
            self._show_status(f"Missing bookmarked page: {rel}")

    def show_find(self) -> None:
        if self.tabs.current_editor() is not None:
            self.find_bar.show_for_find(focus_replace=False)

    def show_replace(self) -> None:
        if self.tabs.current_editor() is not None:
            self.find_bar.show_for_find(focus_replace=True)

    def find_in_notebook(self) -> None:
        if self.notebook is None:
            QMessageBox.information(self, "No notebook",
                                    "Create or open a notebook first.")
            return
        dialog = NotebookFindDialog(self.notebook, self)
        dialog.pageRequested.connect(self._open_search_result)
        dialog.replaced.connect(self._reload_all_tabs)
        dialog.exec()

    def _open_search_result(self, rel: str, query: str,
                            case_sensitive: bool, whole_word: bool) -> None:
        if self.notebook is None:
            return
        self.tabs.open_page(self.notebook.page_for_id(rel))
        editor = self.tabs.current_editor()
        if editor is not None:
            editor.set_highlights(query, case_sensitive=case_sensitive,
                                  whole_word=whole_word)

    def _reload_all_tabs(self) -> None:
        paths = self.tabs.open_paths()
        active = self.tabs.active_path()
        self._reopen(paths, active, lambda p: Path(p))

    def insert_checklist(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        editor.insert_checklist()

    def insert_chart(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        dialog = ChartDialog(parent=self)
        if dialog.exec() and dialog.spec is not None:
            editor.insert_chart(dialog.spec)

    def insert_random(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        dialog = RandomDialog(parent=self)
        if dialog.exec() and dialog.spec is not None:
            editor.insert_random(dialog.spec)

    def insert_calendar(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        editor.insert_calendar()

    def insert_link(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        editor.add_link()

    def insert_variable(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        dialog = InsertVariableDialog(
            self.notebook, editor.page,
            self.settings.variable_sigil, self
        )
        if dialog.exec() and dialog.formula:
            editor.insert_expression(dialog.formula)

    def insert_table(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        dialog = InsertTableDialog(self)
        if dialog.exec():
            editor.insert_table(dialog.rows, dialog.cols, dialog.name)

    def prune_attachments(self) -> None:
        if self.notebook is None:
            return
        # Flush unsaved edits so on-disk pages reflect current references.
        self.tabs.flush_all()
        removed = self.notebook.prune_attachments()
        QMessageBox.information(
            self, "Remove Unused Attachments",
            "No unused attachments found." if removed == 0
            else f"Removed {removed} unused attachment"
                 f"{'s' if removed != 1 else ''}.")

    def remove_dead_links(self) -> None:
        if self.notebook is None:
            return
        # Flush open editors so the on-disk pages reflect current links, run the
        # cleanup, then reload open tabs so they don't re-save the dead links.
        self.tabs.flush_all()
        removed = self.notebook.remove_dead_links()
        self.tabs.reload_all()
        QMessageBox.information(
            self, "Remove Dead Links",
            "No dead links found." if removed == 0
            else f"Removed {removed} dead link{'s' if removed != 1 else ''} "
                 "(link text was kept).")

    def print_page(self) -> None:
        """Send the current page's document to a printer via the system print
        dialog."""
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "Print", "Open a page first.")
            return
        try:
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            QMessageBox.warning(self, "Print", "Printing is unavailable "
                                "(QtPrintSupport is not installed).")
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        dialog.setWindowTitle("Print Page")
        if dialog.exec():
            editor.printable_document(printer).print_(printer)

    def export_pdf(self) -> None:
        """Render the current page's document to a PDF file."""
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "Export to PDF", "Open a page first.")
            return
        try:
            from PySide6.QtPrintSupport import QPrinter
        except ImportError:
            QMessageBox.warning(self, "Export to PDF", "PDF export is "
                                "unavailable (QtPrintSupport is not installed).")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Page to PDF", f"{editor.page.name}.pdf",
            "PDF files (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        editor.printable_document(printer).print_(printer)
        QMessageBox.information(self, "Export to PDF", f"Saved PDF to:\n{path}")

    def insert_image(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Insert Image", "",
            "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp);;All files (*)")
        if path:
            editor.insert_image(path)

    def insert_video(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Insert Video", "",
            "Videos (*.mp4 *.webm *.mov *.avi *.mkv *.m4v);;All files (*)")
        if path:
            editor.insert_video(path)

    def insert_music(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Insert Music", "",
            "Audio (*.mp3 *.wav *.ogg *.flac *.m4a *.aac);;All files (*)")
        if path:
            editor.insert_music(path)

    def open_preferences(self) -> None:
        dialog = PreferencesDialog(self.settings, self._shortcut_registry(),
                                   self, notebook=self.notebook)
        if dialog.exec():
            self.settings = dialog.result_settings()
            self.settings.save()
            # Re-theme the whole app first, then push settings to editors so
            # they re-derive accent colors for the (possibly new) theme.
            app = QApplication.instance()
            if app is not None:
                theme.apply(app, self.settings.theme)  # re-themes title bars too
            self.tabs.apply_settings(self.settings)
            self._apply_shortcuts()
            if self.notebook is not None:
                home_change = dialog.result_home_page()
                if home_change is not None:
                    self.notebook.home_page = home_change
            self._update_home_action()
            # Rebuild the graph window (if open) so it picks up the new
            # theme colors and link-follow gesture.
            self._refresh_graph()

    def go_home(self) -> None:
        target = self._home_page_path()
        if target is None or not target.exists():
            return
        self.tabs.open_page(self.notebook.page_at(target))

    def go_to_page(self) -> None:
        if self.notebook is None:
            QMessageBox.information(self, "No notebook",
                                    "Create or open a notebook first.")
            return
        labels = self.notebook.page_labels()
        if not labels:
            QMessageBox.information(self, "No pages",
                                    "This notebook has no pages yet.")
            return
        dialog = GoToPageDialog(labels, self)
        if dialog.exec() and dialog.selected:
            self.tabs.open_page(self.notebook.page_for_id(dialog.selected))

    def open_user_guide(self) -> None:
        """Open the bundled help notebook in a new window (doesn't disturb
        the user's current notebook or the saved last-notebook pointer)."""
        from resources import resource_path
        help_path = resource_path("help_notebook")
        if not help_path.is_dir():
            QMessageBox.information(self, "Help unavailable",
                                    "The help notebook is missing from this "
                                    "install.")
            return
        window = MainWindow(restore_last=False)
        window._set_notebook(Notebook.open(help_path), remember=False)
        target = window._home_page_path()
        if target is not None and target.exists():
            window.tabs.open_page(window.notebook.page_at(target))
        window.show()
        # Keep a reference so the help window isn't garbage-collected.
        self._help_window = window

    def open_in_explorer(self) -> None:
        if self.notebook is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.notebook.path)))

    def export_website(self) -> None:
        if self.notebook is None:
            return
        dialog = ExportSiteDialog(self, current_theme=self.settings.theme)
        if not dialog.exec():
            return
        folder, theme_name, preview = dialog.result()
        self.tabs.flush_all()  # write unsaved edits so the export sees them
        from gui.site_export import export_site
        try:
            count = export_site(
                self.notebook, folder, theme_name,
                sigil=self.settings.variable_sigil,
                degrees=(self.settings.trig_units == "degrees"))
        except Exception as exc:  # surface any render/IO failure to the user
            QMessageBox.critical(self, "Export to Website",
                                 f"Export failed:\n{exc}")
            return
        self._last_export_dir = folder
        self.preview_site_action.setEnabled(True)
        self.statusBar().showMessage(f"Exported {count} pages to {folder}")
        if preview:
            self.preview_website()

    def preview_website(self) -> None:
        directory = getattr(self, "_last_export_dir", None)
        if not directory:
            return
        if self._preview_server is None:
            from gui.site_export import PreviewServer
            self._preview_server = PreviewServer()
        url = self._preview_server.start(directory)
        QDesktopServices.openUrl(QUrl(url))

    def show_notebook_graph(self) -> None:
        """Open (or refresh) the non-modal notebook graph window."""
        if self.notebook is None:
            QMessageBox.information(self, "No notebook",
                                    "Create or open a notebook first.")
            return
        # Flush open editors so the graph reflects unsaved edits on disk.
        self.tabs.flush_all()
        if self._graph_dialog is None:
            self._graph_dialog = GraphDialog(self)
            self._graph_dialog.pageRequested.connect(self._open_graph_page)
            self._graph_dialog.refreshRequested.connect(
                self.show_notebook_graph)
        self._graph_dialog.set_graph(self.notebook, self._current_rel(),
                                     self.settings)
        self._graph_dialog.show()
        self._graph_dialog.raise_()
        self._graph_dialog.activateWindow()

    def _current_rel(self) -> str | None:
        path = self._active_page_path()
        if path is None or self.notebook is None:
            return None
        try:
            return self.notebook.rel_id(path)
        except ValueError:
            return None

    def _open_graph_page(self, rel: str) -> None:
        if self.notebook is None:
            return
        page = self.notebook.page_for_id(rel)
        if page.exists():
            self.tabs.open_page(page)

    def _refresh_graph(self) -> None:
        """Rebuild the graph window (if open) after a notebook mutation."""
        if self._graph_dialog is not None and self._graph_dialog.isVisible():
            self._graph_dialog.set_graph(self.notebook, self._current_rel(),
                                         self.settings)

    def show_incoming_links(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            return
        page = editor.page
        rel = self.notebook.rel_id(page.path)
        pages = self.notebook.incoming_links(rel)
        items = [(self.notebook.rel_id(p.path),
                  self.notebook.rel_id(p.path)) for p in pages]
        dialog = LinkReportDialog(
            "Incoming Links", f"Pages linking to {page.name}:", items, self
        )
        dialog.pageRequested.connect(
            lambda rel: self.tabs.open_page(self.notebook.page_for_id(rel))
        )
        dialog.exec()

    def show_outgoing_links(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None or self.notebook is None:
            return
        page = editor.page
        # Use the live editor doc so unsaved edits are reflected.
        editor.save()
        out = self.notebook.outgoing_links(page)
        items: list[tuple[str, str | None]] = []
        for link, target, text in out:
            display = f"{text}  →  {link.target}"
            if target is None:
                display += "  (missing)"
                items.append((display, None))
            else:
                items.append((display, link.target))
        dialog = LinkReportDialog(
            "Outgoing Links", f"Links on {page.name}:", items, self
        )
        dialog.pageRequested.connect(
            lambda rel: self.tabs.open_page(self.notebook.page_for_id(rel))
        )
        dialog.exec()

    def _seed_document(self, name: str) -> PageDocument:
        """Build a new page's starting content from the user's template.
        ``{name}`` becomes the page name styled as a heading; ``{date}``
        today's ISO date."""
        template = self.settings.new_page_template
        today = date.today().isoformat()
        text = ""
        formats: list[FormatSpan] = []
        for part in re.split(r"(\{name\}|\{date\})", template):
            if part == "{name}":
                formats.append(FormatSpan(start=len(text),
                                          end=len(text) + len(name),
                                          bold=True, font_size=16))
                text += name
            elif part == "{date}":
                text += today
            else:
                text += part
        return PageDocument(text=text, formats=formats)

    def open_word_count(self) -> None:
        if self.notebook is None:
            QMessageBox.information(self, "No notebook",
                                    "Create or open a notebook first.")
            return
        # Flush any pending edits so on-disk counts reflect what the user sees.
        self.tabs.flush_all()
        editor = self.tabs.current_editor()
        if editor is not None:
            current_label = editor.page.name
            current_count = count_words(editor.toPlainText())
        else:
            current_label = "(no page open)"
            current_count = 0
        pages = self.notebook.pages()
        total = sum(count_words(p.read_document().full_text()) for p in pages)
        WordCountDialog(current_label, current_count, len(pages), total,
                        self).exec()

    def open_page_directory(self) -> None:
        if self.notebook is None:
            QMessageBox.information(self, "No notebook",
                                    "Create or open a notebook first.")
            return
        labels = self.notebook.page_labels()
        if not labels:
            QMessageBox.information(self, "No pages",
                                    "This notebook has no pages yet.")
            return
        dialog = PageDirectoryDialog(labels, self)
        if dialog.exec() and dialog.selected:
            self.tabs.open_page(self.notebook.page_for_id(dialog.selected))

    # ---- notebook actions --------------------------------------------

    def new_notebook(self) -> None:
        parent = QFileDialog.getExistingDirectory(
            self, "Choose where to create the notebook"
        )
        if not parent:
            return
        name, ok = QInputDialog.getText(self, "New Notebook", "Notebook name:")
        if not ok:
            return
        name = name.strip()
        if not _valid_name(name):
            QMessageBox.warning(self, "Invalid name",
                                "Notebook name cannot be empty or contain slashes.")
            return
        target = Path(parent) / name
        if target.exists():
            QMessageBox.warning(self, "Already exists",
                                f"'{name}' already exists in that folder.")
            return
        notebook = Notebook.create(target)
        # Every new notebook gets a Home landing page.
        home = notebook.create_page("Home")
        if self.settings.new_page_seed:
            home.write_document(self._seed_document("Home"))
        notebook.home_page = notebook.rel_id(home.path)
        self._set_notebook(notebook)
        self.tabs.open_page(home)

    def open_notebook(self) -> None:
        dialog = RecentNotebooksDialog(self._recent_notebooks(), self)
        accepted = dialog.exec()
        # Persist any "Remove from List" edits, even if the user cancelled.
        QSettings().setValue(_RECENT_NOTEBOOKS_KEY, dialog.kept_recents())
        if not accepted or not dialog.selected_path:
            return
        try:
            notebook = Notebook.open(Path(dialog.selected_path))
        except (NotADirectoryError, FileNotFoundError):
            QMessageBox.critical(self, "Open failed",
                                 "That folder isn't an openable notebook.")
            return
        self._set_notebook(notebook)
        self._open_home_page()

    # ---- page / folder actions ---------------------------------------

    def new_page(self) -> None:
        if self.notebook is None:
            QMessageBox.information(self, "No notebook", "Create or open a notebook first.")
            return
        self._new_page_in(self.tree.target_folder())

    def _new_page_in(self, folder: Path) -> None:
        if self.notebook is None:
            return
        name, ok = QInputDialog.getText(self, "New Page", "Page name:")
        if not ok:
            return
        name = name.strip()
        if not _valid_name(name):
            QMessageBox.warning(self, "Invalid name",
                                "Page name cannot be empty or contain slashes.")
            return
        try:
            page = self.notebook.create_page_at(folder, name)
        except FileExistsError:
            QMessageBox.warning(self, "Already exists",
                                f"A page named '{name}' already exists here.")
            return
        if self.settings.new_page_seed:
            page.write_document(self._seed_document(name))
        self.tabs.open_page(page)

    def _new_folder_in(self, parent: Path) -> None:
        if self.notebook is None:
            return
        name, ok = QInputDialog.getText(self, "New Folder", "Folder name:")
        if not ok:
            return
        name = name.strip()
        if not _valid_name(name):
            QMessageBox.warning(self, "Invalid name",
                                "Folder name cannot be empty or contain slashes.")
            return
        try:
            self.notebook.create_folder(parent, name)
        except FileExistsError:
            QMessageBox.warning(self, "Already exists",
                                f"'{name}' already exists here.")

    def _rename(self, path: Path) -> None:
        path = Path(path)
        is_dir = path.is_dir()
        current = path.name if is_dir else path.stem
        new, ok = QInputDialog.getText(self, "Rename", "New name:", text=current)
        if not ok:
            return
        new = new.strip()
        if not _valid_name(new) or new == current:
            if new and new != current:
                QMessageBox.warning(self, "Invalid name",
                                    "Name cannot be empty or contain slashes.")
            return
        open_paths = self.tabs.open_paths()
        active = self.tabs.active_path()
        self.tabs.flush_all()
        try:
            if is_dir:
                new_path = self.notebook.rename_folder(path, new)
                remap = self._folder_remap(path, new_path)
            else:
                page = self.notebook.page_at(path)
                self.notebook.rename_page(page, new)
                new_file = page.path
                remap = lambda p: new_file if Path(p) == path else Path(p)
        except FileExistsError:
            QMessageBox.warning(self, "Already exists",
                                f"'{new}' already exists here.")
            return
        except OSError as exc:
            QMessageBox.critical(self, "Rename failed", str(exc))
            return
        self._reopen(open_paths, active, remap)
        self._update_home_action()
        self.bookmark_panel.refresh()
        self._refresh_graph()

    @staticmethod
    def _folder_remap(old: Path, new: Path):
        old, new = Path(old), Path(new)

        def remap(p):
            p = Path(p)
            try:
                return new / p.relative_to(old)
            except ValueError:
                return p

        return remap

    def _reopen(self, paths, active, remap) -> None:
        """Close every tab and reopen ``paths`` through ``remap`` (old path →
        new path), restoring the active tab. Used after rename/delete/replace
        so open editors pick up the rewritten files instead of re-saving
        stale content over them."""
        self.tabs.close_all()
        target_active = Path(remap(active)) if active is not None else None
        for path in paths:
            new_path = Path(remap(path))
            if new_path.exists():
                self.tabs.open_page(self.notebook.page_at(new_path))
        if target_active is not None:
            for i in range(self.tabs.count()):
                if self.tabs.widget(i).page.path == target_active:
                    self.tabs.setCurrentIndex(i)
                    break

    def _delete(self, path: Path) -> None:
        path = Path(path)
        is_dir = path.is_dir()
        if is_dir:
            prompt = (f"Delete folder '{path.name}' and ALL pages inside it?\n"
                      "This cannot be undone.")
        else:
            prompt = f"Delete page '{path.stem}'?\nThis cannot be undone."
        confirm = QMessageBox.question(
            self, "Delete", prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        open_paths = self.tabs.open_paths()
        active = self.tabs.active_path()
        self.tabs.flush_all()
        try:
            if is_dir:
                self.notebook.delete_folder(path)
            else:
                self.notebook.delete_page(self.notebook.page_at(path))
        except OSError as exc:
            QMessageBox.critical(self, "Delete failed", str(exc))
            return
        # Reopen survivors (deleted paths no longer exist, so they drop out)
        # so remaining pages reflect the cleaned-up links.
        self._reopen(open_paths, active, lambda p: Path(p))
        self._update_home_action()
        self.bookmark_panel.refresh()
        self._refresh_graph()

    def open_page(self) -> None:
        if self.notebook is None:
            return
        pages = self.notebook.pages()
        if not pages:
            QMessageBox.information(self, "No pages", "This notebook has no pages yet.")
            return
        root = self.notebook.path
        labels = {p.path.relative_to(root).with_suffix("").as_posix(): p for p in pages}
        choice, ok = QInputDialog.getItem(
            self, "Open Page", "Page:", sorted(labels), 0, editable=False
        )
        if not ok:
            return
        self.tabs.open_page(labels[choice])

    # ---- close --------------------------------------------------------

    def closeEvent(self, event) -> None:
        self.tabs.flush_all()
        event.accept()
