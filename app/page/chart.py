"""Inline chart/graph content for a page.

A chart is an inline object (a single U+FFFC char in the owning ``TextBlock``'s
text, like an image) carrying a ``ChartSpec`` that describes what to plot and
how to source its data. The editor renders the spec to a poster image; this
module is pure data — no Qt, no matplotlib — so the domain layer stays headless.

Data comes from either page variables/arrays (arithmetic expressions evaluated
against the page env) or a CSV file copied into the notebook's attachments.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Same object-replacement character images/videos/music use (U+FFFC).
CHART_CHAR = "￼"

DEFAULT_CHART_W = 480
DEFAULT_CHART_H = 320


@dataclass
class ChartSpec:
    """Configuration for one chart.

    ``kind``: ``"graph"`` (points, lines when ``connect``) or ``"bar"``.
    ``source``: ``"vars"`` (``x_expr`` / ``y_exprs`` are arithmetic expressions
    evaluating to arrays) or ``"csv"`` (``csv`` is a notebook-relative path,
    ``x_col`` / ``y_cols`` are column names). ``x_expr`` / ``x_col`` empty means
    "use the point index"."""

    kind: str = "graph"          # "graph" | "bar"
    title: str = ""
    connect: bool = False        # graph: connect points with lines
    source: str = "vars"         # "vars" | "csv"
    x_expr: str = ""
    y_exprs: list[str] = field(default_factory=list)
    csv: str = ""
    x_col: str = ""
    y_cols: list[str] = field(default_factory=list)
    width: int = DEFAULT_CHART_W
    height: int = DEFAULT_CHART_H


@dataclass
class ChartSpan:
    """An inline chart at offset ``start`` in the owning block's text."""

    start: int
    spec: ChartSpec = field(default_factory=ChartSpec)


def spec_to_dict(spec: ChartSpec) -> dict:
    """Plain-dict form of a spec, omitting fields irrelevant to its source so
    the on-disk JSON stays tidy."""
    data: dict = {
        "kind": spec.kind,
        "source": spec.source,
        "width": spec.width,
        "height": spec.height,
    }
    if spec.title:
        data["title"] = spec.title
    if spec.kind == "graph" and spec.connect:
        data["connect"] = True
    if spec.source == "csv":
        data["csv"] = spec.csv
        if spec.x_col:
            data["x_col"] = spec.x_col
        data["y_cols"] = list(spec.y_cols)
    else:
        if spec.x_expr:
            data["x_expr"] = spec.x_expr
        data["y_exprs"] = list(spec.y_exprs)
    return data


def spec_from_dict(data: dict) -> ChartSpec:
    if not isinstance(data, dict):
        data = {}
    return ChartSpec(
        kind=str(data.get("kind", "graph")),
        title=str(data.get("title", "")),
        connect=bool(data.get("connect", False)),
        source=str(data.get("source", "vars")),
        x_expr=str(data.get("x_expr", "")),
        y_exprs=[str(e) for e in data.get("y_exprs", [])],
        csv=str(data.get("csv", "")),
        x_col=str(data.get("x_col", "")),
        y_cols=[str(c) for c in data.get("y_cols", [])],
        width=int(data.get("width", DEFAULT_CHART_W) or DEFAULT_CHART_W),
        height=int(data.get("height", DEFAULT_CHART_H) or DEFAULT_CHART_H),
    )


__all__ = ["ChartSpec", "ChartSpan", "CHART_CHAR", "spec_to_dict",
           "spec_from_dict", "DEFAULT_CHART_W", "DEFAULT_CHART_H"]
