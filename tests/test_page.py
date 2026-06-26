"""Tests for the page document model + JSON (de)serialization (Qt-free)."""

import json

from page import (
    CalendarBlock, CellContent, ChartSpan, ChartSpec, CheckboxSpan, Expression,
    FormatSpan, ImageSpan, Link, MusicSpan, Page, PageDocument, TableBlock,
    TextBlock, VideoSpan,
)


def _roundtrip(tmp_path, doc):
    p = Page(tmp_path / "x.cordage")
    p.write_document(doc)
    return p.read_document()


def test_text_block_all_spans_roundtrip(tmp_path):
    block = TextBlock(
        text="Bold link ￼ ☐ x",
        links=[Link(0, 4, "Other", manual=True),
               Link(5, 9, "https://e.com", manual=True)],
        formats=[FormatSpan(0, 4, bold=True, color="#ff0000")],
        expressions=[Expression(14, 15, "x")],
        images=[ImageSpan(10, "_attachments/i.png", 40, 30)],
        checkboxes=[CheckboxSpan(12, checked=True)],
    )
    doc = PageDocument(blocks=[block])
    assert _roundtrip(tmp_path, doc) == doc


def test_video_music_chart_roundtrip(tmp_path):
    block = TextBlock(
        text="￼￼￼",
        videos=[VideoSpan(0, "_attachments/v.mp4", 480, 270)],
        musics=[MusicSpan(1, "_attachments/a.mp3")],
        charts=[ChartSpan(2, ChartSpec(kind="bar", source="vars",
                                       y_exprs=["xs"]))],
    )
    doc = PageDocument(blocks=[block])
    assert _roundtrip(tmp_path, doc) == doc


def test_nested_table_roundtrip(tmp_path):
    inner = TableBlock(name="Inner", rows=1, cols=1,
                       cells=[[CellContent(blocks=[TextBlock(text="z")])]])
    table = TableBlock(
        name="Budget", rows=2, cols=2, col_widths=[60.0, 40.0],
        cells=[
            [CellContent(blocks=[TextBlock(text="5")]),
             CellContent(blocks=[TextBlock(text="hi", formats=[FormatSpan(0, 2, italic=True)])])],
            [CellContent(blocks=[inner]), CellContent(blocks=[TextBlock(text="")])],
        ])
    doc = PageDocument(blocks=[TextBlock(text="t"), table])
    assert _roundtrip(tmp_path, doc) == doc


def test_calendar_roundtrip_and_json_shape(tmp_path):
    cal = CalendarBlock(year=2026, month=6, week_start=6, col_widths=[],
                        entries={"2026-06-15": CellContent(
                            blocks=[TextBlock(text="Dentist")])})
    doc = PageDocument(blocks=[cal])
    p = Page(tmp_path / "c.cordage")
    p.write_document(doc)
    raw = json.loads((tmp_path / "c.cordage").read_text(encoding="utf-8"))
    assert raw["version"] == 2
    cj = raw["blocks"][0]
    assert cj["kind"] == "calendar" and cj["entries"]["2026-06-15"]
    assert p.read_document() == doc


def test_legacy_plain_text_loads(tmp_path):
    path = tmp_path / "legacy.cordage"
    path.write_text("just some plain text", encoding="utf-8")
    doc = Page(path).read_document()
    assert doc.text == "just some plain text"
    assert isinstance(doc.blocks[0], TextBlock)


def test_v1_flat_loads(tmp_path):
    path = tmp_path / "v1.cordage"
    path.write_text(json.dumps({
        "text": "hi there",
        "links": [{"start": 0, "end": 2, "target": "Page", "manual": True}],
    }), encoding="utf-8")
    doc = Page(path).read_document()
    assert doc.text == "hi there" and doc.links[0].target == "Page"


def test_text_blocks_and_full_text_descend(tmp_path):
    table = TableBlock(name="T", rows=1, cols=1,
                       cells=[[CellContent(blocks=[TextBlock(text="cell")])]])
    cal = CalendarBlock(year=2026, month=1, entries={
        "2026-01-02": CellContent(blocks=[TextBlock(text="note")])})
    doc = PageDocument(blocks=[TextBlock(text="top"), table, cal])
    texts = {tb.text for tb in doc.text_blocks()}
    assert {"top", "cell", "note"} <= texts
    full = doc.full_text()
    assert "top" in full and "cell" in full and "note" in full


def test_empty_spans_omitted_on_write(tmp_path):
    # a format span carrying no attributes is dropped
    doc = PageDocument(blocks=[TextBlock(text="abc", formats=[FormatSpan(0, 3)])])
    raw = json.loads(_write_raw(tmp_path, doc))
    assert "formats" not in raw["blocks"][0]


def test_proxy_properties():
    doc = PageDocument(text="hi", links=[Link(0, 2, "P", True)])
    assert doc.text == "hi" and doc.links[0].target == "P"
    doc.text = "bye"
    assert doc.blocks[0].text == "bye"


def _write_raw(tmp_path, doc):
    p = Page(tmp_path / "raw.cordage")
    p.write_document(doc)
    return (tmp_path / "raw.cordage").read_text(encoding="utf-8")
