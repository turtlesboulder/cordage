"""Cordage entry point."""

import os
import sys


def _strip_foreign_site_packages() -> None:
    """Drop sys.path entries that belong to a *different* interpreter's
    package dirs. A global PYTHONPATH (e.g. another project's
    ``C:\\Python312\\Lib\\site-packages``) gets injected ahead of this venv and
    shadows our own numpy/matplotlib with an incompatible cross-version build.
    Keep only package dirs under this interpreter's prefixes."""
    keep_roots = tuple(
        os.path.normcase(os.path.abspath(p))
        for p in (sys.prefix, sys.base_prefix) if p
    )
    cleaned = []
    for entry in sys.path:
        norm = os.path.normcase(os.path.abspath(entry)) if entry else entry
        is_pkg_dir = entry and (
            "site-packages" in norm or "dist-packages" in norm)
        if is_pkg_dir and not norm.startswith(keep_roots):
            continue  # foreign site-packages — skip it
        cleaned.append(entry)
    sys.path[:] = cleaned


_strip_foreign_site_packages()

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from gui import MainWindow
from resources import resource_path


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName("Cordage")
    app.setApplicationName("Cordage")
    icon = resource_path("cordage.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    # Snap glyph stems to the pixel grid for crisper UI text (reduces the fuzzy,
    # color-fringed look of thin strokes from sub-pixel positioning).
    ui_font = app.font()
    ui_font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    app.setFont(ui_font)
    window = MainWindow()
    window.show()
    # Dismiss the PyInstaller splash (only present in a frozen build) now that
    # the window is up.
    try:
        import pyi_splash  # type: ignore
        pyi_splash.close()
    except Exception:
        pass
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
