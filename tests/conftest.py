"""Shared pytest fixtures and test-environment setup for Cordage.

Mirrors how the app boots so tests behave like the real thing:
- strip foreign site-packages from ``sys.path`` (a global PYTHONPATH can shadow
  the venv's numpy/matplotlib — see ``app/main.py``) and put ``app/`` on the
  path so ``import page`` etc. work;
- run Qt headless via the offscreen platform;
- sandbox ``QSettings`` into a temp dir so tests never read/write real prefs.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_APP = _ROOT / "app"


def _strip_foreign_site_packages() -> None:
    """Drop package dirs that belong to a different interpreter (copied from
    app/main.py so tests resolve numpy/matplotlib to this venv)."""
    keep = tuple(os.path.normcase(os.path.abspath(p))
                 for p in (sys.prefix, sys.base_prefix) if p)
    cleaned = []
    for entry in sys.path:
        norm = os.path.normcase(os.path.abspath(entry)) if entry else entry
        is_pkg = entry and ("site-packages" in norm or "dist-packages" in norm)
        if is_pkg and not norm.startswith(keep):
            continue
        cleaned.append(entry)
    sys.path[:] = cleaned


_strip_foreign_site_packages()
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))
# Qt with no display: must be set before any Qt import.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def _settings_sandbox(qapp, tmp_path_factory):
    """Name the app and point QSettings at a temp dir so the suite never touches
    the user's real settings."""
    from PySide6.QtCore import QSettings
    qapp.setOrganizationName("CordageTest")
    qapp.setApplicationName("CordageTest")
    store = str(tmp_path_factory.mktemp("qsettings"))
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, store)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.SystemScope, store)
    yield


@pytest.fixture
def notebook(tmp_path):
    """A fresh empty notebook under the test's tmp dir."""
    from notebookmodel import Notebook
    return Notebook.create(tmp_path / "NB")


@pytest.fixture
def make_page(notebook):
    """Factory: ``make_page("Name", doc)`` creates a page (optionally writing a
    PageDocument) and returns the Page."""
    def _make(name, doc=None):
        page = notebook.create_page(name)
        if doc is not None:
            page.write_document(doc)
        return page
    return _make


@pytest.fixture
def main_window(qapp, notebook):
    """A MainWindow bound to the temp notebook (no last-notebook restore)."""
    from gui import MainWindow
    window = MainWindow(restore_last=False)
    window._set_notebook(notebook, remember=False)
    yield window
    window.close()


@pytest.fixture
def editor(main_window, notebook):
    """An open PageEditor for a blank page named 'P'."""
    page = notebook.create_page("P")
    main_window.tabs.open_page(page)
    return main_window.tabs.current_editor()
