"""Tests for Notebook: structure, links, rename/delete, search/replace,
bookmarks, attachments (Qt-free)."""

from page import (
    CalendarBlock, CellContent, ImageSpan, Link, PageDocument, TableBlock,
    TextBlock,
)


def _linked(target, text="see X here", start=4, end=5):
    return PageDocument(blocks=[TextBlock(
        text=text, links=[Link(start, end, target, manual=True)])])


def test_remove_dead_links(notebook):
    notebook.create_page("Target")
    src = notebook.create_page("Src")
    # "to Target gone ext keep": Target[3,9) valid, gone[10,14) dead internal,
    # ext[15,18) external (kept), keep[19,23) suppressed (kept).
    src.write_document(PageDocument(blocks=[TextBlock(
        text="to Target gone ext keep",
        links=[Link(3, 9, "Target", manual=True),
               Link(10, 14, "Ghost", manual=True),
               Link(15, 18, "https://x.io", manual=True),
               Link(19, 23, "", manual=True)])]))

    assert notebook.remove_dead_links() == 1

    doc = notebook.page_for_id("Src").read_document()
    assert doc.blocks[0].text == "to Target gone ext keep"  # text untouched
    targets = sorted(lk.target for b in doc.text_blocks() for lk in b.links)
    assert targets == sorted(["Target", "https://x.io", ""])
    # Idempotent: a second pass finds nothing.
    assert notebook.remove_dead_links() == 0


def test_create_and_rel_id(notebook):
    p = notebook.create_page("Apple")
    assert notebook.rel_id(p.path) == "Apple"
    folder = notebook.create_folder(notebook.path, "Cooking")
    sub = notebook.create_page_at(folder, "Recipe")
    assert notebook.rel_id(sub.path) == "Cooking/Recipe"


def test_page_for_id_roundtrip(notebook):
    folder = notebook.create_folder(notebook.path, "F")
    notebook.create_page_at(folder, "Deep")
    assert notebook.page_for_id("F/Deep").exists()


def test_page_labels_disambiguate(notebook):
    notebook.create_page("Recipe")
    folder = notebook.create_folder(notebook.path, "Cooking")
    notebook.create_page_at(folder, "Recipe")
    labels = dict(notebook.page_labels())
    rels = set(labels.values())
    assert "Recipe" in rels and "Cooking/Recipe" in rels
    # collision is disambiguated -> the two labels differ
    assert len({lbl for lbl, _ in notebook.page_labels()}) == 2


def test_rename_page_rewrites_link_targets(notebook):
    a = notebook.create_page("A")
    notebook.create_page("Old")
    a.write_document(_linked("Old"))
    old = notebook.page_for_id("Old")
    notebook.rename_page(old, "New")
    targets = [lk.target for tb in notebook.page_for_id("A").read_document().text_blocks()
               for lk in tb.links]
    assert "New" in targets and "Old" not in targets


def test_rename_page_offset_shift_keeps_following_link_aligned(notebook):
    a = notebook.create_page("A")
    notebook.create_page("Old")
    notebook.create_page("Yonder")
    # "go Old then Yonder": link "Old"(3,6)->Old, link "Yonder"(12,18)->Yonder
    text = "go Old then Yonder"
    a.write_document(PageDocument(blocks=[TextBlock(text=text, links=[
        Link(3, 6, "Old", manual=True), Link(12, 18, "Yonder", manual=True)])]))
    notebook.rename_page(notebook.page_for_id("Old"), "Newer")  # "Old"->"Newer" (+2)
    doc = notebook.page_for_id("A").read_document()
    tb = doc.blocks[0]
    yon = [lk for lk in tb.links if lk.target == "Yonder"][0]
    assert tb.text[yon.start:yon.end] == "Yonder"  # still aligned after the +2 shift


def test_rename_folder_reprefixes_targets(notebook):
    a = notebook.create_page("A")
    folder = notebook.create_folder(notebook.path, "Cooking")
    notebook.create_page_at(folder, "Recipe")
    a.write_document(_linked("Cooking/Recipe", text="open Cooking/Recipe", start=5, end=19))
    notebook.rename_folder(folder, "Food")
    targets = [lk.target for tb in notebook.page_for_id("A").read_document().text_blocks()
               for lk in tb.links]
    assert "Food/Recipe" in targets


def test_delete_page_drops_link_entry_but_keeps_text(notebook):
    a = notebook.create_page("A")
    notebook.create_page("Gone")
    a.write_document(_linked("Gone", text="see Gone now", start=4, end=8))
    notebook.delete_page(notebook.page_for_id("Gone"))
    doc = notebook.page_for_id("A").read_document()
    assert "Gone" in doc.text                      # the words stay
    assert all(lk.target != "Gone" for lk in doc.blocks[0].links)  # the link is gone


def test_search_counts_across_prose_and_table_cells(notebook):
    table = TableBlock(name="T", rows=1, cols=1,
                       cells=[[CellContent(blocks=[TextBlock(text="apple")])]])
    notebook.create_page("P").write_document(
        PageDocument(blocks=[TextBlock(text="apple apple"), table]))
    results = dict(notebook.search("apple"))
    assert results.get("P") == 3  # two in prose + one in the cell


def test_replace_all_remaps_link_offsets(notebook):
    a = notebook.create_page("A")
    notebook.create_page("Target")
    # "xx WORD yy" with a link over "yy"; replacing WORD (4 chars) with a longer
    # string must shift the link so it still covers "yy".
    a.write_document(PageDocument(blocks=[TextBlock(
        text="xx WORD yy", links=[Link(8, 10, "Target", manual=True)])]))
    n = notebook.replace_all("WORD", "LONGERWORD")
    assert n == 1
    tb = notebook.page_for_id("A").read_document().blocks[0]
    link = tb.links[0]
    assert tb.text[link.start:link.end] == "yy"


def test_incoming_and_outgoing_links(notebook):
    a = notebook.create_page("A")
    b = notebook.create_page("B")
    a.write_document(_linked("B"))
    incoming = [notebook.rel_id(p.path) for p in notebook.incoming_links("B")]
    assert "A" in incoming
    outgoing = notebook.outgoing_links(notebook.page_for_id("A"))
    assert any(link.target == "B" for link, _target, _anchor in outgoing)


def test_bookmarks_add_remove_and_remap(notebook):
    notebook.create_page("Mark")
    notebook.add_bookmark("Mark")
    assert notebook.is_bookmarked("Mark") and "Mark" in notebook.bookmarks
    notebook.rename_page(notebook.page_for_id("Mark"), "Marked")
    assert "Marked" in notebook.bookmarks and "Mark" not in notebook.bookmarks
    notebook.delete_page(notebook.page_for_id("Marked"))
    assert "Marked" not in notebook.bookmarks
    notebook.add_bookmark("Marked") if False else None
    notebook.remove_bookmark("nope")  # no-op, no error


def test_attachments_dedup_reference_and_prune(notebook, tmp_path):
    src = tmp_path / "pic.png"
    src.write_bytes(b"\x89PNG fake")
    rel = notebook.add_attachment(str(src))
    assert rel == "_attachments/pic.png"
    # adding the already-copied file in place returns the same rel (no duplicate)
    again = notebook.add_attachment(str(notebook.attachment_path(rel)))
    assert again == rel
    # referenced by an image (incl. inside a calendar cell) -> kept by prune
    cal = CalendarBlock(year=2026, month=1, entries={"2026-01-03": CellContent(
        blocks=[TextBlock(text="￼", images=[ImageSpan(0, rel)])])})
    notebook.create_page("Img").write_document(PageDocument(blocks=[cal]))
    assert rel in notebook.referenced_attachments()
    # an unreferenced copy is pruned
    orphan = tmp_path / "orphan.png"
    orphan.write_bytes(b"x")
    orel = notebook.add_attachment(str(orphan))
    removed = notebook.prune_attachments()
    assert removed >= 1 and not notebook.attachment_path(orel).exists()
    assert notebook.attachment_path(rel).exists()  # the referenced one survives
