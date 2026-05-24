"""The gui package: assembles the Cordage main window.

Layout follows the original sketch (test.ui): a horizontal splitter with the
notebook folder tree on the left and the open pages as tabs on the right,
plus a toolbar, a menu bar, and a status bar.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QSplitter,
)

from PySide6.QtCore import Qt

from gui.directory import NotebookTree
from gui.find import FindBar, NotebookFindDialog
from gui.formatting import FormattingBar
from gui.index import PageDirectoryDialog
from gui.tabs import PageTabs
from notebook import Notebook

__all__ = ["MainWindow"]

_LAST_NOTEBOOK_KEY = "last_notebook"


def _valid_name(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Cordage")

        self.notebook: Notebook | None = None

        self.tree = NotebookTree(self)
        self.tabs = PageTabs(self)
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
        self.setCentralWidget(splitter)

        self.statusBar().showMessage("No notebook open")
        self._build_menus()
        # Formatting ribbon on its own row above the New Page / Save toolbar.
        self.format_bar = FormattingBar(self)
        self.addToolBar(self.format_bar)
        self.addToolBarBreak()
        self._build_toolbar()
        # Find bar docks at the bottom of the window, hidden until Ctrl+F.
        self.find_bar = FindBar(self)
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, self.find_bar)
        self.resize(1000, 700)

        self._restore_last_notebook()

    # ---- chrome -------------------------------------------------------

    def _build_menus(self) -> None:
        bar = self.menuBar()

        file_menu = bar.addMenu("&File")
        self._add(file_menu, "&New Notebook...", self.new_notebook, "Ctrl+Shift+N")
        self._add(file_menu, "Open &Notebook...", self.open_notebook, "Ctrl+Shift+O")
        file_menu.addSeparator()
        self.new_page_action = self._add(
            file_menu, "New &Page...", self.new_page, QKeySequence.StandardKey.New
        )
        self.open_page_action = self._add(
            file_menu, "&Open Page...", self.open_page, QKeySequence.StandardKey.Open
        )
        self.new_page_action.setEnabled(False)
        self.open_page_action.setEnabled(False)
        file_menu.addSeparator()
        self.new_folder_action = self._add(
            file_menu, "New &Folder...", self._new_folder_active
        )
        self.rename_page_action = self._add(
            file_menu, "&Rename Page...", self._rename_active
        )
        self.delete_page_action = self._add(
            file_menu, "&Delete Page", self._delete_active
        )
        for action in (self.new_folder_action, self.rename_page_action,
                       self.delete_page_action):
            action.setEnabled(False)
        file_menu.addSeparator()
        self._add(file_menu, "&Save", self._save_current, QKeySequence.StandardKey.Save)
        file_menu.addSeparator()
        self._add(file_menu, "&Quit", self.close, QKeySequence.StandardKey.Quit)

        edit_menu = bar.addMenu("&Edit")
        self._add(edit_menu, "&Undo", lambda: self._on_editor("undo"),
                  QKeySequence.StandardKey.Undo)
        self._add(edit_menu, "&Redo", lambda: self._on_editor("redo"),
                  QKeySequence.StandardKey.Redo)
        edit_menu.addSeparator()
        self._add(edit_menu, "Cu&t", lambda: self._on_editor("cut"),
                  QKeySequence.StandardKey.Cut)
        self._add(edit_menu, "&Copy", lambda: self._on_editor("copy"),
                  QKeySequence.StandardKey.Copy)
        self._add(edit_menu, "&Paste", lambda: self._on_editor("paste"),
                  QKeySequence.StandardKey.Paste)
        self._add(edit_menu, "Select &All", lambda: self._on_editor("selectAll"),
                  QKeySequence.StandardKey.SelectAll)
        edit_menu.addSeparator()
        self._add(edit_menu, "&Find...", self.show_find,
                  QKeySequence.StandardKey.Find)
        self._add(edit_menu, "Find && &Replace...", self.show_replace,
                  QKeySequence.StandardKey.Replace)
        self._add(edit_menu, "Find in &Notebook...", self.find_in_notebook,
                  "Ctrl+Shift+F")

        insert_menu = bar.addMenu("&Insert")
        self._add(insert_menu, "&Link...", self.insert_link, "Ctrl+K")
        tools_menu = bar.addMenu("&Tools")
        self._add(tools_menu, "Page &Directory...", self.open_page_directory,
                  "Ctrl+P")
        bar.addMenu("&Navigate")  # placeholder
        bar.addMenu("&Help")  # placeholder

    def _build_toolbar(self) -> None:
        toolbar = self.addToolBar("Main")
        toolbar.setMovable(False)
        new_page = QAction("New Page", self)
        new_page.triggered.connect(self.new_page)
        toolbar.addAction(new_page)
        save = QAction("Save", self)
        save.triggered.connect(self._save_current)
        toolbar.addAction(save)

    def _add(self, menu, text, slot, shortcut=None) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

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
                       self.delete_page_action):
            action.setEnabled(enabled)
        self.format_bar.attach(self.tabs.current_editor())
        self.find_bar.attach(self.tabs.current_editor())

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message or (
            self.notebook.name if self.notebook else "No notebook open"
        ))

    def _set_notebook(self, notebook: Notebook) -> None:
        self.tabs.set_notebook(notebook)
        self.notebook = notebook
        self.tree.set_notebook(notebook.path)
        self.new_page_action.setEnabled(True)
        self.open_page_action.setEnabled(True)
        self.setWindowTitle(f"{notebook.name} - Cordage")
        self.statusBar().showMessage(f"Notebook: {notebook.name}")
        QSettings().setValue(_LAST_NOTEBOOK_KEY, str(notebook.path))

    def _restore_last_notebook(self) -> None:
        last = QSettings().value(_LAST_NOTEBOOK_KEY)
        if not last:
            return
        path = Path(str(last))
        if path.is_dir():
            self._set_notebook(Notebook.open(path))

    def _open_path(self, path: Path) -> None:
        if self.notebook is not None:
            self.tabs.open_page(self.notebook.page_at(path))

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

    def insert_link(self) -> None:
        editor = self.tabs.current_editor()
        if editor is None:
            QMessageBox.information(self, "No page", "Open a page first.")
            return
        editor.add_link()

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
        self._set_notebook(Notebook.create(target))

    def open_notebook(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Open notebook folder")
        if not path:
            return
        try:
            notebook = Notebook.open(Path(path))
        except NotADirectoryError:
            QMessageBox.critical(self, "Open failed", "That is not a folder.")
            return
        self._set_notebook(notebook)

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
