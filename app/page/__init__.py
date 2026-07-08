"""The ``page`` package: the Page document model plus its content element
types (table now; chart, image, ... later) which live as sibling modules.

A page is stored as a small JSON document (our own format, deliberately not
Markdown). As of format **version 2** a page is an ordered list of *blocks*:

- ``TextBlock`` — a run of prose with link / format / expression spans whose
  offsets are **local to that block's text**.
- ``TableBlock`` (``page/table.py``) — a grid of cells, each cell a recursive
  list of blocks.

Future structured content (charts, graphs, images) plugs in as new block
types. Version-1 files (a single flat ``text`` + spans) and pre-JSON plain
text both load as a single ``TextBlock``, so old notebooks open unchanged.

Pure domain/persistence logic with no Qt dependency.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from page.calendar import CalendarBlock, SUNDAY
from page.chart import (
    CHART_CHAR, ChartSpan, ChartSpec, spec_from_dict, spec_to_dict,
)
from page.checklist import (
    CHECKBOX_CHECKED, CHECKBOX_UNCHECKED, CheckboxSpan,
)
from page.image import IMAGE_CHAR, ImageSpan
from page.music import MUSIC_CHAR, MusicSpan
from page.random import (
    RANDOM_CHAR, RandomSpan, RandomSpec, random_spec_from_dict,
    random_spec_to_dict,
)
from page.table import CellContent, TableBlock, cell_address
from page.video import VIDEO_CHAR, VideoSpan

# The on-disk extension for every Cordage page. Single source of truth.
PAGE_SUFFIX = ".cordage"
DOC_VERSION = 2


@dataclass
class Link:
    """A link span over a text block's text.

    ``target`` is a page identity: the page's path relative to the notebook
    root, posix style, without the .cordage suffix. An empty ``target`` marks
    a span the user explicitly un-linked, so auto-linking leaves it alone.
    ``manual`` spans are user-created/edited and are never auto-removed.
    Offsets are local to the owning ``TextBlock``."""

    start: int
    end: int
    target: str
    manual: bool = False

    @property
    def suppressed(self) -> bool:
        return self.target == ""


@dataclass
class FormatSpan:
    """Character formatting over a text range. Defaults are 'unset'; only the
    attributes the user changed are recorded, so a span with everything at
    default carries no information and is dropped.

    ``underline`` and ``color`` use None to mean "not user-specified" so the
    user can explicitly override a link's default blue/underline (or even
    turn underline off on a link)."""

    start: int
    end: int
    bold: bool = False
    italic: bool = False
    underline: bool | None = None   # None = not user-specified
    strikethrough: bool = False
    font_size: float | None = None
    color: str | None = None        # foreground, "#rrggbb"
    background: str | None = None   # highlight, "#rrggbb"

    def is_empty(self) -> bool:
        return not (self.bold or self.italic or self.underline is not None
                    or self.strikethrough or self.font_size is not None
                    or self.color is not None or self.background is not None)


@dataclass
class Expression:
    """A computed-value span. ``formula`` is the source expression; the page
    text already shows the most recently evaluated value over [start, end).
    Definitions are *not* stored here (they're parsed back from the text)."""

    start: int
    end: int
    formula: str


@dataclass
class TextBlock:
    """A run of prose. Link/format/expression/image offsets are local to
    ``text`` (an image is a single U+FFFC char in ``text`` at its offset)."""

    text: str = ""
    links: list[Link] = field(default_factory=list)
    formats: list[FormatSpan] = field(default_factory=list)
    expressions: list[Expression] = field(default_factory=list)
    images: list[ImageSpan] = field(default_factory=list)
    videos: list[VideoSpan] = field(default_factory=list)
    musics: list[MusicSpan] = field(default_factory=list)
    checkboxes: list[CheckboxSpan] = field(default_factory=list)
    charts: list[ChartSpan] = field(default_factory=list)
    randoms: list[RandomSpan] = field(default_factory=list)


# A "block" is one of these structural element types. New structured content
# (chart, image, ...) extends this union and the (de)serializers below.
Block = TextBlock | TableBlock | CalendarBlock


class PageDocument:
    """An ordered list of blocks making up a page.

    ``blocks`` is canonical. For backward compatibility with the pre-table
    flat model, ``text`` / ``links`` / ``formats`` / ``expressions`` proxy to a
    single prose ``TextBlock`` — convenient for prose-only pages and the code
    paths that predate tables. Structure-aware code should use ``blocks``."""

    def __init__(self, text: str | None = None,
                 links: list[Link] | None = None,
                 formats: list[FormatSpan] | None = None,
                 expressions: list[Expression] | None = None,
                 blocks: list[Block] | None = None) -> None:
        if blocks is not None:
            self.blocks: list[Block] = list(blocks)
        elif text is not None or links or formats or expressions:
            self.blocks = [TextBlock(
                text=text or "",
                links=list(links or []),
                formats=list(formats or []),
                expressions=list(expressions or []),
            )]
        else:
            self.blocks = [TextBlock()]

    # ---- flat back-compat view (single prose block) ------------------

    def _prose(self) -> TextBlock:
        for block in self.blocks:
            if isinstance(block, TextBlock):
                return block
        tb = TextBlock()
        self.blocks.insert(0, tb)
        return tb

    @property
    def text(self) -> str:
        return self._prose().text

    @text.setter
    def text(self, value: str) -> None:
        self._prose().text = value

    @property
    def links(self) -> list[Link]:
        return self._prose().links

    @links.setter
    def links(self, value: list[Link]) -> None:
        self._prose().links = value

    @property
    def formats(self) -> list[FormatSpan]:
        return self._prose().formats

    @formats.setter
    def formats(self, value: list[FormatSpan]) -> None:
        self._prose().formats = value

    @property
    def expressions(self) -> list[Expression]:
        return self._prose().expressions

    @expressions.setter
    def expressions(self, value: list[Expression]) -> None:
        self._prose().expressions = value

    # ---- structure-aware helpers -------------------------------------

    def text_blocks(self):
        """Yield every ``TextBlock`` in document order, descending into table
        cells. Used by notebook-wide search / link reports."""
        def walk(blocks):
            for block in blocks:
                if isinstance(block, TextBlock):
                    yield block
                elif isinstance(block, TableBlock):
                    for row in block.cells:
                        for cell in row:
                            yield from walk(cell.blocks)
                elif isinstance(block, CalendarBlock):
                    for date in sorted(block.entries):
                        yield from walk(block.entries[date].blocks)
        yield from walk(self.blocks)

    def full_text(self) -> str:
        """All text in the document (tables flattened, cells joined by
        newlines). For word count and plain search."""
        return "\n".join(tb.text for tb in self.text_blocks())

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PageDocument):
            return NotImplemented
        return self.blocks == other.blocks

    def __repr__(self) -> str:
        return f"PageDocument(blocks={self.blocks!r})"


# ---- (de)serialization ----------------------------------------------------

def _link_from_json(item: dict) -> Link:
    return Link(
        start=int(item["start"]),
        end=int(item["end"]),
        target=str(item.get("target", "")),
        manual=bool(item.get("manual", False)),
    )


def _link_to_json(link: Link) -> dict:
    return {"start": link.start, "end": link.end,
            "target": link.target, "manual": link.manual}


def _format_from_json(item: dict) -> FormatSpan:
    return FormatSpan(
        start=int(item["start"]),
        end=int(item["end"]),
        bold=bool(item.get("bold", False)),
        italic=bool(item.get("italic", False)),
        underline=(bool(item["underline"]) if "underline" in item else None),
        strikethrough=bool(item.get("strikethrough", False)),
        font_size=(float(item["font_size"])
                   if item.get("font_size") is not None else None),
        color=(str(item["color"]) if item.get("color") is not None else None),
        background=(str(item["background"])
                    if item.get("background") is not None else None),
    )


def _format_to_json(span: FormatSpan) -> dict:
    entry: dict = {"start": span.start, "end": span.end}
    if span.bold: entry["bold"] = True
    if span.italic: entry["italic"] = True
    if span.underline is not None: entry["underline"] = span.underline
    if span.strikethrough: entry["strikethrough"] = True
    if span.font_size is not None: entry["font_size"] = span.font_size
    if span.color is not None: entry["color"] = span.color
    if span.background is not None: entry["background"] = span.background
    return entry


def _expr_from_json(item: dict) -> Expression:
    return Expression(start=int(item["start"]), end=int(item["end"]),
                      formula=str(item["formula"]))


def _expr_to_json(expr: Expression) -> dict:
    return {"start": expr.start, "end": expr.end, "formula": expr.formula}


def _image_from_json(item: dict) -> ImageSpan:
    return ImageSpan(
        start=int(item["start"]),
        src=str(item["src"]),
        width=int(item.get("width", 0) or 0),
        height=int(item.get("height", 0) or 0),
    )


def _image_to_json(image: ImageSpan) -> dict:
    entry: dict = {"start": image.start, "src": image.src}
    if image.width:
        entry["width"] = image.width
    if image.height:
        entry["height"] = image.height
    return entry


def _video_from_json(item: dict) -> VideoSpan:
    return VideoSpan(
        start=int(item["start"]),
        src=str(item["src"]),
        width=int(item.get("width", 0) or 0),
        height=int(item.get("height", 0) or 0),
    )


def _video_to_json(video: VideoSpan) -> dict:
    entry: dict = {"start": video.start, "src": video.src}
    if video.width:
        entry["width"] = video.width
    if video.height:
        entry["height"] = video.height
    return entry


def _checkbox_from_json(item: dict) -> CheckboxSpan:
    return CheckboxSpan(start=int(item["start"]),
                        checked=bool(item.get("checked", False)))


def _checkbox_to_json(cb: CheckboxSpan) -> dict:
    entry: dict = {"start": cb.start}
    if cb.checked:
        entry["checked"] = True
    return entry


def _chart_from_json(item: dict) -> ChartSpan:
    return ChartSpan(start=int(item["start"]),
                     spec=spec_from_dict(item.get("spec", {})))


def _chart_to_json(chart: ChartSpan) -> dict:
    return {"start": chart.start, "spec": spec_to_dict(chart.spec)}


def _random_from_json(item: dict) -> RandomSpan:
    return RandomSpan(start=int(item["start"]),
                      spec=random_spec_from_dict(item.get("spec", {})))


def _random_to_json(rnd: RandomSpan) -> dict:
    return {"start": rnd.start, "spec": random_spec_to_dict(rnd.spec)}


def _music_from_json(item: dict) -> MusicSpan:
    return MusicSpan(
        start=int(item["start"]),
        src=str(item["src"]),
        width=int(item.get("width", 0) or 0),
        height=int(item.get("height", 0) or 0),
    )


def _music_to_json(music: MusicSpan) -> dict:
    entry: dict = {"start": music.start, "src": music.src}
    if music.width:
        entry["width"] = music.width
    if music.height:
        entry["height"] = music.height
    return entry


def _text_block_from_json(data: dict) -> TextBlock:
    links: list[Link] = []
    for item in data.get("links", []):
        try:
            links.append(_link_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    formats: list[FormatSpan] = []
    for item in data.get("formats", []):
        try:
            span = _format_from_json(item)
        except (KeyError, TypeError, ValueError):
            continue
        if not span.is_empty():
            formats.append(span)
    expressions: list[Expression] = []
    for item in data.get("expressions", []):
        try:
            expressions.append(_expr_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    images: list[ImageSpan] = []
    for item in data.get("images", []):
        try:
            images.append(_image_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    videos: list[VideoSpan] = []
    for item in data.get("videos", []):
        try:
            videos.append(_video_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    musics: list[MusicSpan] = []
    for item in data.get("musics", []):
        try:
            musics.append(_music_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    checkboxes: list[CheckboxSpan] = []
    for item in data.get("checkboxes", []):
        try:
            checkboxes.append(_checkbox_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    charts: list[ChartSpan] = []
    for item in data.get("charts", []):
        try:
            charts.append(_chart_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    randoms: list[RandomSpan] = []
    for item in data.get("randoms", []):
        try:
            randoms.append(_random_from_json(item))
        except (KeyError, TypeError, ValueError):
            continue
    return TextBlock(text=str(data.get("text", "")), links=links,
                     formats=formats, expressions=expressions, images=images,
                     videos=videos, musics=musics, checkboxes=checkboxes,
                     charts=charts, randoms=randoms)


def _text_block_to_json(block: TextBlock) -> dict:
    entry: dict = {"kind": "text", "text": block.text}
    if block.links:
        entry["links"] = [_link_to_json(lk) for lk in block.links]
    formats = [_format_to_json(fs) for fs in block.formats if not fs.is_empty()]
    if formats:
        entry["formats"] = formats
    if block.expressions:
        entry["expressions"] = [_expr_to_json(ex) for ex in block.expressions]
    if block.images:
        entry["images"] = [_image_to_json(im) for im in block.images]
    if block.videos:
        entry["videos"] = [_video_to_json(vi) for vi in block.videos]
    if block.musics:
        entry["musics"] = [_music_to_json(mu) for mu in block.musics]
    if block.checkboxes:
        entry["checkboxes"] = [_checkbox_to_json(cb) for cb in block.checkboxes]
    if block.charts:
        entry["charts"] = [_chart_to_json(ch) for ch in block.charts]
    if block.randoms:
        entry["randoms"] = [_random_to_json(rn) for rn in block.randoms]
    return entry


def _table_block_from_json(data: dict) -> TableBlock:
    rows = int(data.get("rows", 1))
    cols = int(data.get("cols", 1))
    widths = [float(w) for w in data.get("col_widths", [])]
    raw_cells = data.get("cells", [])
    cells: list[list[CellContent]] = []
    for r in range(rows):
        row_cells: list[CellContent] = []
        raw_row = raw_cells[r] if r < len(raw_cells) else []
        for c in range(cols):
            raw_cell = raw_row[c] if c < len(raw_row) else {}
            blocks = [_block_from_json(b) for b in raw_cell.get("blocks", [])]
            row_cells.append(CellContent(blocks=blocks))
        cells.append(row_cells)
    return TableBlock(name=str(data.get("name", "")), rows=rows, cols=cols,
                      col_widths=widths, cells=cells)


def _table_block_to_json(block: TableBlock) -> dict:
    return {
        "kind": "table",
        "name": block.name,
        "rows": block.rows,
        "cols": block.cols,
        "col_widths": list(block.col_widths),
        "cells": [
            [{"blocks": [_block_to_json(b) for b in cell.blocks]}
             for cell in row]
            for row in block.cells
        ],
    }


def _cell_content_from_json(data: dict) -> CellContent:
    blocks = [_block_from_json(b) for b in data.get("blocks", [])
              if isinstance(b, dict)]
    return CellContent(blocks=blocks)


def _cell_content_to_json(cell: CellContent) -> dict:
    return {"blocks": [_block_to_json(b) for b in cell.blocks]}


def _calendar_block_from_json(data: dict) -> CalendarBlock:
    entries: dict[str, CellContent] = {}
    raw = data.get("entries", {})
    if isinstance(raw, dict):
        for date, cell in raw.items():
            if isinstance(cell, dict):
                entries[str(date)] = _cell_content_from_json(cell)
    return CalendarBlock(
        year=int(data.get("year", 2000)),
        month=int(data.get("month", 1)),
        entries=entries,
        week_start=int(data.get("week_start", SUNDAY)),
        col_widths=[float(w) for w in data.get("col_widths", [])],
    )


def _calendar_block_to_json(block: CalendarBlock) -> dict:
    entry: dict = {
        "kind": "calendar",
        "year": block.year,
        "month": block.month,
        "week_start": block.week_start,
    }
    if block.col_widths:
        entry["col_widths"] = list(block.col_widths)
    entries = {date: _cell_content_to_json(cell)
               for date, cell in sorted(block.entries.items())
               if cell.blocks}
    if entries:
        entry["entries"] = entries
    return entry


def _block_from_json(data: dict) -> Block:
    kind = data.get("kind")
    if kind == "table":
        return _table_block_from_json(data)
    if kind == "calendar":
        return _calendar_block_from_json(data)
    return _text_block_from_json(data)


def _block_to_json(block: Block) -> dict:
    if isinstance(block, TableBlock):
        return _table_block_to_json(block)
    if isinstance(block, CalendarBlock):
        return _calendar_block_to_json(block)
    return _text_block_to_json(block)


class Page:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @property
    def name(self) -> str:
        """Human-facing page name: the file name without the extension."""
        return self.path.stem

    def exists(self) -> bool:
        return self.path.is_file()

    def read_document(self) -> PageDocument:
        raw = self.path.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return PageDocument(text=raw)  # legacy plain-text page
        if not isinstance(data, dict):
            return PageDocument(text=raw)
        # Version 2: an ordered list of blocks.
        if isinstance(data.get("blocks"), list):
            blocks = [_block_from_json(b) for b in data["blocks"]
                      if isinstance(b, dict)]
            return PageDocument(blocks=blocks or [TextBlock()])
        # Version 1: a single flat text + spans.
        if "text" in data:
            return PageDocument(blocks=[_text_block_from_json(data)])
        return PageDocument(text=raw)

    def write_document(self, doc: PageDocument) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": DOC_VERSION,
            "blocks": [_block_to_json(block) for block in doc.blocks],
        }
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    def rename(self, new_name: str) -> None:
        target = self.path.with_name(new_name + PAGE_SUFFIX)
        if target.exists():
            raise FileExistsError(target)
        self.path.rename(target)
        self.path = target

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)

    def __repr__(self) -> str:
        return f"Page({self.name!r})"


__all__ = ["Page", "PageDocument", "Link", "FormatSpan", "Expression",
           "TextBlock", "TableBlock", "CellContent", "Block", "cell_address",
           "ImageSpan", "IMAGE_CHAR", "VideoSpan", "VIDEO_CHAR",
           "MusicSpan", "MUSIC_CHAR", "CheckboxSpan", "CHECKBOX_UNCHECKED",
           "CHECKBOX_CHECKED", "ChartSpan", "ChartSpec", "CHART_CHAR",
           "spec_to_dict", "spec_from_dict", "RandomSpan", "RandomSpec",
           "RANDOM_CHAR", "random_spec_to_dict", "random_spec_from_dict",
           "CalendarBlock", "PAGE_SUFFIX", "DOC_VERSION"]
