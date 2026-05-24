"""Notebook model: a directory that holds Cordage pages.

A Notebook is just a folder on disk; its pages are the ``.cordage`` files
inside it, possibly nested in subfolders (the notebook's folder structure).
Pure domain/persistence logic with no Qt dependency.

A page's identity for linking is its path relative to the notebook root,
posix style, without the .cordage suffix (e.g. ``Cooking/Recipe``). Renaming
a page or folder rewrites link targets across the whole notebook.
"""

from __future__ import annotations

import re
import shutil
from collections import Counter, deque
from pathlib import Path

from page import PAGE_SUFFIX, Page, PageDocument


class Notebook:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @property
    def name(self) -> str:
        """Notebook name: the folder name."""
        return self.path.name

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
            if not doc.links:
                continue
            delta = 0
            changed = False
            for link in sorted(doc.links, key=lambda lk: lk.start):
                link.start += delta
                link.end += delta
                if link.target != old_rel:
                    continue
                link.target = new_rel
                changed = True
                if old_name != new_name and doc.text[link.start:link.end] == old_name:
                    doc.text = (
                        doc.text[:link.start] + new_name + doc.text[link.end:]
                    )
                    shift = len(new_name) - (link.end - link.start)
                    link.end = link.start + len(new_name)
                    delta += shift
            if changed:
                other.write_document(doc)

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

        for other in self.pages():
            doc = other.read_document()
            changed = False
            for link in doc.links:
                if link.target == old_prefix:
                    link.target = new_prefix
                    changed = True
                elif link.target.startswith(old_prefix + "/"):
                    link.target = new_prefix + link.target[len(old_prefix):]
                    changed = True
            if changed:
                other.write_document(doc)

        folder.rename(new_folder)
        return new_folder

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
            count = len(pattern.findall(doc.text))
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
            matches = list(pattern.finditer(doc.text))
            if not matches:
                continue
            # Build the new text along with a per-position map from old -> new.
            pos_map = [0] * (len(doc.text) + 1)
            parts: list[str] = []
            cursor = 0
            last = 0
            for m in matches:
                for i in range(last, m.start()):
                    pos_map[i] = cursor + (i - last)
                parts.append(doc.text[last:m.start()])
                cursor += m.start() - last
                # Every char inside the match collapses to the replacement start.
                for i in range(m.start(), m.end()):
                    pos_map[i] = cursor
                parts.append(replacement)
                cursor += len(replacement)
                last = m.end()
            for i in range(last, len(doc.text) + 1):
                pos_map[i] = cursor + (i - last)
            parts.append(doc.text[last:])
            doc.text = "".join(parts)

            kept_links = []
            for link in doc.links:
                s, e = pos_map[link.start], pos_map[link.end]
                if s < e:
                    link.start, link.end = s, e
                    kept_links.append(link)
            doc.links = kept_links

            kept_fmts = []
            for span in doc.formats:
                s, e = pos_map[span.start], pos_map[span.end]
                if s < e:
                    span.start, span.end = s, e
                    kept_fmts.append(span)
            doc.formats = kept_fmts

            page.write_document(doc)
            total += len(matches)
        return total

    # ---- delete with link cleanup ------------------------------------

    def delete_page(self, page: Page) -> None:
        """Delete a page and drop any link that pointed at it (text stays)."""
        rel = self.rel_id(page.path)
        for other in self.pages():
            if other.path == page.path:
                continue
            doc = other.read_document()
            kept = [link for link in doc.links if link.target != rel]
            if len(kept) != len(doc.links):
                doc.links = kept
                other.write_document(doc)
        page.delete()

    def delete_folder(self, folder: Path | str) -> None:
        """Delete a folder and drop links that pointed inside it."""
        folder = Path(folder).resolve()
        prefix = folder.relative_to(self.path.resolve()).as_posix()
        for other in self.pages():
            if other.path.resolve().is_relative_to(folder):
                continue  # lives in the doomed folder anyway
            doc = other.read_document()
            kept = [
                link for link in doc.links
                if not (link.target == prefix
                        or link.target.startswith(prefix + "/"))
            ]
            if len(kept) != len(doc.links):
                doc.links = kept
                other.write_document(doc)
        shutil.rmtree(folder)

    def __repr__(self) -> str:
        return f"Notebook({self.name!r})"
