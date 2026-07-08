"""Small modal dialogs, mostly for the Insert menu.

Each dialog is a plain QDialog that gathers its inputs and exposes the
result via attributes or a ``result_*()`` accessor after ``exec()``; none
of them touch the notebook or the editor themselves — the caller (usually
MainWindow) applies the result."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from page.arithmetic import evaluate, find_definitions
from page.chart import ChartSpec
from page.random import RandomSpec

if TYPE_CHECKING:
    from notebookmodel import Notebook
    from page import Page


class InsertTableDialog(QDialog):
    """Choose dimensions and an optional name for a new table. On accept,
    ``rows``, ``cols`` and ``name`` hold the result."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Insert Table")
        self.rows = 0
        self.cols = 0
        self.name = ""

        layout = QFormLayout(self)
        self._rows = QSpinBox(self)
        self._rows.setRange(1, 100)
        self._rows.setValue(2)
        layout.addRow("Rows:", self._rows)

        self._cols = QSpinBox(self)
        self._cols.setRange(1, 50)
        self._cols.setValue(2)
        layout.addRow("Columns:", self._cols)

        self._name = QLineEdit(self)
        self._name.setPlaceholderText("(optional) used for cell variables")
        layout.addRow("Name:", self._name)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _accept(self) -> None:
        self.rows = self._rows.value()
        self.cols = self._cols.value()
        self.name = self._name.text().strip()
        self.accept()


class ImageSizeDialog(QDialog):
    """Adjust an image's display size. On accept, ``width`` / ``height`` hold
    the chosen pixel size. With aspect locked, editing one dimension scales the
    other to the image's natural ratio."""

    def __init__(self, width: int, height: int,
                 natural_w: int, natural_h: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Image Size")
        self.width = width
        self.height = height
        self._ratio = (natural_w / natural_h) if natural_h else 1.0
        # Guards the width<->height sync: setting one spinbox fires its
        # valueChanged, which would otherwise re-enter and set the other.
        self._syncing = False

        layout = QFormLayout(self)
        self._w = QSpinBox(self)
        self._w.setRange(1, 10000)
        self._w.setSuffix(" px")
        self._w.setValue(max(1, width))
        layout.addRow("Width:", self._w)

        self._h = QSpinBox(self)
        self._h.setRange(1, 10000)
        self._h.setSuffix(" px")
        self._h.setValue(max(1, height))
        layout.addRow("Height:", self._h)

        self._lock = QCheckBox("Lock aspect ratio", self)
        self._lock.setChecked(True)
        layout.addRow("", self._lock)

        self._w.valueChanged.connect(self._width_changed)
        self._h.valueChanged.connect(self._height_changed)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _width_changed(self, value: int) -> None:
        if self._syncing or not self._lock.isChecked():
            return
        self._syncing = True
        self._h.setValue(max(1, round(value / self._ratio)))
        self._syncing = False

    def _height_changed(self, value: int) -> None:
        if self._syncing or not self._lock.isChecked():
            return
        self._syncing = True
        self._w.setValue(max(1, round(value * self._ratio)))
        self._syncing = False

    def _accept(self) -> None:
        self.width = self._w.value()
        self.height = self._h.value()
        self.accept()


class InsertVariableDialog(QDialog):
    """Pick a page, then a variable defined on it (and an optional expression
    using it). On accept, ``formula`` carries the value to insert."""

    def __init__(self, notebook: "Notebook", current_page: "Page | None",
                 sigil: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Insert Variable")
        self.resize(380, 160)
        self._notebook = notebook
        self._sigil = sigil
        self.formula: str | None = None

        layout = QFormLayout(self)
        self._page_combo = QComboBox(self)
        for label, rel in notebook.page_labels():
            self._page_combo.addItem(label, rel)
        if current_page is not None:
            rel = notebook.rel_id(current_page.path)
            index = self._page_combo.findData(rel)
            if index >= 0:
                self._page_combo.setCurrentIndex(index)
        self._page_combo.currentIndexChanged.connect(self._reload_vars)
        layout.addRow("Page:", self._page_combo)

        self._var_combo = QComboBox(self)
        self._var_combo.currentIndexChanged.connect(self._prefill_expr)
        layout.addRow("Variable:", self._var_combo)

        self._expr = QLineEdit(self)
        self._expr.setPlaceholderText("e.g. var * 2")
        layout.addRow("Expression:", self._expr)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        self._current_rel = (notebook.rel_id(current_page.path)
                             if current_page is not None else None)
        self._reload_vars()

    def _reload_vars(self) -> None:
        self._var_combo.clear()
        rel = self._page_combo.currentData()
        if not rel:
            return
        page = self._notebook.page_for_id(rel)
        if not page.exists():
            return
        try:
            text = page.read_document().full_text()
        except OSError:
            return
        for _s, _e, name, formula in find_definitions(text, self._sigil):
            self._var_combo.addItem(f"{name} = {formula}", name)
        self._prefill_expr()

    def _prefill_expr(self) -> None:
        name = self._var_combo.currentData()
        if name:
            self._expr.setText(name)

    def _accept(self) -> None:
        name = self._var_combo.currentData()
        if not name:
            return
        rel = self._page_combo.currentData()
        token = name if rel == self._current_rel else f"{name}@{rel}"
        expr = self._expr.text().strip()
        if expr:
            self.formula = expr.replace(name, token)
        else:
            self.formula = token
        # Refuse a formula that doesn't evaluate against the current page's
        # definitions (plus cross-page refs) — a broken reference would just
        # render as "?" in the editor.
        env_source = (self._notebook.page_for_id(self._current_rel)
                      if self._current_rel else None)
        try:
            page_text = env_source.read_document().full_text() if env_source else ""
        except OSError:
            page_text = ""
        local_env: dict = {}
        for _s, _e, n, f in find_definitions(page_text, self._sigil):
            v = evaluate(f, local_env)
            local_env[n] = v if v is not None else 0
        resolver = self._make_resolver()
        if evaluate(self.formula, local_env, resolver=resolver) is None:
            return
        self.accept()

    def _make_resolver(self):
        def resolve(name: str, page_rel: str):
            try:
                page = self._notebook.page_for_id(page_rel)
            except Exception:
                return None
            if not page.exists():
                return None
            text = page.read_document().full_text()
            env: dict = {}
            for _s, _e, n, f in find_definitions(text, self._sigil):
                v = evaluate(f, env)
                env[n] = v if v is not None else 0
                if n == name:
                    return v
            return env.get(name)
        return resolve


class ChartDialog(QDialog):
    """Configure a chart/graph. On accept, ``spec`` holds a ChartSpec (with
    ``csv`` set to the chosen file's absolute path when the source is CSV —
    the editor copies it into the notebook and rewrites it to a rel path)."""

    def __init__(self, spec: ChartSpec | None = None,
                 csv_abspath: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Chart")
        self.resize(420, 420)
        self.spec: ChartSpec | None = None
        self._csv_path: str = csv_abspath or ""
        spec = spec or ChartSpec()

        layout = QFormLayout(self)

        self._kind = QComboBox(self)
        self._kind.addItem("Graph (points)", "graph")
        self._kind.addItem("Bar chart", "bar")
        self._kind.setCurrentIndex(self._kind.findData(spec.kind))
        self._kind.currentIndexChanged.connect(self._update_visibility)
        layout.addRow("Type:", self._kind)

        self._title = QLineEdit(spec.title, self)
        layout.addRow("Title:", self._title)

        self._connect = QCheckBox("Connect points with lines", self)
        self._connect.setChecked(spec.connect)
        layout.addRow("", self._connect)

        self._source = QComboBox(self)
        self._source.addItem("Variables / arrays", "vars")
        self._source.addItem("CSV file", "csv")
        self._source.setCurrentIndex(self._source.findData(spec.source))
        self._source.currentIndexChanged.connect(self._update_visibility)
        layout.addRow("Data from:", self._source)

        # --- variables widgets ---
        self._x_expr = QLineEdit(spec.x_expr, self)
        self._x_expr.setPlaceholderText("(optional) x values, e.g. xs")
        self._x_expr_label = QLabel("X expression:", self)
        layout.addRow(self._x_expr_label, self._x_expr)
        self._y_exprs = QPlainTextEdit(self)
        self._y_exprs.setPlaceholderText("y series, one expression per line")
        self._y_exprs.setPlainText("\n".join(spec.y_exprs))
        self._y_exprs.setFixedHeight(70)
        self._y_exprs_label = QLabel("Y expressions:", self)
        layout.addRow(self._y_exprs_label, self._y_exprs)

        # --- csv widgets ---
        self._csv_btn = QPushButton("Choose CSV File…", self)
        self._csv_btn.clicked.connect(self._choose_csv)
        self._csv_label = QLabel("(no file)", self)
        layout.addRow(self._csv_btn, self._csv_label)
        self._x_col = QComboBox(self)
        self._x_col_label = QLabel("X column:", self)
        layout.addRow(self._x_col_label, self._x_col)
        self._y_cols = QListWidget(self)
        self._y_cols.setSelectionMode(
            QAbstractItemView.SelectionMode.MultiSelection)
        self._y_cols.setFixedHeight(80)
        self._y_cols_label = QLabel("Y columns:", self)
        layout.addRow(self._y_cols_label, self._y_cols)

        self._w = QSpinBox(self); self._w.setRange(120, 2000); self._w.setValue(spec.width)
        layout.addRow("Width:", self._w)
        self._h = QSpinBox(self); self._h.setRange(120, 2000); self._h.setValue(spec.height)
        layout.addRow("Height:", self._h)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        if self._csv_path:
            self._load_csv_headers(spec.x_col, spec.y_cols)
        self._update_visibility()

    def _update_visibility(self) -> None:
        # The form holds both source's rows; the Data-from combo decides
        # which set (expressions vs. CSV picker) is visible. Connect-lines
        # only applies to the point graph, not bars.
        is_graph = self._kind.currentData() == "graph"
        is_csv = self._source.currentData() == "csv"
        self._connect.setVisible(is_graph)
        for w in (self._x_expr, self._x_expr_label,
                  self._y_exprs, self._y_exprs_label):
            w.setVisible(not is_csv)
        for w in (self._csv_btn, self._csv_label, self._x_col, self._x_col_label,
                  self._y_cols, self._y_cols_label):
            w.setVisible(is_csv)

    def _choose_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose CSV File", "", "CSV files (*.csv);;All files (*)")
        if path:
            self._csv_path = path
            self._load_csv_headers()

    def _load_csv_headers(self, x_sel: str = "", y_sel=None) -> None:
        from gui.chart_render import read_csv_columns
        import os
        try:
            headers, _ = read_csv_columns(self._csv_path)
        except OSError:
            headers = []
        self._csv_label.setText(os.path.basename(self._csv_path) or "(no file)")
        self._x_col.clear()
        self._x_col.addItem("(point index)", "")
        for h in headers:
            self._x_col.addItem(h, h)
        if x_sel:
            i = self._x_col.findData(x_sel)
            if i >= 0:
                self._x_col.setCurrentIndex(i)
        self._y_cols.clear()
        for h in headers:
            self._y_cols.addItem(h)
        for i in range(self._y_cols.count()):
            if y_sel and self._y_cols.item(i).text() in y_sel:
                self._y_cols.item(i).setSelected(True)

    def _accept(self) -> None:
        kind = self._kind.currentData()
        source = self._source.currentData()
        spec = ChartSpec(
            kind=kind,
            title=self._title.text().strip(),
            connect=self._connect.isChecked(),
            source=source,
            width=self._w.value(),
            height=self._h.value(),
        )
        if source == "csv":
            spec.csv = self._csv_path
            spec.x_col = self._x_col.currentData() or ""
            spec.y_cols = [i.text() for i in self._y_cols.selectedItems()]
        else:
            spec.x_expr = self._x_expr.text().strip()
            spec.y_exprs = [ln.strip() for ln in
                            self._y_exprs.toPlainText().splitlines() if ln.strip()]
        self.spec = spec
        self.accept()


class RandomDialog(QDialog):
    """Configure a random tool (number / die / spinner / cards / weighted
    table). On accept, ``spec`` holds a RandomSpec. Numeric fields (min, max,
    sides, weights) are arithmetic *expressions*, so they can reference page
    variables (``dragons * 2``)."""

    def __init__(self, spec: RandomSpec | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Random Tool")
        self.resize(400, 380)
        self.spec: RandomSpec | None = None
        spec = spec or RandomSpec()

        layout = QFormLayout(self)

        self._kind = QComboBox(self)
        self._kind.addItem("Number (min–max)", "number")
        self._kind.addItem("Die", "die")
        self._kind.addItem("Spinner", "spinner")
        self._kind.addItem("Cards (deck)", "cards")
        self._kind.addItem("Weighted table", "table")
        self._kind.setCurrentIndex(max(0, self._kind.findData(spec.kind)))
        self._kind.currentIndexChanged.connect(self._update_visibility)
        layout.addRow("Tool:", self._kind)

        self._name = QLineEdit(spec.name, self)
        self._name.setPlaceholderText(
            "(optional) publishes the result as a variable")
        layout.addRow("Name:", self._name)

        # --- number ---
        self._min = QLineEdit(spec.min_expr, self)
        self._min_label = QLabel("Minimum:", self)
        layout.addRow(self._min_label, self._min)
        self._max = QLineEdit(spec.max_expr, self)
        self._max_label = QLabel("Maximum:", self)
        layout.addRow(self._max_label, self._max)
        self._whole = QCheckBox("Whole numbers only", self)
        self._whole.setChecked(spec.whole)
        layout.addRow("", self._whole)

        # --- die ---
        self._sides = QLineEdit(spec.sides_expr, self)
        self._sides.setPlaceholderText("e.g. 6, 20, or a variable")
        self._sides_label = QLabel("Sides:", self)
        layout.addRow(self._sides_label, self._sides)

        # --- spinner ---
        self._sections = QPlainTextEdit(self)
        self._sections.setPlaceholderText("one option per line")
        self._sections.setPlainText("\n".join(spec.sections))
        self._sections.setFixedHeight(110)
        self._sections_label = QLabel("Options:", self)
        layout.addRow(self._sections_label, self._sections)

        # --- cards ---
        self._cards = QPlainTextEdit(self)
        self._cards.setPlaceholderText("one card per line")
        self._cards.setPlainText("\n".join(spec.cards))
        self._cards.setFixedHeight(110)
        self._cards_label = QLabel("Cards:", self)
        layout.addRow(self._cards_label, self._cards)

        # --- weighted table ---
        self._rows = QPlainTextEdit(self)
        self._rows.setPlaceholderText(
            "one row per line as 'weight | text'\n"
            "e.g.  3 | Apple   (weight may be an expression;\n"
            "@Name in the text rolls another tool)")
        self._rows.setPlainText(
            "\n".join(f"{w} | {t}" for w, t in spec.rows))
        self._rows.setFixedHeight(110)
        self._rows_label = QLabel("Rows:", self)
        layout.addRow(self._rows_label, self._rows)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        self._update_visibility()

    def _update_visibility(self) -> None:
        kind = self._kind.currentData()
        for w in (self._min, self._min_label, self._max, self._max_label,
                  self._whole):
            w.setVisible(kind == "number")
        for w in (self._sides, self._sides_label):
            w.setVisible(kind == "die")
        for w in (self._sections, self._sections_label):
            w.setVisible(kind == "spinner")
        for w in (self._cards, self._cards_label):
            w.setVisible(kind == "cards")
        for w in (self._rows, self._rows_label):
            w.setVisible(kind == "table")

    @staticmethod
    def _parse_rows(text: str) -> list[list[str]]:
        """``weight | text`` lines → ``[weight_expr, text]`` pairs. A line
        without ``|`` is an option with weight 1."""
        rows: list[list[str]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if "|" in line:
                weight, _, body = line.partition("|")
                rows.append([weight.strip() or "1", body.strip()])
            else:
                rows.append(["1", line])
        return rows

    def _accept(self) -> None:
        kind = self._kind.currentData()
        # The name becomes a variable, so keep it identifier-friendly.
        name = self._name.text().strip().replace(" ", "_")
        spec = RandomSpec(kind=kind, name=name)
        if kind == "number":
            spec.min_expr = self._min.text().strip() or "1"
            spec.max_expr = self._max.text().strip() or "100"
            spec.whole = self._whole.isChecked()
        elif kind == "die":
            spec.sides_expr = self._sides.text().strip() or "6"
        elif kind == "spinner":
            spec.sections = [ln.strip() for ln in
                             self._sections.toPlainText().splitlines()
                             if ln.strip()]
        elif kind == "cards":
            spec.cards = [ln.strip() for ln in
                          self._cards.toPlainText().splitlines()
                          if ln.strip()]
        elif kind == "table":
            spec.rows = self._parse_rows(self._rows.toPlainText())
        self.spec = spec
        self.accept()


class CalendarDialog(QDialog):
    """Pick an absolute month/year to jump a calendar to. On accept,
    ``result_year_month()`` returns ``(year, month)``."""

    def __init__(self, parent=None, year: int = 2000, month: int = 1) -> None:
        super().__init__(parent)
        self.setWindowTitle("Go to Month")
        from page.calendar import month_name
        form = QFormLayout(self)
        self._month = QComboBox()
        for m in range(1, 13):
            self._month.addItem(month_name(m), m)
        self._month.setCurrentIndex(max(0, min(11, month - 1)))
        self._year = QSpinBox()
        self._year.setRange(1, 9999)
        self._year.setValue(year)
        form.addRow("Month:", self._month)
        form.addRow("Year:", self._year)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def result_year_month(self) -> tuple[int, int]:
        return self._year.value(), self._month.currentData()


class LinkTargetDialog(QDialog):
    """Pick a link target: another page in the notebook, or an external web
    address. ``result_target()`` returns the page id or the URL string."""

    def __init__(self, page_labels, parent=None, title: str = "Add Link",
                 current: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._target: str | None = None
        form = QFormLayout(self)

        self._kind = QComboBox(self)
        if page_labels:
            self._kind.addItem("Page", "page")        # default when pages exist
        self._kind.addItem("Web address", "url")
        form.addRow("Link to:", self._kind)

        self._page = QComboBox(self)
        for label, rel in page_labels:
            self._page.addItem(label, rel)
        form.addRow("Page:", self._page)

        self._url = QLineEdit(self)
        self._url.setPlaceholderText("https://example.com")
        form.addRow("Web address:", self._url)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self._form = form
        # Pre-fill when editing an existing link: a URL goes in the URL field,
        # an existing page id pre-selects that page.
        if current:
            is_url = ("://" in current) or current.startswith("mailto:")
            if is_url:
                self._url.setText(current)
                self._kind.setCurrentIndex(self._kind.findData("url"))
            else:
                idx = self._page.findData(current)
                if idx >= 0:
                    self._page.setCurrentIndex(idx)
                self._kind.setCurrentIndex(max(0, self._kind.findData("page")))
        self._kind.currentIndexChanged.connect(self._update_visibility)
        self._update_visibility()

    def _update_visibility(self) -> None:
        is_url = self._kind.currentData() == "url"
        self._form.setRowVisible(self._page, not is_url)
        self._form.setRowVisible(self._url, is_url)
        (self._url if is_url else self._page).setFocus()

    def _accept(self) -> None:
        if self._kind.currentData() == "url":
            url = self._url.text().strip()
            if not url:
                return  # nothing entered; keep the dialog open
            # Assume https:// when the user omits a scheme (but leave mailto: etc).
            if "://" not in url and not url.startswith("mailto:"):
                url = "https://" + url
            self._target = url
        else:
            self._target = self._page.currentData()
        self.accept()

    def result_target(self) -> str | None:
        return self._target


class ExportSiteDialog(QDialog):
    """Choose an output folder, theme, and whether to preview, for a website
    export. ``result()`` returns ``(folder, theme, preview)``."""

    def __init__(self, parent=None, default_dir: str = "",
                 current_theme: str = "dark") -> None:
        super().__init__(parent)
        self.setWindowTitle("Export to Website")
        self.setMinimumWidth(460)
        form = QFormLayout(self)

        self._dir = QLineEdit(default_dir, self)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        row = QWidget(self)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self._dir, 1)
        h.addWidget(browse)
        form.addRow("Output folder:", row)

        self._theme = QComboBox(self)
        self._theme.addItem(f"Current ({current_theme})", current_theme)
        self._theme.addItem("Dark", "dark")
        self._theme.addItem("Light", "light")
        form.addRow("Theme:", self._theme)

        self._preview = QCheckBox("Open a local preview after export", self)
        self._preview.setChecked(True)
        form.addRow("", self._preview)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose output folder", self._dir.text())
        if chosen:
            self._dir.setText(chosen)

    def _accept(self) -> None:
        if self._dir.text().strip():
            self.accept()

    def result(self) -> tuple[str, str, bool]:
        return (self._dir.text().strip(), self._theme.currentData(),
                self._preview.isChecked())


class RecentNotebooksDialog(QDialog):
    """Open-notebook chooser: a list of recently-opened notebooks plus an
    "Open Other…" button that falls back to a plain folder picker. On accept,
    ``selected_path`` is the chosen folder (from the list or the browse
    dialog); ``kept_recents()`` returns the recent list after any
    "Remove from List" edits so the caller can persist them."""

    def __init__(self, recents, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open Notebook")
        self.selected_path: str | None = None
        self._recents = [str(p) for p in recents]

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Recent notebooks:"))
        self._list = QListWidget(self)
        self._list.setMinimumSize(440, 240)
        self._list.itemDoubleClicked.connect(lambda *_: self._open_selected())
        self._list.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self._list)
        self._populate()

        row = QHBoxLayout()
        self._remove_btn = QPushButton("Remove from List", self)
        self._remove_btn.clicked.connect(self._remove_selected)
        row.addWidget(self._remove_btn)
        row.addStretch(1)
        other_btn = QPushButton("Open Other…", self)
        other_btn.clicked.connect(self._browse)
        row.addWidget(other_btn)
        layout.addLayout(row)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                               | QDialogButtonBox.StandardButton.Cancel, self)
        self._open_btn = box.button(QDialogButtonBox.StandardButton.Open)
        box.accepted.connect(self._open_selected)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self._update_buttons()

    def _populate(self) -> None:
        self._list.clear()
        for path in self._recents:
            p = Path(path)
            missing = not p.is_dir()
            label = p.name or path
            text = f"{label}    —    {path}"
            if missing:
                text += "   (missing)"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, path)
            if missing:
                item.setToolTip("This folder no longer exists.")
            self._list.addItem(item)

    def _current_path(self) -> str | None:
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    @staticmethod
    def _openable(path) -> bool:
        return path is not None and Path(path).is_dir()

    def _update_buttons(self) -> None:
        path = self._current_path()
        self._open_btn.setEnabled(self._openable(path))
        self._remove_btn.setEnabled(path is not None)

    def _open_selected(self) -> None:
        path = self._current_path()
        if self._openable(path):
            self.selected_path = path
            self.accept()

    def _remove_selected(self) -> None:
        path = self._current_path()
        if path is None:
            return
        self._recents = [p for p in self._recents if p != path]
        self._list.takeItem(self._list.currentRow())
        self._update_buttons()

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Open notebook folder")
        if path:
            self.selected_path = path
            self.accept()

    def kept_recents(self) -> list[str]:
        return list(self._recents)
