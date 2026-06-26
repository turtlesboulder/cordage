"""Render charts/graphs to a QImage with matplotlib (Agg backend).

Kept separate from the editor so the heavy matplotlib/numpy import is lazy
(only paid when a chart is actually drawn) and the rendering stays decoupled
from the domain ``ChartSpec`` — the editor translates a spec plus fetched data
into the plain arguments here. Also holds the stdlib-``csv`` reader.
"""

from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtGui import QImage


def read_csv_columns(path: Path | str) -> tuple[list[str], dict[str, list]]:
    """Read a CSV into (headers, {header: column}). A first row that isn't all
    numeric is treated as the header; otherwise columns are named ``Column 1``…
    Cells coerce to float when possible, else stay as strings (so a label
    column survives)."""
    rows: list[list[str]] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.reader(fh):
            if row:
                rows.append(row)
    if not rows:
        return [], {}

    def _is_number(s: str) -> bool:
        try:
            float(s)
            return True
        except ValueError:
            return False

    first = rows[0]
    has_header = not all(_is_number(c) for c in first)
    if has_header:
        headers = [h.strip() or f"Column {i + 1}" for i, h in enumerate(first)]
        body = rows[1:]
    else:
        headers = [f"Column {i + 1}" for i in range(len(first))]
        body = rows
    columns: dict[str, list] = {h: [] for h in headers}
    for row in body:
        for i, h in enumerate(headers):
            cell = row[i].strip() if i < len(row) else ""
            columns[h].append(float(cell) if _is_number(cell) else cell)
    return headers, columns


def _numeric(values) -> list[float]:
    out = []
    for v in values:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            out.append(float("nan"))
    return out


def render_chart(kind: str, title: str, connect: bool,
                 width: int, height: int, series: list,
                 colors: dict | None = None, dpr: float = 1.0) -> QImage:
    """Render to a QImage. ``series`` is a list of ``(label, x, y)`` where
    ``x`` may be None (use indices) and ``y`` is the values. ``kind`` is
    ``"graph"`` (points, lines when ``connect``) or ``"bar"``. ``colors`` (an
    optional ``{bg, fg, grid}`` dict) themes the figure to match the app.
    ``dpr`` renders at that device-pixel-ratio (the returned image carries it)
    so the chart stays crisp on a high-DPI / scaled display."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    width = max(64, int(width))
    height = max(64, int(height))
    dpr = max(1.0, float(dpr))
    # Higher dpi → more pixels for the same logical size; point/line sizes scale
    # with dpi automatically, so the chart just gets sharper.
    dpi = 100.0 * dpr
    fig = Figure(figsize=(width / 100.0, height / 100.0), dpi=dpi)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)

    bg = (colors or {}).get("bg")
    fg = (colors or {}).get("fg")
    grid = (colors or {}).get("grid")
    if bg:
        fig.patch.set_facecolor(bg)
        ax.set_facecolor(bg)
    if fg:
        ax.tick_params(colors=fg)
        for spine in ax.spines.values():
            spine.set_color(grid or fg)
        ax.xaxis.label.set_color(fg)
        ax.yaxis.label.set_color(fg)
        ax.title.set_color(fg)

    if kind == "bar":
        # v1: bar the first series' values; x provides category labels.
        if series:
            label, x, y = series[0]
            heights = _numeric(y)
            positions = list(range(len(heights)))
            ax.bar(positions, heights)
            if x is not None and len(x) == len(heights):
                ax.set_xticks(positions)
                ax.set_xticklabels([str(v) for v in x])
            if label:
                ax.set_ylabel(label)
    else:  # graph
        style = "-o" if connect else "o"
        for label, x, y in series:
            ys = _numeric(y)
            xs = _numeric(x) if x is not None else list(range(len(ys)))
            ax.plot(xs, ys, style, label=label or None)
        if len([s for s in series if s[0]]) > 1:
            legend = ax.legend()
            if legend is not None and fg:
                frame = legend.get_frame()
                if bg:
                    frame.set_facecolor(bg)
                frame.set_edgecolor(grid or fg)
                for text in legend.get_texts():
                    text.set_color(fg)

    if title:
        ax.set_title(title)
    fig.tight_layout()
    canvas.draw()
    w, h = canvas.get_width_height()
    image = QImage(bytes(canvas.buffer_rgba()), w, h,
                   QImage.Format.Format_RGBA8888).copy()
    # The buffer is width*dpr x height*dpr physical pixels; tag the ratio so Qt
    # lays it out at the logical width x height but draws it 1:1 (crisp).
    image.setDevicePixelRatio(dpr)
    return image
