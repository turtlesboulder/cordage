"""The ``page`` package: the Page document model plus (later) its content
element types (table, chart, variable, ...) which live as sibling modules.

A page is stored as a small JSON document (our own format, deliberately not
Markdown): the page text plus a list of link spans over that text. Files
written before the JSON format are read as legacy plain text.

Pure domain/persistence logic with no Qt dependency.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

# The on-disk extension for every Cordage page. Single source of truth.
PAGE_SUFFIX = ".cordage"
DOC_VERSION = 1


@dataclass
class Link:
    """A link span over the page text.

    ``target`` is a page identity: the page's path relative to the notebook
    root, posix style, without the .cordage suffix. An empty ``target`` marks
    a span the user explicitly un-linked, so auto-linking leaves it alone.
    ``manual`` spans are user-created/edited and are never auto-removed.
    """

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
class PageDocument:
    text: str = ""
    links: list[Link] = field(default_factory=list)
    formats: list[FormatSpan] = field(default_factory=list)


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
        if not (isinstance(data, dict) and "text" in data):
            return PageDocument(text=raw)
        links = []
        for item in data.get("links", []):
            try:
                links.append(
                    Link(
                        start=int(item["start"]),
                        end=int(item["end"]),
                        target=str(item.get("target", "")),
                        manual=bool(item.get("manual", False)),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        formats = []
        for item in data.get("formats", []):
            try:
                fs = FormatSpan(
                    start=int(item["start"]),
                    end=int(item["end"]),
                    bold=bool(item.get("bold", False)),
                    italic=bool(item.get("italic", False)),
                    underline=(bool(item["underline"])
                               if "underline" in item else None),
                    strikethrough=bool(item.get("strikethrough", False)),
                    font_size=(float(item["font_size"])
                               if item.get("font_size") is not None else None),
                    color=(str(item["color"])
                           if item.get("color") is not None else None),
                    background=(str(item["background"])
                                if item.get("background") is not None else None),
                )
            except (KeyError, TypeError, ValueError):
                continue
            if not fs.is_empty():
                formats.append(fs)
        return PageDocument(text=str(data["text"]), links=links, formats=formats)

    def write_document(self, doc: PageDocument) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        format_payload = []
        for span in doc.formats:
            if span.is_empty():
                continue
            entry: dict = {"start": span.start, "end": span.end}
            if span.bold: entry["bold"] = True
            if span.italic: entry["italic"] = True
            if span.underline is not None: entry["underline"] = span.underline
            if span.strikethrough: entry["strikethrough"] = True
            if span.font_size is not None: entry["font_size"] = span.font_size
            if span.color is not None: entry["color"] = span.color
            if span.background is not None: entry["background"] = span.background
            format_payload.append(entry)
        payload = {
            "version": DOC_VERSION,
            "text": doc.text,
            "links": [
                {
                    "start": link.start,
                    "end": link.end,
                    "target": link.target,
                    "manual": link.manual,
                }
                for link in doc.links
            ],
            "formats": format_payload,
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


__all__ = ["Page", "PageDocument", "Link", "FormatSpan",
           "PAGE_SUFFIX", "DOC_VERSION"]
