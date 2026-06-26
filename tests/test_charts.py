"""Chart insert/extract + data resolution (offscreen Qt + matplotlib)."""

import pytest
from PySide6.QtGui import QTextImageFormat

from gui.tabs import PROP_CHART_KIND, PROP_CHART_SPEC
from page import ChartSpec, PageDocument, TextBlock, spec_from_dict
import json

pytestmark = pytest.mark.gui


def _chart_fragment(editor):
    block = editor.document().begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().boolProperty(PROP_CHART_KIND):
                return frag.charFormat()
            it += 1
        block = block.next()
    return None


def test_insert_and_extract_chart(editor):
    editor.set_document(PageDocument(blocks=[TextBlock(text="xs = [3, 1, 2]")]))
    editor.insert_chart(ChartSpec(kind="bar", source="vars", y_exprs=["xs"]))
    fmt = _chart_fragment(editor)
    assert fmt is not None
    spec = spec_from_dict(json.loads(fmt.stringProperty(PROP_CHART_SPEC)))
    assert spec.kind == "bar" and spec.y_exprs == ["xs"]


def test_chart_series_from_variables(editor):
    editor.set_document(PageDocument(blocks=[TextBlock(text="xs = [3, 1, 2]")]))
    series = editor._chart_series(ChartSpec(kind="bar", source="vars",
                                            y_exprs=["xs * 2"]))
    assert series and series[0][2] == [6, 2, 4]


def test_chart_extracts_to_document(editor):
    editor.set_document(PageDocument(blocks=[TextBlock(text="xs = [1, 2]")]))
    editor.insert_chart(ChartSpec(kind="graph", source="vars", y_exprs=["xs"]))
    charts = [ch for b in editor.to_document().blocks
              if isinstance(b, TextBlock) for ch in b.charts]
    assert len(charts) == 1 and charts[0].spec.kind == "graph"
