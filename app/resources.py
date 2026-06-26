"""Locate bundled data files (help notebook, app icon) in both a source
checkout and a PyInstaller-frozen build.

Frozen builds unpack data under ``sys._MEIPASS``; a source run resolves relative
to this file. The icons live at the repo root while ``help_notebook`` lives in
``app/``, so the source path falls back to the repo root when not found beside
this module.
"""

from __future__ import annotations

import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent          # the app/ directory
_REPO_ROOT = _APP_DIR.parent


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def resource_path(name: str) -> Path:
    """Absolute path to a bundled resource (``help_notebook``, ``cordage.png``,
    …). Returns the most likely location even if it doesn't exist, so callers
    can show their own "missing" message."""
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / name
    beside = _APP_DIR / name           # e.g. app/help_notebook
    if beside.exists():
        return beside
    return _REPO_ROOT / name           # e.g. cordage.png at the repo root


__all__ = ["resource_path", "is_frozen"]
