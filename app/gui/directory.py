"""The notebook folder tree (left pane): a filesystem view of the notebook
directory showing its subfolders and ``.cordage`` pages.

Before a notebook is opened the view is blank (no model attached). It emits
high-level requests (open / new page / new folder / rename / delete); the
main window performs the actual model + tab coordination.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, QPoint, Qt, Signal
from PySide6.QtWidgets import QFileSystemModel, QMenu, QTreeView

from page import PAGE_SUFFIX
from notebookmodel import ATTACHMENTS_DIR


class _PageFsModel(QFileSystemModel):
    """Filesystem model that hides the .cordage extension on page names and the
    OS file-type icon (pages show as plain names; folders keep their icon)."""

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if (
            role == Qt.ItemDataRole.DecorationRole
            and index.column() == 0
            and not self.isDir(index)
        ):
            return None  # drop the per-file OS icon for .cordage pages
        if (
            role == Qt.ItemDataRole.DisplayRole
            and index.column() == 0
            and not self.isDir(index)
        ):
            name = super().data(index, role)
            if isinstance(name, str) and name.endswith(PAGE_SUFFIX):
                return name[: -len(PAGE_SUFFIX)]
        return super().data(index, role)


class NotebookTree(QTreeView):
    pageActivated = Signal(Path)
    newPageRequested = Signal(Path)      # target folder
    newFolderRequested = Signal(Path)    # parent folder
    renameRequested = Signal(Path)       # page or folder
    deleteRequested = Signal(Path)       # page or folder

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._model = _PageFsModel(self)
        self._model.setNameFilters([f"*{PAGE_SUFFIX}"])
        self._model.setNameFilterDisables(False)  # hide non-matching files
        self.setHeaderHidden(True)
        # Row padding + hover come from the app-wide theme stylesheet
        # (a per-widget stylesheet here would pin colors and desync on a
        # theme switch).
        self._has_notebook = False

        # A single click opens a page; Enter/Return also works via activated.
        self.clicked.connect(self._maybe_open)
        self.activated.connect(self._maybe_open)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        # Keep the attachments folder (image copies) out of the page tree.
        self._model.directoryLoaded.connect(self._hide_attachments)

    def _hide_attachments(self, loaded_path: str) -> None:
        root = self._model.rootPath()
        if not root or Path(loaded_path) != Path(root):
            return
        index = self._model.index(str(Path(root) / ATTACHMENTS_DIR))
        if index.isValid():
            self.setRowHidden(index.row(), index.parent(), True)

    def set_notebook(self, path: Path | str) -> None:
        if self.model() is None:
            self.setModel(self._model)
            for column in (1, 2, 3):  # size / type / date modified
                self.hideColumn(column)
        root = self._model.setRootPath(str(path))
        self.setRootIndex(root)
        # Make the notebook root the explicit current item so target_folder()
        # unambiguously points at it for new pages / folders.
        self.setCurrentIndex(root)
        self._has_notebook = True

    def select_path(self, path: Path | str | None) -> None:
        """Highlight a page/folder in the tree (used to mark the active page)."""
        if self.model() is None or path is None:
            return
        index = self._model.index(str(path))
        if index.isValid():
            self.setCurrentIndex(index)
            self.scrollTo(index)

    # ---- selection helpers -------------------------------------------

    def _path_of(self, index: QModelIndex) -> Path | None:
        if not index.isValid():
            return None
        return Path(self._model.filePath(index))

    def target_folder(self) -> Path:
        """Folder a new page/folder should go in, based on the selection."""
        root = Path(self._model.rootPath())
        path = self._path_of(self.currentIndex())
        if path is None:
            return root
        return path if path.is_dir() else path.parent

    # ---- events -------------------------------------------------------

    def _maybe_open(self, index: QModelIndex) -> None:
        path = self._path_of(index)
        if path and path.is_file() and path.suffix == PAGE_SUFFIX:
            self.pageActivated.emit(path)

    def _context_menu(self, pos: QPoint) -> None:
        if not self._has_notebook:
            return
        index = self.indexAt(pos)
        path = self._path_of(index)
        menu = QMenu(self)

        if path is None or path.is_dir():
            folder = path if path is not None else Path(self._model.rootPath())
            menu.addAction("New Page...", lambda: self.newPageRequested.emit(folder))
            menu.addAction("New Folder...", lambda: self.newFolderRequested.emit(folder))
            if path is not None:  # not the notebook root itself
                menu.addSeparator()
                menu.addAction("Rename...", lambda: self.renameRequested.emit(path))
                menu.addAction("Delete", lambda: self.deleteRequested.emit(path))
        else:
            menu.addAction("Open", lambda: self.pageActivated.emit(path))
            menu.addSeparator()
            menu.addAction("Rename...", lambda: self.renameRequested.emit(path))
            menu.addAction("Delete", lambda: self.deleteRequested.emit(path))

        menu.exec(self.viewport().mapToGlobal(pos))
