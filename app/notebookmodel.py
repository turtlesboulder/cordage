"""Notebook model: a directory that holds Cordage pages.

A Notebook is mostly just a folder on disk; its pages are the ``.cordage``
files inside it, possibly nested in subfolders (the notebook's folder
structure). Per-notebook settings live in ``CONFIG_FILE`` at the root, and
copies of inserted media in ``ATTACHMENTS_DIR``. Pure domain/persistence
logic with no Qt dependency.

A page's identity for linking is its path relative to the notebook root,
posix style, without the .cordage suffix (e.g. ``Cooking/Recipe``). Renaming
a page or folder rewrites link targets across the whole notebook.
"""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter, deque
from pathlib import Path

from page import PAGE_SUFFIX, Link, Page, PageDocument

# The notebook-specific settings file.
CONFIG_FILE = "cordage.json"
# Folder (at the notebook root) holding copies of inserted images / files.
ATTACHMENTS_DIR = "_attachments"

# Cross-page variable reference token inside a formula: ``name@page-rel-id``.
_AT_REF = re.compile(r"@([\w./-]+)")

# Link-target prefixes that denote an external URL rather than a page id (kept
# in sync with gui.tabs._URL_SCHEMES). Such links are never treated as "dead".
_EXTERNAL_SCHEMES = ("http://", "https://", "ftp://", "ftps://",
                     "mailto:", "file://")


def _is_external_link(target: str) -> bool:
    """True when a link target is an external URL, not an internal page id."""
    return bool(target) and target.startswith(_EXTERNAL_SCHEMES)


def _rewrite_at_refs(formula: str, remap) -> str:
    """Rewrite every ``@page-rel-id`` token in ``formula`` via ``remap(rel)``,
    so cross-page variable references follow a page/folder rename."""
    return _AT_REF.sub(lambda m: "@" + remap(m.group(1)), formula)


class Notebook:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._config: dict = self._load_config()

    @property
    def name(self) -> str:
        """Notebook name: the folder name."""
        return self.path.name

    # ---- per-notebook config -----------------------------------------

    def _config_path(self) -> Path:
        return self.path / CONFIG_FILE

    def _load_config(self) -> dict:
        path = self._config_path()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_config(self) -> None:
        try:
            self._config_path().write_text(
                json.dumps(self._config, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        except OSError:
            pass

    @property
    def home_page(self) -> str:
        """Link id of the notebook's home page (empty if none configured)."""
        value = self._config.get("home_page", "")
        return value if isinstance(value, str) else ""

    @home_page.setter
    def home_page(self, value: str) -> None:
        if value:
            self._config["home_page"] = value
        else:
            self._config.pop("home_page", None)
        self._save_config()

    @property
    def bookmarks(self) -> list[str]:
        """Link ids of bookmarked pages, in the order they were added."""
        value = self._config.get("bookmarks", [])
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, str) and v]

    def is_bookmarked(self, rel: str) -> bool:
        return rel in self.bookmarks

    def add_bookmark(self, rel: str) -> None:
        if not rel:
            return
        marks = self.bookmarks
        if rel not in marks:
            marks.append(rel)
            self._config["bookmarks"] = marks
            self._save_config()

    def remove_bookmark(self, rel: str) -> None:
        marks = [m for m in self.bookmarks if m != rel]
        if marks != self.bookmarks:
            if marks:
                self._config["bookmarks"] = marks
            else:
                self._config.pop("bookmarks", None)
            self._save_config()

    def _remap_bookmarks(self, remap) -> None:
        """Rewrite every bookmark through ``remap(rel) -> rel | None`` (None
        drops the entry). Saves only when something changed."""
        old = self.bookmarks
        new = [r for r in (remap(m) for m in old) if r]
        if new != old:
            if new:
                self._config["bookmarks"] = new
            else:
                self._config.pop("bookmarks", None)
            self._save_config()

    @classmethod
    def create(cls, path: Path | str) -> "Notebook":
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        return cls(path)

    @classmethod
    def open(cls, path: Path | str) -> "Notebook":
        path = Path(path)
        if not path.is_dir():
            raise NotADirectoryError(path)
        return cls(path)

    # ---- identity helpers --------------------------------------------

    def rel_id(self, path: Path | str) -> str:
        """The link identity for a page path: posix relative path, no suffix."""
        rel = Path(path).resolve().relative_to(self.path.resolve())
        return rel.with_suffix("").as_posix()

    def page_for_id(self, rel: str) -> Page:
        return Page(self.path / (rel + PAGE_SUFFIX))

    # ---- attachments (images, ...) -----------------------------------

    def add_attachment(self, source: Path | str) -> str:
        """Copy a file (e.g. an image) into the notebook's ``_attachments``
        folder and return its notebook-relative posix path. The name is made
        unique if it already exists. A file that is *already* inside this
        notebook's attachments folder is referenced in place (no copy). The
        attachments folder is not a page folder, so it never appears in
        ``pages()``."""
        source = Path(source).resolve()
        dest_dir = (self.path / ATTACHMENTS_DIR).resolve()
        # Already an attachment of this notebook — reuse it as-is.
        if source.parent == dest_dir and source.exists():
            return source.relative_to(self.path.resolve()).as_posix()
        dest_dir.mkdir(parents=True, exist_ok=True)
        stem, suffix = source.stem, source.suffix
        candidate = dest_dir / source.name
        counter = 1
        while candidate.exists():
            candidate = dest_dir / f"{stem}-{counter}{suffix}"
            counter += 1
        shutil.copyfile(source, candidate)
        return candidate.resolve().relative_to(self.path.resolve()).as_posix()

    def attachment_path(self, rel: str) -> Path:
        """Absolute path of a stored attachment from its notebook-relative id."""
        return self.path / rel

    def referenced_attachments(self) -> set[str]:
        """Every attachment rel-id referenced by any page (image srcs today)."""
        used: set[str] = set()
        for page in self.pages():
            try:
                doc = page.read_document()
            except OSError:
                continue
            for block in doc.text_blocks():
                for image in block.images:
                    used.add(image.src)
                for video in block.videos:
                    used.add(video.src)
                for music in block.musics:
                    used.add(music.src)
                for chart in block.charts:
                    if chart.spec.csv:
                        used.add(chart.spec.csv)
        return used

    def prune_attachments(self) -> int:
        """Delete files in ``_attachments`` that no page references. Returns the
        number removed. Callers should flush unsaved edits first so references
        are current."""
        dest_dir = self.path / ATTACHMENTS_DIR
        if not dest_dir.is_dir():
            return 0
        used = self.referenced_attachments()
        removed = 0
        for item in dest_dir.iterdir():
            if not item.is_file():
                continue
            rel = item.resolve().relative_to(self.path.resolve()).as_posix()
            if rel not in used:
                item.unlink(missing_ok=True)
                removed += 1
        return removed

    # ---- listing ------------------------------------------------------

    def pages(self) -> list[Page]:
        """Every page, recursing into subfolders, sorted by path."""
        return [Page(p) for p in sorted(self.path.rglob(f"*{PAGE_SUFFIX}"))]

    def pages_bfs(self) -> list[Page]:
        """Every page in breadth-first folder order (shallower folders first)."""
        result: list[Page] = []
        queue: deque[Path] = deque([self.path])
        while queue:
            folder = queue.popleft()
            entries = sorted(folder.iterdir(), key=lambda p: p.name)
            for entry in entries:
                if entry.is_file() and entry.suffix == PAGE_SUFFIX:
                    result.append(Page(entry))
            for entry in entries:
                if entry.is_dir():
                    queue.append(entry)
        return result

    def name_index_from(self, from_path: Path | str) -> dict[str, str]:
        """Map page name -> link id, as seen from ``from_path``.

        Pages in the same folder (siblings) win; the rest fill in
        breadth-first. This makes a bare name link to the nearest page of
        that name rather than always the shallowest one.
        """
        index: dict[str, str] = {}
        folder = Path(from_path).parent
        for entry in sorted(folder.glob(f"*{PAGE_SUFFIX}"), key=lambda p: p.name):
            index.setdefault(entry.stem, self.rel_id(entry))
        for page in self.pages_bfs():
            index.setdefault(page.name, self.rel_id(page.path))
        return index

    def page_labels(self) -> list[tuple[str, str]]:
        """(label, link id) for every page, alphabetical. Labels that would
        collide on name are shown with their folder path (e.g. Recipes/Cake)."""
        pages = self.pages()
        counts = Counter(p.name for p in pages)
        items = [
            (p.name if counts[p.name] == 1 else self.rel_id(p.path),
             self.rel_id(p.path))
            for p in pages
        ]
        items.sort(key=lambda item: item[0].lower())
        return items

    def page(self, name: str, subdir: str | None = None) -> Page:
        parent = self.path / subdir if subdir else self.path
        return Page(parent / (name + PAGE_SUFFIX))

    def page_at(self, path: Path | str) -> Page:
        return Page(Path(path))

    def has_page(self, name: str, subdir: str | None = None) -> bool:
        return self.page(name, subdir).exists()

    # ---- creation -----------------------------------------------------

    def create_page(self, name: str, subdir: str | None = None) -> Page:
        page = self.page(name, subdir)
        if page.exists():
            raise FileExistsError(page.path)
        page.write_document(PageDocument())
        return page

    def create_page_at(self, folder: Path | str, name: str) -> Page:
        page = Page(Path(folder) / (name + PAGE_SUFFIX))
        if page.exists():
            raise FileExistsError(page.path)
        page.write_document(PageDocument())
        return page

    def create_folder(self, parent: Path | str, name: str) -> Path:
        target = Path(parent) / name
        if target.exists():
            raise FileExistsError(target)
        target.mkdir(parents=True)
        return target

    # ---- rename with link propagation --------------------------------

    def rename_page(self, page: Page, new_name: str) -> Page:
        """Rename a page and update every link in the notebook that targets it.

        Links whose visible text is exactly the old page name are retitled to
        the new name (auto-links); links keep pointing at the page regardless.
        """
        old_rel = self.rel_id(page.path)
        new_path = page.path.with_name(new_name + PAGE_SUFFIX)
        if new_path.exists():
            raise FileExistsError(new_path)
        new_rel = (new_path.resolve().relative_to(self.path.resolve())
                   .with_suffix("").as_posix())
        old_name = page.name

        for other in self.pages():
            doc = other.read_document()
            changed = False
            for block in doc.text_blocks():
                # Re-point links at the renamed page, collecting retitle text
                # replacements for any link whose visible text was the old name.
                repls: list[tuple[int, int, str]] = []
                for link in block.links:
                    if link.target != old_rel:
                        continue
                    link.target = new_rel
                    changed = True
                    if (old_name != new_name
                            and block.text[link.start:link.end] == old_name):
                        repls.append((link.start, link.end, new_name))
                # Re-point cross-page variable references (name@rel) in formulas.
                for expr in block.expressions:
                    new_formula = _rewrite_at_refs(
                        expr.formula,
                        lambda rel: new_rel if rel == old_rel else rel)
                    if new_formula != expr.formula:
                        expr.formula = new_formula
                        changed = True
                # Apply retitles once, remapping all spans (links, formats,
                # expressions) together so offsets stay aligned.
                if repls:
                    repls.sort()
                    self._remap_block_spans(block, repls)
            if changed:
                other.write_document(doc)

        if self.home_page == old_rel:
            self.home_page = new_rel
        self._remap_bookmarks(lambda r: new_rel if r == old_rel else r)
        page.rename(new_name)
        return page

    def rename_folder(self, folder: Path | str, new_name: str) -> Path:
        """Rename a folder and re-point any link targets that lived inside it."""
        folder = Path(folder)
        old_prefix = (folder.resolve().relative_to(self.path.resolve())
                      .as_posix())
        new_folder = folder.with_name(new_name)
        if new_folder.exists():
            raise FileExistsError(new_folder)
        new_prefix = (new_folder.resolve().relative_to(self.path.resolve())
                      .as_posix())

        def remap_rel(rel: str) -> str:
            if rel == old_prefix:
                return new_prefix
            if rel.startswith(old_prefix + "/"):
                return new_prefix + rel[len(old_prefix):]
            return rel

        for other in self.pages():
            doc = other.read_document()
            changed = False
            for block in doc.text_blocks():
                for link in block.links:
                    new_target = remap_rel(link.target)
                    if new_target != link.target:
                        link.target = new_target
                        changed = True
                for expr in block.expressions:
                    new_formula = _rewrite_at_refs(expr.formula, remap_rel)
                    if new_formula != expr.formula:
                        expr.formula = new_formula
                        changed = True
            if changed:
                other.write_document(doc)

        folder.rename(new_folder)
        home = self.home_page
        if home == old_prefix:
            self.home_page = new_prefix
        elif home.startswith(old_prefix + "/"):
            self.home_page = new_prefix + home[len(old_prefix):]
        self._remap_bookmarks(remap_rel)
        return new_folder

    # ---- link reports ------------------------------------------------

    def incoming_links(self, target_rel: str) -> list[Page]:
        """Pages whose document has at least one link pointing at ``target_rel``."""
        if not target_rel:
            return []
        result: list[Page] = []
        for page in self.pages():
            if self.rel_id(page.path) == target_rel:
                continue
            doc = page.read_document()
            if any(link.target == target_rel
                   for tb in doc.text_blocks() for link in tb.links):
                result.append(page)
        return result

    def outgoing_links(self, page: Page
                       ) -> list[tuple[Link, "Page | None", str]]:
        """Every (non-suppressed) link on ``page`` as (link, target Page or
        None if it no longer exists, anchor text). Anchor text is sliced from
        the link's own block, so links inside table cells read correctly."""
        doc = page.read_document()
        out: list[tuple[Link, Page | None, str]] = []
        for tb in doc.text_blocks():
            for link in tb.links:
                if link.suppressed:
                    continue
                target = self.page_for_id(link.target) if link.target else None
                exists = target is not None and target.exists()
                out.append((link, target if exists else None,
                            tb.text[link.start:link.end]))
        return out

    def link_graph(self) -> tuple[list[str], set[tuple[str, str]]]:
        """The notebook's page-link graph: ``(nodes, edges)`` where nodes is
        every page's rel id (so unlinked pages still appear) and edges is the
        deduplicated set of ``(source_rel, target_rel)`` pairs over every
        internal link whose target page exists. Suppressed spans, external
        URLs, dead links, and self-links are skipped."""
        nodes = [self.rel_id(p.path) for p in self.pages()]
        node_set = set(nodes)
        edges: set[tuple[str, str]] = set()
        for rel in nodes:
            doc = self.page_for_id(rel).read_document()
            for tb in doc.text_blocks():
                for link in tb.links:
                    target = link.target
                    if (link.suppressed or _is_external_link(target)
                            or target == rel or target not in node_set):
                        continue
                    edges.add((rel, target))
        return nodes, edges

    def remove_dead_links(self) -> int:
        """Strip links whose internal target no longer resolves to an existing
        page, across every page (prose and table/calendar cells). The anchor
        text is left in place; only the link metadata is dropped. Suppressed
        spans (explicit un-links) and external URLs are kept. Returns the
        number of links removed."""
        removed = 0
        for page in self.pages():
            doc = page.read_document()
            changed = False
            for tb in doc.text_blocks():
                if not tb.links:
                    continue
                kept = [link for link in tb.links if not self._is_dead_link(link)]
                if len(kept) != len(tb.links):
                    removed += len(tb.links) - len(kept)
                    tb.links = kept
                    changed = True
            if changed:
                page.write_document(doc)
        return removed

    def _is_dead_link(self, link: Link) -> bool:
        """A non-suppressed, internal link whose target page no longer exists."""
        if link.suppressed or _is_external_link(link.target):
            return False
        return not self.page_for_id(link.target).exists()

    # ---- search ------------------------------------------------------

    @staticmethod
    def _query_pattern(query: str, case_sensitive: bool,
                       whole_word: bool) -> re.Pattern:
        flags = 0 if case_sensitive else re.IGNORECASE
        body = re.escape(query)
        if whole_word:
            body = r"(?<!\w)" + body + r"(?!\w)"
        return re.compile(body, flags)

    def search(self, query: str, *, case_sensitive: bool = True,
               whole_word: bool = False) -> list[tuple[str, int]]:
        """Return [(link id, match count)] for every page that contains the
        query at least once."""
        if not query:
            return []
        pattern = self._query_pattern(query, case_sensitive, whole_word)
        results: list[tuple[str, int]] = []
        for page in self.pages():
            doc = page.read_document()
            # Count across all text (prose + table cells).
            count = len(pattern.findall(doc.full_text()))
            if count:
                results.append((self.rel_id(page.path), count))
        return results

    def replace_all(self, query: str, replacement: str, *,
                    case_sensitive: bool = True,
                    whole_word: bool = False) -> int:
        """Replace every occurrence of ``query`` with ``replacement`` across
        every page. Link and format span offsets are remapped so they still
        line up with their text after the rewrite. Returns total replacements."""
        if not query:
            return 0
        pattern = self._query_pattern(query, case_sensitive, whole_word)
        total = 0
        for page in self.pages():
            doc = page.read_document()
            changed = 0
            # Each text block (prose or table cell) carries its own block-local
            # text and spans, so remap each independently.
            for block in doc.text_blocks():
                changed += self._replace_in_block(block, pattern, replacement)
            if changed:
                page.write_document(doc)
                total += changed
        return total

    @staticmethod
    def _remap_block_spans(block, repls: list[tuple[int, int, str]]) -> None:
        """Apply explicit ``(start, end, new_text)`` replacements to a
        TextBlock's text and remap all of its link/format/expression offsets
        via a per-character pos_map. ``repls`` must be sorted and
        non-overlapping. A replaced span's end maps to just past the new text,
        so a retitled link's extent grows/shrinks to cover the new text."""
        if not repls:
            return
        pos_map = [0] * (len(block.text) + 1)
        parts: list[str] = []
        cursor = 0
        last = 0
        for s, e, new_text in repls:
            for i in range(last, s):
                pos_map[i] = cursor + (i - last)
            parts.append(block.text[last:s])
            cursor += s - last
            for i in range(s, e):
                pos_map[i] = cursor
            parts.append(new_text)
            cursor += len(new_text)
            last = e
        for i in range(last, len(block.text) + 1):
            pos_map[i] = cursor + (i - last)
        parts.append(block.text[last:])
        block.text = "".join(parts)

        Notebook._remap_spans(block, pos_map)

    @staticmethod
    def _remap_spans(block, pos_map) -> None:
        """Shift a block's spans through ``pos_map``. Ranged spans (links,
        formats, expressions) keep [start, end); single-position object spans
        (images, videos, musics, checkboxes — one U+FFFC/glyph char) keep
        ``start`` only."""
        def remap_ranged(spans):
            kept = []
            for sp in spans:
                s, e = pos_map[sp.start], pos_map[sp.end]
                if s < e:
                    sp.start, sp.end = s, e
                    kept.append(sp)
            return kept

        def remap_points(spans):
            for sp in spans:
                sp.start = pos_map[sp.start]
            return spans

        block.links = remap_ranged(block.links)
        block.formats = remap_ranged(block.formats)
        block.expressions = remap_ranged(block.expressions)
        remap_points(block.images)
        remap_points(block.videos)
        remap_points(block.musics)
        remap_points(block.checkboxes)
        remap_points(block.charts)
        remap_points(block.randoms)

    @staticmethod
    def _replace_in_block(block, pattern: re.Pattern, replacement: str) -> int:
        """Replace matches in one TextBlock, remapping its link/format span
        offsets via a per-character pos_map. Returns the number of matches."""
        matches = list(pattern.finditer(block.text))
        if not matches:
            return 0
        pos_map = [0] * (len(block.text) + 1)
        parts: list[str] = []
        cursor = 0
        last = 0
        for m in matches:
            for i in range(last, m.start()):
                pos_map[i] = cursor + (i - last)
            parts.append(block.text[last:m.start()])
            cursor += m.start() - last
            for i in range(m.start(), m.end()):
                pos_map[i] = cursor
            parts.append(replacement)
            cursor += len(replacement)
            last = m.end()
        for i in range(last, len(block.text) + 1):
            pos_map[i] = cursor + (i - last)
        parts.append(block.text[last:])
        block.text = "".join(parts)
        Notebook._remap_spans(block, pos_map)
        return len(matches)

    # ---- delete with link cleanup ------------------------------------

    def delete_page(self, page: Page) -> None:
        """Delete a page and drop any link that pointed at it (text stays)."""
        rel = self.rel_id(page.path)
        for other in self.pages():
            if other.path == page.path:
                continue
            doc = other.read_document()
            changed = False
            for block in doc.text_blocks():
                kept = [link for link in block.links if link.target != rel]
                if len(kept) != len(block.links):
                    block.links = kept
                    changed = True
            if changed:
                other.write_document(doc)
        if self.home_page == rel:
            self.home_page = ""
        self._remap_bookmarks(lambda r: None if r == rel else r)
        page.delete()

    def delete_folder(self, folder: Path | str) -> None:
        """Delete a folder and drop links that pointed inside it."""
        folder = Path(folder).resolve()
        prefix = folder.relative_to(self.path.resolve()).as_posix()
        for other in self.pages():
            if other.path.resolve().is_relative_to(folder):
                continue  # lives in the doomed folder anyway
            doc = other.read_document()
            changed = False
            for block in doc.text_blocks():
                kept = [
                    link for link in block.links
                    if not (link.target == prefix
                            or link.target.startswith(prefix + "/"))
                ]
                if len(kept) != len(block.links):
                    block.links = kept
                    changed = True
            if changed:
                other.write_document(doc)
        home = self.home_page
        if home == prefix or home.startswith(prefix + "/"):
            self.home_page = ""
        self._remap_bookmarks(
            lambda r: None if r == prefix or r.startswith(prefix + "/") else r)
        shutil.rmtree(folder)

    def __repr__(self) -> str:
        return f"Notebook({self.name!r})"
