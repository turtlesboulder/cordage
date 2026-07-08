"""Notebook graph: Notebook.link_graph (domain), ForceLayout, GraphDialog."""

import pytest

from page import Link, PageDocument, TextBlock


def _doc(text: str, links: list[Link]) -> PageDocument:
    return PageDocument(blocks=[TextBlock(text=text, links=links)])


@pytest.fixture
def linked_notebook(notebook, make_page):
    """A: links to B (plus a suppressed span, an external URL, a dead link,
    and a self-link). B: links back to A. C: orphan."""
    make_page("A", _doc(
        "B nolink http dead self",
        [Link(0, 1, "B", True),
         Link(2, 8, "", True),                       # suppressed
         Link(9, 13, "https://example.com", True),   # external
         Link(14, 18, "Gone", True),                 # dead
         Link(19, 23, "A", True)]))                  # self
    make_page("B", _doc("A", [Link(0, 1, "A", True)]))
    make_page("C")
    return notebook


def test_link_graph_nodes_and_edges(linked_notebook):
    nodes, edges = linked_notebook.link_graph()
    assert sorted(nodes) == ["A", "B", "C"]  # orphan C is still a node
    assert edges == {("A", "B"), ("B", "A")}


def test_link_graph_dedupes_repeat_links(notebook, make_page):
    make_page("A", _doc("B B", [Link(0, 1, "B", True), Link(2, 3, "B", True)]))
    make_page("B")
    _, edges = notebook.link_graph()
    assert edges == {("A", "B")}


def test_force_layout_settles_and_is_deterministic():
    from gui.graph import ForceLayout

    nodes = ["A", "B", "C", "D"]
    edges = {("A", "B"), ("B", "C")}
    a, b = ForceLayout(nodes, edges), ForceLayout(nodes, edges)
    while not a.done:
        a.step()
        b.step()
    assert a.positions == b.positions  # same seed, same shape
    # Linked nodes end up closer together than unlinked ones.
    def dist(layout, x, y):
        (x1, y1), (x2, y2) = layout.positions[x], layout.positions[y]
        return ((x1 - x2) ** 2 + (y1 - y2) ** 2) ** 0.5
    assert dist(a, "A", "B") < dist(a, "A", "D")


def test_force_layout_pin_freezes_node():
    from gui.graph import ForceLayout

    layout = ForceLayout(["A", "B", "C"], {("A", "B")})
    layout.pin("A", 12.0, 34.0)
    for _ in range(10):
        layout.step()
    assert layout.positions["A"] == (12.0, 34.0)


# ---- GUI --------------------------------------------------------------


@pytest.mark.gui
def test_graph_dialog_builds_scene(qapp, linked_notebook):
    from gui.graph import GraphDialog, _EdgeItem
    from settings import Settings

    dialog = GraphDialog()
    dialog.set_graph(linked_notebook, "A", Settings())
    assert set(dialog._node_items) == {"A", "B", "C"}
    edges = [i for i in dialog._scene.items() if isinstance(i, _EdgeItem)]
    assert len(edges) == 2
    # Drive the animation to the end headlessly.
    while dialog._timer.isActive():
        dialog._tick()
    assert dialog._layout.done
    dialog.close()


@pytest.mark.gui
def test_graph_dialog_click_respects_link_follow(qapp, qtbot, linked_notebook):
    from gui.graph import GraphDialog
    from settings import (
        LINK_FOLLOW_CTRL, LINK_FOLLOW_DOUBLE, LINK_FOLLOW_SINGLE, Settings,
    )

    dialog = GraphDialog()
    got: list[str] = []
    dialog.pageRequested.connect(got.append)

    for mode, kwargs, expected in [
        (LINK_FOLLOW_SINGLE, dict(ctrl=False, double=False), ["B"]),
        (LINK_FOLLOW_SINGLE, dict(ctrl=True, double=False), []),
        (LINK_FOLLOW_CTRL, dict(ctrl=True, double=False), ["B"]),
        (LINK_FOLLOW_CTRL, dict(ctrl=False, double=False), []),
        (LINK_FOLLOW_DOUBLE, dict(ctrl=False, double=True), ["B"]),
        (LINK_FOLLOW_DOUBLE, dict(ctrl=False, double=False), []),
    ]:
        settings = Settings()
        settings.link_follow = mode
        dialog.set_graph(linked_notebook, None, settings)
        got.clear()
        dialog._node_clicked("B", **kwargs)
        assert got == expected, mode
    dialog.close()


@pytest.mark.gui
def test_graph_action_registered(main_window):
    assert "tools.notebook_graph" in main_window._actions


@pytest.mark.gui
def test_graph_search_dims_non_matches(qapp, linked_notebook):
    from gui.graph import GraphDialog
    from settings import Settings

    dialog = GraphDialog()
    dialog.set_graph(linked_notebook, None, Settings())
    dialog._search.setText("a")
    assert dialog._node_items["A"].opacity() == 1.0
    assert dialog._node_items["B"].opacity() < 1.0
    dialog._search.setText("")
    assert dialog._node_items["B"].opacity() == 1.0
    dialog.close()
