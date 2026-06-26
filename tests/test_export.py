"""Website export: output structure, HTML fidelity, chart env, preview."""

import urllib.request

import pytest

from gui.site_export import export_site, PreviewServer, _Ctx, _chart_series
from page import (
    CalendarBlock, CellContent, ChartSpec, CheckboxSpan, FormatSpan, Link,
    PageDocument, TableBlock, TextBlock,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def rich_notebook(notebook, tmp_path):
    from PySide6.QtGui import QImage, QColor
    (notebook.path / "_attachments").mkdir(exist_ok=True)
    img = QImage(20, 10, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    img.save(str(notebook.path / "_attachments" / "p.png"))

    notebook.create_page("Other").write_document(
        PageDocument(blocks=[TextBlock(text="Other.")]))
    folder = notebook.create_folder(notebook.path, "Topics")
    notebook.create_page_at(folder, "Deep").write_document(
        PageDocument(blocks=[TextBlock(text="Deep.")]))

    text = "xs = [3, 1, 2]\nBold and Other and site\n☐ todo\n￼\n"
    home_blocks = [
        TextBlock(
            text=text,
            formats=[FormatSpan(text.index("Bold"), text.index("Bold") + 4,
                                bold=True, color="#ff0000")],
            links=[Link(text.index("Other"), text.index("Other") + 5, "Other", True),
                   Link(text.index("site"), text.index("site") + 4,
                        "https://example.com", True)],
            checkboxes=[CheckboxSpan(text.index("☐"), checked=False)],
            charts=[__import__("page").ChartSpan(
                text.index("￼"),
                ChartSpec(kind="bar", source="vars", y_exprs=["xs"]))],
        ),
        TableBlock(name="T", rows=1, cols=2, col_widths=[60.0, 40.0],
                   cells=[[CellContent(blocks=[TextBlock(text="A1")]),
                           CellContent(blocks=[TextBlock(text="B1")])]]),
        CalendarBlock(year=2026, month=6, entries={
            "2026-06-15": CellContent(blocks=[TextBlock(text="Dentist")])}),
    ]
    notebook.create_page("Home").write_document(PageDocument(blocks=home_blocks))
    notebook.home_page = "Home"
    return notebook


def test_export_structure_and_fidelity(rich_notebook, tmp_path):
    out = tmp_path / "site"
    count = export_site(rich_notebook, out, "dark")
    assert count == 3  # Home, Other, Topics/Deep
    for rel in ("Home.html", "Other.html", "Topics/Deep.html", "style.css",
                "index.html", "_attachments/p.png"):
        assert (out / rel).exists(), rel
    home = (out / "Home.html").read_text(encoding="utf-8")
    assert "font-weight:bold" in home and "color:#ff0000" in home
    assert 'href="Other.html"' in home
    assert 'href="https://example.com"' in home and 'target="_blank"' in home
    assert '<input type="checkbox" disabled>' in home
    assert '<table class="grid">' in home and "width:60%" in home
    assert '<table class="calendar">' in home and "Dentist" in home
    assert "class='current'" in home
    charts = list((out / "_charts").glob("*.png"))
    assert charts and charts[0].stat().st_size > 0
    assert '<img class="chart"' in home


def test_subfolder_relative_prefix(rich_notebook, tmp_path):
    out = tmp_path / "site"
    export_site(rich_notebook, out, "dark")
    deep = (out / "Topics" / "Deep.html").read_text(encoding="utf-8")
    assert 'href="../style.css"' in deep and "../Home.html" in deep


def test_index_redirects_home(rich_notebook, tmp_path):
    out = tmp_path / "site"
    export_site(rich_notebook, out, "dark")
    assert "Home.html" in (out / "index.html").read_text(encoding="utf-8")


def test_theme_css_differs(rich_notebook, tmp_path):
    dark = tmp_path / "d"
    light = tmp_path / "l"
    export_site(rich_notebook, dark, "dark")
    export_site(rich_notebook, light, "light")
    assert (dark / "style.css").read_text() != (light / "style.css").read_text()


def test_chart_env_table_cell_and_cross_page(notebook, tmp_path):
    notebook.create_page("Data").write_document(
        PageDocument(blocks=[TextBlock(text="series = [10, 20, 30]")]))
    table = TableBlock(name="T", rows=1, cols=3,
                       cells=[[CellContent(blocks=[TextBlock(text="5")]),
                               CellContent(blocks=[TextBlock(text="7")]),
                               CellContent(blocks=[TextBlock(text="9")])]])
    home = notebook.create_page("Home")
    home.write_document(PageDocument(blocks=[table]))
    ctx = _Ctx(notebook, home.read_document(), "Home", tmp_path, "dark", "", False)
    env = ctx.page_env()
    assert env["T_A1"] == 5 and env["T_C1"] == 9
    s1 = _chart_series(ChartSpec(source="vars", y_exprs=["T_A1 + T_B1 + T_C1"]), ctx)
    assert s1[0][2] == [21]
    s2 = _chart_series(ChartSpec(source="vars", y_exprs=["series@Data * T_A1"]), ctx)
    assert s2[0][2] == [50, 100, 150]


def test_preview_server(rich_notebook, tmp_path):
    out = tmp_path / "site"
    export_site(rich_notebook, out, "dark")
    srv = PreviewServer()
    url = srv.start(out)
    try:
        data = urllib.request.urlopen(url, timeout=5).read().decode("utf-8")
        assert "Home.html" in data
    finally:
        srv.stop()
