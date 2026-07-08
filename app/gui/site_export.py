"""Export a notebook to a static website.

Walks each page's :class:`PageDocument` and renders it to an HTML file that
mirrors the notebook's folder layout, with a navigation sidebar, working
internal/external links, and full fidelity for formatting, tables, checklists,
calendars, images, charts, video, and music. Read-only — the export is a
snapshot. No new dependencies: media use HTML5 ``<video>``/``<audio>``, charts
render to PNG via the existing matplotlib, and the preview uses stdlib
``http.server``.

Expression spans carry a ``data-formula`` attribute — the hook for a future
"variables as live inputs" mode.
"""

from __future__ import annotations

import functools
import html
import http.server
import shutil
import threading
from pathlib import Path

from page import (
    CalendarBlock, Expression, FormatSpan, Link, PageDocument, TableBlock,
    TextBlock, cell_address,
)
from page.arithmetic import evaluate, find_definitions
from page.calendar import iso_date, month_name, month_weeks, weekday_headers
from notebookmodel import ATTACHMENTS_DIR, Notebook

from gui import theme

CHARTS_DIR = "_charts"
_URL_SCHEMES = ("http://", "https://", "ftp://", "ftps://", "mailto:", "file://")


def _is_external_url(target: str) -> bool:
    return bool(target) and target.startswith(_URL_SCHEMES)


def _cell_text(cell) -> str:
    """A table cell's plain text (its own text blocks joined), for cell vars."""
    return "\n".join(b.text for b in cell.blocks
                     if isinstance(b, TextBlock)).strip()


def _rel_id(notebook: Notebook, page) -> str:
    """The page's notebook-relative id (posix, no extension) — also its link
    target and the basis for its output path."""
    return page.path.relative_to(notebook.path).with_suffix("").as_posix()


# ---- per-page render context ---------------------------------------------

class _Ctx:
    def __init__(self, notebook, doc, rel, out_dir, theme_name, sigil, degrees):
        self.notebook = notebook
        self.doc = doc
        self.rel = rel
        self.out = Path(out_dir)
        self.theme = theme_name
        self.sigil = sigil
        self.degrees = degrees
        self.prefix = "../" * rel.count("/")  # to reach the site root
        self.chart_n = 0
        self._env = None  # lazily built page variable env (for charts)

    def page_env(self) -> dict:
        """Variable env for resolving chart expressions: this page's `name = …`
        definitions and numeric table cells (`<sigil><Table>_<A1>`), with
        cross-page `name@page` refs resolved against other pages."""
        if self._env is None:
            self._env = self._doc_env(self.doc, self._resolver)
        return self._env

    def _doc_env(self, doc: PageDocument, resolver) -> dict:
        env: dict = {}
        for tb in doc.text_blocks():
            for _s, _e, name, rhs in find_definitions(tb.text, self.sigil):
                value = evaluate(rhs, env, resolver=resolver, degrees=self.degrees)
                env[name] = value if value is not None else 0
        env.update(self._table_cell_env(doc, env, resolver))
        return env

    def _table_cell_env(self, doc: PageDocument, env: dict, resolver) -> dict:
        """Publish each numeric table cell as ``<sigil><Table>_<A1>`` (mirrors
        the editor's cell variables; unnamed/duplicate tables fall back to
        ``TableN``). Calendars publish nothing."""
        out: dict = {}
        used: dict[str, int] = {}
        counter = [0]

        def name_for(table: TableBlock) -> str:
            raw = (table.name or "").strip()
            counter[0] += 1
            if not raw:
                raw = f"Table{counter[0]}"
            if raw in used:
                used[raw] += 1
                raw = f"{raw}_{used[raw]}"
            else:
                used[raw] = 0
            return raw

        def walk(blocks):
            for block in blocks:
                if not isinstance(block, TableBlock):
                    continue
                name = name_for(block)
                for r in range(block.rows):
                    for c in range(block.cols):
                        if r >= len(block.cells) or c >= len(block.cells[r]):
                            continue
                        text = _cell_text(block.cells[r][c])
                        if not text:
                            continue
                        value = evaluate(text, {**env, **out},
                                         resolver=resolver, degrees=self.degrees)
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            out[f"{self.sigil}{name}_{cell_address(r, c)}"] = value
                # descend into cells for nested tables (matches editor order)
                for row in block.cells:
                    for cell in row:
                        walk(cell.blocks)

        walk(doc.blocks)
        return out

    def _resolver(self, name: str, page_rel: str):
        """Resolve a cross-page ``name@page_rel`` reference: build the target
        page's env (definitions + table cells, without further cross-page to
        avoid cycles) and return the variable's value."""
        try:
            page = self.notebook.page_for_id(page_rel)
            if not page.exists():
                return None
            doc = page.read_document()
        except OSError:
            return None
        return self._doc_env(doc, None).get(name)


# ---- text-block rendering (offset spans -> HTML) --------------------------

def _style_css(fmt: FormatSpan | None) -> str:
    if fmt is None:
        return ""
    parts = []
    if fmt.bold:
        parts.append("font-weight:bold")
    if fmt.italic:
        parts.append("font-style:italic")
    deco = []
    if fmt.underline is True:
        deco.append("underline")
    if fmt.strikethrough:
        deco.append("line-through")
    if deco:
        parts.append("text-decoration:" + " ".join(deco))
    elif fmt.underline is False:
        parts.append("text-decoration:none")  # override a link's default underline
    if fmt.font_size:
        parts.append(f"font-size:{fmt.font_size:g}pt")
    if fmt.color:
        parts.append(f"color:{fmt.color}")
    if fmt.background:
        parts.append(f"background-color:{fmt.background}")
    return ";".join(parts)


def _link_href(target: str, ctx: _Ctx) -> str:
    if _is_external_url(target):
        return target
    return f"{ctx.prefix}{target}.html"


def _emit_run(text: str, fmt, link, expr_formula, ctx: _Ctx) -> str:
    inner = html.escape(text)
    css = _style_css(fmt)
    attrs = ""
    if css:
        attrs += f' style="{css}"'
    if expr_formula is not None:
        attrs += f' class="expr" data-formula="{html.escape(expr_formula, quote=True)}"'
    if attrs:
        inner = f"<span{attrs}>{inner}</span>"
    if link:
        href = html.escape(_link_href(link, ctx), quote=True)
        ext = ' target="_blank" rel="noopener"' if _is_external_url(link) else ""
        # A link to a page that doesn't exist renders as plain text.
        if not _is_external_url(link) and not ctx.notebook.page_for_id(link).exists():
            return inner
        inner = f'<a href="{href}"{ext}>{inner}</a>'
    return inner


def _fill(spans, n, value_of):
    """Per-character lookup array for a span list: ``arr[i]`` is
    ``value_of(span)`` for the span covering offset ``i``, else None."""
    arr = [None] * n
    for span in spans:
        v = value_of(span)
        for i in range(max(0, span.start), min(n, span.end)):
            arr[i] = v
    return arr


def _render_text_block(block: TextBlock, ctx: _Ctx) -> str:
    """One prose block → ``<p>`` paragraphs.

    Character-by-character walk over the block text: each char carries a
    (format, link, expression) triple from the per-character arrays below;
    consecutive chars with the same triple coalesce into one run, and each
    run becomes a single ``<span>``/``<a>``. Object chars (the U+FFFC
    placeholders and checkbox glyphs) are swapped for their HTML at their
    recorded offset."""
    text = block.text
    n = len(text)
    styles = _fill(block.formats, n, lambda f: f)
    links = _fill([lk for lk in block.links if lk.target], n, lambda lk: lk.target)
    exprs = _fill(block.expressions, n, lambda e: e.formula)
    objs: dict[int, str] = {}
    for im in block.images:
        objs[im.start] = _media_html("img", im, ctx)
    for vid in block.videos:
        objs[vid.start] = _media_html("video", vid, ctx)
    for mus in block.musics:
        objs[mus.start] = _media_html("audio", mus, ctx)
    for cb in block.checkboxes:
        checked = " checked" if cb.checked else ""
        objs[cb.start] = f'<input type="checkbox" disabled{checked}>'
    for ch in block.charts:
        objs[ch.start] = _chart_html(ch, ctx)
    for rn in block.randoms:
        objs[rn.start] = _random_html(rn)

    paragraphs: list[str] = []
    segs: list[str] = []
    run: list[str] = []
    run_fmt = run_link = run_expr = None
    have_run = False

    def flush():
        nonlocal run, have_run, run_fmt, run_link, run_expr
        if run:
            segs.append(_emit_run("".join(run), run_fmt, run_link, run_expr, ctx))
        run = []
        have_run = False
        run_fmt = run_link = run_expr = None

    for i, ch in enumerate(text):
        if ch == "\n":
            flush()
            paragraphs.append("".join(segs))
            segs = []
            continue
        if i in objs:
            flush()
            segs.append(objs[i])
            continue
        # id() compares FormatSpan identity: two adjacent spans with equal
        # styling still break the run, matching the stored span boundaries.
        key = (id(styles[i]), links[i], exprs[i])
        if not have_run or key != (id(run_fmt), run_link, run_expr):
            flush()
            run_fmt, run_link, run_expr = styles[i], links[i], exprs[i]
            have_run = True
        run.append(ch)
    flush()
    paragraphs.append("".join(segs))
    return "".join(f"<p>{p}</p>" if p else "<p><br></p>" for p in paragraphs)


# ---- media + charts -------------------------------------------------------

def _media_html(kind: str, span, ctx: _Ctx) -> str:
    src = html.escape(f"{ctx.prefix}{span.src}", quote=True)
    size = ""
    if getattr(span, "width", 0):
        size += f' width="{int(span.width)}"'
    if getattr(span, "height", 0):
        size += f' height="{int(span.height)}"'
    if kind == "img":
        return f'<img src="{src}"{size} alt="">'
    if kind == "video":
        return f'<video controls src="{src}"{size}></video>'
    return f'<audio controls src="{src}"></audio>'


def _random_html(rn) -> str:
    """A random tool exports as a static badge showing its last result (the
    export is a read-only snapshot; there's nothing to roll)."""
    spec = rn.spec
    label = spec.name or spec.kind
    result = spec.result or "not rolled"
    return (f'<span class="random" title="{html.escape(label, quote=True)}">'
            f'&#127922; {html.escape(result)}</span>')


def _chart_series(spec, ctx: _Ctx) -> list:
    if spec.source == "csv":
        if not spec.csv:
            return []
        from gui.chart_render import read_csv_columns
        try:
            _headers, cols = read_csv_columns(ctx.notebook.attachment_path(spec.csv))
        except OSError:
            return []
        x = cols.get(spec.x_col) if spec.x_col else None
        return [(name, x, cols[name]) for name in spec.y_cols if name in cols]
    env = ctx.page_env()
    x = None
    if spec.x_expr:
        xv = evaluate(spec.x_expr, env, resolver=ctx._resolver, degrees=ctx.degrees)
        if isinstance(xv, list):
            x = xv
    series = []
    for expr in spec.y_exprs:
        yv = evaluate(expr, env, resolver=ctx._resolver, degrees=ctx.degrees)
        if yv is None:
            continue
        series.append((expr, x, yv if isinstance(yv, list) else [yv]))
    return series


def _chart_html(chart, ctx: _Ctx) -> str:
    from gui.chart_render import render_chart
    spec = chart.spec
    image = render_chart(spec.kind, spec.title, spec.connect, spec.width,
                         spec.height, _chart_series(spec, ctx),
                         colors=theme.chart_colors(ctx.theme), dpr=2.0)
    ctx.chart_n += 1
    fname = f"{ctx.rel.replace('/', '_')}-{ctx.chart_n}.png"
    (ctx.out / CHARTS_DIR).mkdir(parents=True, exist_ok=True)
    image.save(str(ctx.out / CHARTS_DIR / fname))
    return (f'<img class="chart" src="{ctx.prefix}{CHARTS_DIR}/{fname}" '
            f'width="{spec.width}" height="{spec.height}" alt="{html.escape(spec.title)}">')


# ---- tables + calendars ---------------------------------------------------

def _render_table(table: TableBlock, ctx: _Ctx) -> str:
    cols = ""
    if table.col_widths and len(table.col_widths) == table.cols:
        cols = "<colgroup>" + "".join(
            f'<col style="width:{w:g}%">' for w in table.col_widths) + "</colgroup>"
    rows = []
    for r in range(table.rows):
        cells = []
        for c in range(table.cols):
            blocks = (table.cells[r][c].blocks
                      if r < len(table.cells) and c < len(table.cells[r]) else [])
            cells.append(f"<td>{_render_blocks(blocks, ctx)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    cap = f"<caption>{html.escape(table.name)}</caption>" if table.name else ""
    return f'<table class="grid">{cap}{cols}{"".join(rows)}</table>'


def _render_calendar(cal: CalendarBlock, ctx: _Ctx) -> str:
    head = "<tr>" + "".join(
        f"<th>{html.escape(h)}</th>" for h in weekday_headers(cal.week_start)) + "</tr>"
    rows = []
    for week in month_weeks(cal.year, cal.month, cal.week_start):
        tds = []
        for day in week:
            if day == 0:
                tds.append('<td class="pad"></td>')
                continue
            entry = cal.entries.get(iso_date(cal.year, cal.month, day))
            content = _render_blocks(entry.blocks, ctx) if entry else ""
            tds.append(f'<td><div class="daynum">{day}</div>{content}</td>')
        rows.append("<tr>" + "".join(tds) + "</tr>")
    cap = html.escape(f"{month_name(cal.month)} {cal.year}")
    return (f'<table class="calendar"><caption>{cap}</caption>'
            f"{head}{''.join(rows)}</table>")


def _render_blocks(blocks, ctx: _Ctx) -> str:
    out = []
    for block in blocks:
        if isinstance(block, TextBlock):
            out.append(_render_text_block(block, ctx))
        elif isinstance(block, TableBlock):
            out.append(_render_table(block, ctx))
        elif isinstance(block, CalendarBlock):
            out.append(_render_calendar(block, ctx))
    return "".join(out)


# ---- navigation sidebar + page shell --------------------------------------

def _nav_html(rels: list[str], current: str, prefix: str) -> str:
    tree: dict = {}
    for rel in rels:
        parts = rel.split("/")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = rel  # leaf -> full rel id

    def render(node: dict) -> str:
        items = []
        # folders (dict) before pages (str), each alphabetical
        for name in sorted(node, key=lambda k: (isinstance(node[k], str), k.lower())):
            val = node[name]
            if isinstance(val, dict):
                items.append(f"<li class='folder'><span>{html.escape(name)}</span>"
                             f"<ul>{render(val)}</ul></li>")
            else:
                cls = " class='current'" if val == current else ""
                href = html.escape(prefix + val + ".html", quote=True)
                items.append(f"<li><a href='{href}'{cls}>{html.escape(name)}</a></li>")
        return "".join(items)

    return f"<ul>{render(tree)}</ul>"


def _page_html(title: str, nb_name: str, nav: str, body: str, prefix: str) -> str:
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html.escape(title)}</title>"
        f'<link rel="stylesheet" href="{prefix}style.css"></head><body>'
        f'<nav class="sidebar"><div class="nbtitle">'
        f'<a href="{prefix}index.html">{html.escape(nb_name)}</a></div>{nav}</nav>'
        f"<main>{body}</main></body></html>"
    )


def _css(theme_name: str) -> str:
    pal = theme.palette(theme_name)
    ec = theme.editor_colors(theme_name)
    c = {
        "base": pal.base().color().name(),
        "text": pal.text().color().name(),
        "window": pal.window().color().name(),
        "wtext": pal.windowText().color().name(),
        "sel": pal.highlight().color().name(),
        "alt": pal.alternateBase().color().name(),
        "border": pal.mid().color().name(),
        "link": ec.link,
        "expr": ec.expression,
        "hl": ec.highlight,
    }
    return """
* {{ box-sizing: border-box; }}
body {{ margin: 0; display: flex; align-items: flex-start;
        background: {base}; color: {text};
        font-family: 'Segoe UI', system-ui, sans-serif; line-height: 1.5; }}
nav.sidebar {{ width: 250px; min-width: 250px; height: 100vh; overflow: auto;
               position: sticky; top: 0; padding: 12px 10px;
               background: {window}; color: {wtext}; }}
nav.sidebar .nbtitle {{ font-weight: bold; font-size: 1.1em; margin-bottom: 8px; }}
nav.sidebar a {{ color: {wtext}; text-decoration: none; display: block;
                 padding: 2px 6px; border-radius: 4px; }}
nav.sidebar a:hover {{ background: {alt}; }}
nav.sidebar a.current {{ background: {sel}; color: #fff; }}
nav.sidebar ul {{ list-style: none; padding-left: 12px; margin: 2px 0; }}
nav.sidebar .folder > span {{ font-weight: bold; opacity: 0.85;
                              display: block; padding: 2px 6px; }}
main {{ flex: 1; padding: 24px 32px; max-width: 900px; }}
main p {{ margin: 0 0 0.6em; }}
a {{ color: {link}; }}
.expr {{ color: {expr}; }}
.random {{ border: 1px solid {border}; border-radius: 6px; padding: 1px 8px;
           background: {alt}; white-space: nowrap; }}
table.grid, table.calendar {{ border-collapse: collapse; margin: 0.5em 0; }}
table.grid td, table.calendar td, table.calendar th {{
    border: 1px solid {border}; padding: 4px 8px; vertical-align: top; }}
table.calendar th {{ background: {alt}; }}
table.calendar td.pad {{ background: {alt}; }}
table.calendar .daynum {{ font-weight: bold; opacity: 0.7; font-size: 0.9em; }}
img, video {{ max-width: 100%; height: auto; }}
img.chart {{ border: 0; }}
input[type=checkbox] {{ margin-right: 6px; }}
""".format(**c)


# ---- top-level export -----------------------------------------------------

def export_site(notebook: Notebook, out_dir, theme_name: str = "dark",
                sigil: str = "", degrees: bool = False) -> int:
    """Render ``notebook`` to a static site under ``out_dir``. Returns the
    number of pages written."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pages = notebook.pages()
    rels = [_rel_id(notebook, p) for p in pages]
    nb_name = notebook.path.name

    (out / "style.css").write_text(_css(theme_name), encoding="utf-8")

    src_att = notebook.path / ATTACHMENTS_DIR
    if src_att.is_dir():
        shutil.copytree(src_att, out / ATTACHMENTS_DIR, dirs_exist_ok=True)

    for page, rel in zip(pages, rels):
        try:
            doc = page.read_document()
        except OSError:
            doc = PageDocument()
        ctx = _Ctx(notebook, doc, rel, out, theme_name, sigil, degrees)
        body = _render_blocks(doc.blocks, ctx)
        prefix = ctx.prefix
        nav = _nav_html(rels, rel, prefix)
        dest = out / (rel + ".html")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_page_html(page.name, nb_name, nav, body, prefix),
                        encoding="utf-8")

    home = notebook.home_page or (rels[0] if rels else "")
    target = html.escape(home + ".html", quote=True) if home else ""
    redirect = "" if not target else (
        f'<meta http-equiv="refresh" content="0; url={target}">'
        f'<p><a href="{target}">Open notebook</a></p>')
    (out / "index.html").write_text(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">{redirect}'
        f"<title>{html.escape(nb_name)}</title></head><body></body></html>",
        encoding="utf-8")
    return len(pages)


# ---- local preview server -------------------------------------------------

class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # silence request logging
        pass


class PreviewServer:
    """Serves an exported site on a local ephemeral port in a daemon thread."""

    def __init__(self) -> None:
        self._httpd = None
        self._thread: threading.Thread | None = None

    def start(self, directory) -> str:
        self.stop()
        handler = functools.partial(_QuietHandler, directory=str(directory))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        daemon=True)
        self._thread.start()
        return f"http://127.0.0.1:{port}/index.html"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
            self._thread = None


__all__ = ["export_site", "PreviewServer"]
