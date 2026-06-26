"""User-facing preferences persisted via QSettings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

# The type of action performed in order to follow a link.
LINK_FOLLOW_SINGLE = "single"
LINK_FOLLOW_CTRL = "ctrl"
LINK_FOLLOW_DOUBLE = "double"
LINK_FOLLOW_CHOICES = (LINK_FOLLOW_SINGLE, LINK_FOLLOW_CTRL, LINK_FOLLOW_DOUBLE)

# The color a link changes to to be distinguishable, if it had default text color.
DEFAULT_LINK_COLOR = "#2a6dd6"

# The color a word is highlighted as if it matches a searched string.
DEFAULT_HIGHLIGHT_COLOR = "#fff176"

# The amount of milliseconds after an action has been performed in order to trigger an autosave.
DEFAULT_AUTOSAVE_MS = 1000  # 0 disables autosave

# The size of text.
FALLBACK_FONT_SIZE = 9

# If the app should insert into a page the name of the page, and the date it was created.
DEFAULT_PAGE_SEED = False

# The character that must come before a varaible before it can be considered as such.
# An empty string indicates no prefix is required.
DEFAULT_VARIABLE_SIGIL = ""

# Key that converts the arithmetic expression at the cursor into a
# computed reference (falls through to its normal action otherwise).
DEFAULT_EVALUATE_KEY = "Return"

# When True, autosave also converts any un-evaluated expressions.
DEFAULT_AUTO_EVALUATE = False

# Angle units for sin/cos/tan: "radians" (default, Python math) or
# "degrees" (arguments are converted via math.radians first).
DEFAULT_TRIG_UNITS = "radians"

# UI theme. Dark is the default; light approximates the prior look.
THEME_CHOICES = ("dark", "light")
DEFAULT_THEME = "dark"


def platform_default_font_size() -> int:
    """The point size Qt would normally render text at on this platform."""
    app = QApplication.instance()
    if app is None:
        return FALLBACK_FONT_SIZE
    size = app.font().pointSize()
    return size if size > 0 else FALLBACK_FONT_SIZE


@dataclass
class Settings:
    link_follow: str = LINK_FOLLOW_SINGLE
    link_color: str = DEFAULT_LINK_COLOR
    highlight_color: str = DEFAULT_HIGHLIGHT_COLOR
    autosave_delay_ms: int = DEFAULT_AUTOSAVE_MS
    default_font_size: int = 0  # 0 means: resolve to platform_default_font_size()
    new_page_seed: bool = DEFAULT_PAGE_SEED
    variable_sigil: str = DEFAULT_VARIABLE_SIGIL
    expr_evaluate_key: str = DEFAULT_EVALUATE_KEY
    auto_evaluate_expressions: bool = DEFAULT_AUTO_EVALUATE
    trig_units: str = DEFAULT_TRIG_UNITS
    theme: str = DEFAULT_THEME

    # Action id -> key sequence string. Only entries that differ from the
    # built-in default are stored.
    shortcuts: dict[str, str] = field(default_factory=dict)

    @classmethod
    def defaults(cls) -> "Settings":
        return cls(default_font_size=platform_default_font_size())

    @classmethod
    def load(cls) -> "Settings":
        store = QSettings()
        result = cls()

        value = store.value("preferences/link_follow")
        if value in LINK_FOLLOW_CHOICES:
            result.link_follow = value

        for attr in ("link_color", "highlight_color"):
            value = store.value(f"preferences/{attr}")
            if isinstance(value, str) and value:
                setattr(result, attr, value)

        for attr in ("autosave_delay_ms", "default_font_size"):
            value = store.value(f"preferences/{attr}")
            try:
                if value is not None:
                    setattr(result, attr, int(value))
            except (TypeError, ValueError):
                pass

        value = store.value("preferences/new_page_seed")
        if value is not None:
            result.new_page_seed = _as_bool(value)

        value = store.value("preferences/variable_sigil")
        if isinstance(value, str):
            result.variable_sigil = value

        value = store.value("preferences/expr_evaluate_key")
        if isinstance(value, str):
            result.expr_evaluate_key = value

        value = store.value("preferences/auto_evaluate_expressions")
        if value is not None:
            result.auto_evaluate_expressions = _as_bool(value)

        value = store.value("preferences/trig_units")
        if value in ("radians", "degrees"):
            result.trig_units = value

        value = store.value("preferences/theme")
        if value in THEME_CHOICES:
            result.theme = value

        store.beginGroup("shortcuts")
        for key in store.childKeys():
            value = store.value(key)
            if isinstance(value, str) and value:
                result.shortcuts[key] = value
        store.endGroup()

        # 0 means "use the platform default" — resolve it once at load.
        if result.default_font_size <= 0:
            result.default_font_size = platform_default_font_size()
        return result

    def save(self) -> None:
        store = QSettings()
        store.setValue("preferences/link_follow", self.link_follow)
        store.setValue("preferences/link_color", self.link_color)
        store.setValue("preferences/highlight_color", self.highlight_color)
        store.setValue("preferences/autosave_delay_ms", self.autosave_delay_ms)
        store.setValue("preferences/default_font_size", self.default_font_size)
        store.setValue("preferences/new_page_seed", self.new_page_seed)
        store.setValue("preferences/variable_sigil", self.variable_sigil)
        store.setValue("preferences/expr_evaluate_key", self.expr_evaluate_key)
        store.setValue("preferences/auto_evaluate_expressions",
                       self.auto_evaluate_expressions)
        store.setValue("preferences/trig_units", self.trig_units)
        store.setValue("preferences/theme", self.theme)
        store.remove("shortcuts")
        if self.shortcuts:
            store.beginGroup("shortcuts")
            for action_id, sequence in self.shortcuts.items():
                store.setValue(action_id, sequence)
            store.endGroup()


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "on")
