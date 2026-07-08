# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Cordage.

Build (from the repo root, with the venv active or via its python):
    env\\Scripts\\python.exe -m PyInstaller cordage.spec

Produces a one-folder app at ``dist/Cordage/`` whose launcher is
``dist/Cordage/Cordage.exe``. One-folder (not one-file) starts faster and is
easier to debug; matplotlib/PySide6 are large, so this is the friendlier
default.

Cross-platform: the same spec builds on Windows, macOS, and Linux (see the
``.github/workflows/build.yml`` CI matrix). Two things vary by OS and are
guarded below — the bootloader **splash is not supported on macOS**, and the
embedded **icon format** differs (``.ico`` Windows / ``.icns`` macOS / none on
Linux). On macOS a ``Cordage.app`` bundle is also produced.
"""

import os
import sys

block_cipher = None

IS_MAC = sys.platform == "darwin"

# Data bundled next to the app. The help notebook and icons are read at runtime
# via ``resources.resource_path`` (which checks sys._MEIPASS when frozen).
datas = [
    ("app/help_notebook", "help_notebook"),
    ("cordage.png", "."),
    ("cordage.ico", "."),
]

# Modules imported lazily inside the GUI (so analysis from main.py can miss them)
# and the matplotlib backend used for chart rendering.
hiddenimports = [
    "gui.site_export",
    "gui.chart_render",
    "matplotlib.backends.backend_agg",
    "PySide6.QtPrintSupport",   # Tools → Print / Export to PDF (lazy import)
]

a = Analysis(
    ["app/main.py"],
    pathex=["app"],           # bare-name imports: gui, page, notebook, resources…
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pandas", "tkinter", "pytest", "pytest_qt"],  # not used at runtime
    noarchive=False,
)

pyz = PYZ(a.pure)

# Embedded app icon: PyInstaller wants a platform-native format (.ico on
# Windows, .icns on macOS); Linux has no embedded icon. Fall back to None when
# the platform's asset isn't present so the build never fails on a missing file.
if IS_MAC:
    app_icon = "cordage.icns" if os.path.exists("cordage.icns") else None
elif sys.platform == "win32":
    app_icon = "cordage.ico"
else:
    app_icon = None

# A branded splash shown instantly by the bootloader while the app loads
# (main.py closes it via pyi_splash once the window is up). Helps on machines
# where antivirus scanning of the unsigned bundle makes startup feel slow.
# PyInstaller's Splash is unsupported on macOS, so it's omitted there.
splash = None
if not IS_MAC:
    splash = Splash(
        "splash.png",
        binaries=a.binaries,
        datas=a.datas,
        always_on_top=True,
    )

exe = EXE(
    pyz,
    a.scripts,
    *([splash] if splash is not None else []),  # splash bootloader support
    [],
    exclude_binaries=True,
    name="Cordage",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,            # windowed app (no console window)
    icon=app_icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    *([splash.binaries] if splash is not None else []),  # tcl/tk runtime
    strip=False,
    upx=False,
    name="Cordage",
)

# A proper macOS application bundle (double-clickable ``Cordage.app``).
if IS_MAC:
    app = BUNDLE(
        coll,
        name="Cordage.app",
        icon=app_icon,
        bundle_identifier="com.cordage.app",
    )
