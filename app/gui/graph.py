"""Notebook graph view: pages as nodes, links as edges.

``GraphDialog`` (Tools → Notebook Graph) renders ``Notebook.link_graph()``
in a QGraphicsView. Layout is Fruchterman-Reingold run *incrementally*: a
QTimer steps the iterations live, so the window opens on the initial ring
and the user watches the nodes settle into place. Nodes are draggable — a
drag pins the node so the still-running layout flows around it instead of
snatching it back — and a node is opened with the same gesture
``Settings.link_follow`` uses for links (single / ctrl+click / double).
"""

from __future__ import annotations

import math
import random

from PySide6.QtCore import QLineF, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from gui import theme
from settings import (
    LINK_FOLLOW_CTRL, LINK_FOLLOW_DOUBLE, LINK_FOLLOW_SINGLE, Settings,
)

__all__ = ["ForceLayout", "GraphDialog"]

# How far a press can wander (scene px) and still count as a click, not a drag.
_CLICK_SLOP = 4.0


def _blend(a: QColor, b: QColor, t: float) -> QColor:
    """Linear blend from ``a`` to ``b`` (``t`` in 0..1)."""
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


class ForceLayout:
    """Incremental Fruchterman-Reingold force layout. Qt-free.

    Call ``step()`` repeatedly until ``done``; read ``positions`` (node →
    ``(x, y)``) between steps — that's what makes the settling animatable.
    ``pin(node)`` freezes a node (used when the user drags one mid-layout):
    it still repels/attracts its neighbors but no longer moves itself.

    The classic algorithm clamps nodes to a frame; instead a weak gravity
    pull toward the origin keeps disconnected components and orphan pages
    from drifting out of view. Seeded, so the same notebook settles into
    the same shape every time.
    """

    ITERATIONS = 150

    def __init__(self, nodes: list[str], edges: set[tuple[str, str]],
                 *, seed: int = 7) -> None:
        self.nodes = list(nodes)
        self.edges = [(a, b) for a, b in sorted(edges) if a != b]
        self.pinned: set[str] = set()
        self._rng = random.Random(seed)
        self._steps = 0

        n = max(len(self.nodes), 1)
        # Virtual canvas that grows with the node count so density (and the
        # ideal spring length k) stays visually constant across notebooks.
        self.size = 260.0 * math.sqrt(n)
        self.k = 0.85 * self.size / math.sqrt(n)
        self.temperature = self.size / 9.0
        # Geometric cooling that lands near zero on the final iteration.
        self._cooling = (0.01) ** (1.0 / self.ITERATIONS)

        # Start on a jittered ring: deterministic, unclumped, and it reads
        # well as the opening frame of the animation.
        radius = self.size / 4.0
        self.positions: dict[str, tuple[float, float]] = {}
        for i, node in enumerate(self.nodes):
            angle = 2.0 * math.pi * i / n
            jitter = radius * 0.25
            self.positions[node] = (
                radius * math.cos(angle) + self._rng.uniform(-jitter, jitter),
                radius * math.sin(angle) + self._rng.uniform(-jitter, jitter),
            )

    @property
    def done(self) -> bool:
        return self._steps >= self.ITERATIONS or len(self.nodes) < 2

    def pin(self, node: str, x: float, y: float) -> None:
        """Freeze ``node`` at (x, y) — the user put it there."""
        self.pinned.add(node)
        self.positions[node] = (x, y)

    def step(self) -> None:
        """Advance the simulation by one cooling iteration."""
        if self.done:
            return
        pos = self.positions
        disp = {node: [0.0, 0.0] for node in self.nodes}

        # Repulsion between every pair (O(n²): fine at personal-wiki scale).
        nodes = self.nodes
        for i, a in enumerate(nodes):
            ax, ay = pos[a]
            for b in nodes[i + 1:]:
                dx, dy = ax - pos[b][0], ay - pos[b][1]
                dist = math.hypot(dx, dy)
                if dist < 0.1:  # coincident: shove apart in a random direction
                    angle = self._rng.uniform(0.0, 2.0 * math.pi)
                    dx, dy, dist = math.cos(angle), math.sin(angle), 1.0
                force = self.k * self.k / dist
                fx, fy = dx / dist * force, dy / dist * force
                disp[a][0] += fx
                disp[a][1] += fy
                disp[b][0] -= fx
                disp[b][1] -= fy

        # Spring attraction along edges.
        for a, b in self.edges:
            dx, dy = pos[a][0] - pos[b][0], pos[a][1] - pos[b][1]
            dist = math.hypot(dx, dy)
            if dist < 0.1:
                continue
            force = dist * dist / self.k
            fx, fy = dx / dist * force, dy / dist * force
            disp[a][0] -= fx
            disp[a][1] -= fy
            disp[b][0] += fx
            disp[b][1] += fy

        # Weak gravity toward the origin.
        for node in nodes:
            x, y = pos[node]
            disp[node][0] -= x * 0.03
            disp[node][1] -= y * 0.03

        # Move, capped by the current temperature.
        for node in nodes:
            if node in self.pinned:
                continue
            dx, dy = disp[node]
            dist = math.hypot(dx, dy)
            if dist < 1e-9:
                continue
            limit = min(dist, self.temperature)
            x, y = pos[node]
            pos[node] = (x + dx / dist * limit, y + dy / dist * limit)

        self.temperature *= self._cooling
        self._steps += 1


class _EdgeItem(QGraphicsLineItem):
    """A directed edge: a line between two node rims with an arrowhead at
    the target end. Endpoints follow the node items as they move."""

    def __init__(self, src: "_NodeItem", dst: "_NodeItem",
                 pen: QPen, accent_pen: QPen) -> None:
        super().__init__()
        self.setZValue(-1)  # under the nodes
        self._src, self._dst = src, dst
        self._base_pen, self._accent_pen = pen, accent_pen
        self.setPen(pen)
        src.edges.append(self)
        dst.edges.append(self)
        self.update_endpoints()

    def update_endpoints(self) -> None:
        self.setLine(QLineF(self._src.pos(), self._dst.pos()))

    def set_emphasized(self, on: bool) -> None:
        self.setPen(self._accent_pen if on else self._base_pen)
        self.setZValue(0 if on else -1)

    def boundingRect(self):
        # The arrowhead pokes out sideways from the raw line.
        return super().boundingRect().adjusted(-8, -8, 8, 8)

    def paint(self, painter, option, widget=None) -> None:
        line = self.line()
        length = line.length()
        gap = self._src.radius + self._dst.radius + 2.0
        if length <= gap:
            return  # nodes overlap; nothing meaningful to draw
        unit = QPointF(line.dx() / length, line.dy() / length)
        start = line.p1() + unit * self._src.radius
        end = line.p2() - unit * (self._dst.radius + 1.0)
        painter.setPen(self.pen())
        painter.drawLine(QLineF(start, end))
        # Arrowhead at the target rim.
        size = 7.0
        normal = QPointF(-unit.y(), unit.x())
        head = QPolygonF([
            end,
            end - unit * size + normal * (size * 0.45),
            end - unit * size - normal * (size * 0.45),
        ])
        painter.setBrush(QBrush(self.pen().color()))
        painter.drawPolygon(head)


class _NodeItem(QGraphicsEllipseItem):
    """A page node: circle sized by degree, label underneath. Draggable;
    click gestures are routed to the dialog per the link-follow setting."""

    def __init__(self, rel: str, label: str, radius: float,
                 dialog: "GraphDialog") -> None:
        super().__init__(-radius, -radius, radius * 2, radius * 2)
        self.rel = rel
        self.radius = radius
        self.edges: list[_EdgeItem] = []
        self._dialog = dialog
        self._press_pos: QPointF | None = None
        self.setFlag(QGraphicsEllipseItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(
            QGraphicsEllipseItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._label = QGraphicsSimpleTextItem(label, self)
        rect = self._label.boundingRect()
        self._label.setPos(-rect.width() / 2, radius + 2)

    def apply_style(self, brush: QBrush, pen: QPen, text: QColor) -> None:
        self.setBrush(brush)
        self.setPen(pen)
        self._label.setBrush(QBrush(text))

    # -- interaction --------------------------------------------------

    def itemChange(self, change, value):
        if (change == QGraphicsEllipseItem.GraphicsItemChange
                .ItemPositionHasChanged):
            for edge in self.edges:
                edge.update_endpoints()
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event) -> None:
        for edge in self.edges:
            edge.set_emphasized(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        for edge in self.edges:
            edge.set_emphasized(False)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        self._press_pos = event.scenePos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        # A drag pins the node so the running layout leaves it where the
        # user put it (and doesn't yank it out from under the cursor).
        self._dialog._node_dragged(self)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        pressed = self._press_pos
        self._press_pos = None
        if pressed is None:
            return
        moved = (event.scenePos() - pressed).manhattanLength()
        if moved > _CLICK_SLOP:
            return  # it was a drag, not a click
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self._dialog._node_clicked(self.rel, ctrl=ctrl, double=False)

    def mouseDoubleClickEvent(self, event) -> None:
        self._dialog._node_clicked(self.rel, ctrl=False, double=True)


class _GraphView(QGraphicsView):
    """Zoom with the wheel (anchored under the cursor), pan by dragging
    empty space. Remembers whether the user navigated so the settling
    animation stops re-fitting the camera out from under them."""

    _MIN_ZOOM, _MAX_ZOOM = 0.05, 6.0

    def __init__(self, scene: QGraphicsScene, parent=None) -> None:
        super().__init__(scene, parent)
        self.user_navigated = False
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def wheelEvent(self, event) -> None:
        self.user_navigated = True
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        current = self.transform().m11()
        if self._MIN_ZOOM <= current * factor <= self._MAX_ZOOM:
            self.scale(factor, factor)

    def mousePressEvent(self, event) -> None:
        # Pan only from empty space; a press on a node goes to the node.
        if (event.button() == Qt.MouseButton.LeftButton
                and self.itemAt(event.position().toPoint()) is None):
            self.user_navigated = True
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)


class GraphDialog(QDialog):
    """Non-modal notebook graph window. ``set_graph`` (re)builds the scene
    and starts the settling animation; activating a node emits
    ``pageRequested(rel)``. The Refresh button emits ``refreshRequested`` so
    MainWindow can flush open editors before the rebuild."""

    pageRequested = Signal(str)   # rel id of the node the user activated
    refreshRequested = Signal()

    # Animation pace: layout iterations per timer tick, tick interval (ms).
    _STEPS_PER_TICK = 2
    _TICK_MS = 25

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Notebook Graph")
        self.resize(900, 650)

        self._layout: ForceLayout | None = None
        self._node_items: dict[str, _NodeItem] = {}
        self._current_rel: str | None = None
        self._follow_mode: str = LINK_FOLLOW_SINGLE

        self._scene = QGraphicsScene(self)
        self._view = _GraphView(self._scene, self)

        self._search = QLineEdit(self)
        self._search.setPlaceholderText("Highlight pages…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_search)
        refresh = QPushButton("Refresh", self)
        refresh.clicked.connect(self.refreshRequested)
        self._status = QLabel("", self)

        top = QHBoxLayout()
        top.addWidget(self._search, 1)
        top.addWidget(refresh)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self._view, 1)
        layout.addWidget(self._status)

        self._timer = QTimer(self)
        self._timer.setInterval(self._TICK_MS)
        self._timer.timeout.connect(self._tick)

    # -- building -------------------------------------------------------

    def set_graph(self, notebook, current_rel: str | None,
                  settings: Settings) -> None:
        """Rebuild the scene from the notebook's on-disk link graph and
        start (or restart) the settling animation."""
        self._timer.stop()
        self._follow_mode = settings.link_follow
        self._current_rel = current_rel
        self._scene.clear()
        self._node_items.clear()
        self._view.user_navigated = False
        self.setWindowTitle(f"Notebook Graph — {notebook.name}")

        nodes, edges = notebook.link_graph()
        labels = dict((rel, label) for label, rel in notebook.page_labels())
        n_links = len(edges)
        self._status.setText(
            f"{len(nodes)} page{'s' if len(nodes) != 1 else ''}, "
            f"{n_links} link{'s' if n_links != 1 else ''}")
        if not nodes:
            self._layout = None
            return

        self._resolve_colors()
        degree = {rel: 0 for rel in nodes}
        for a, b in edges:
            degree[a] += 1
            degree[b] += 1

        self._layout = ForceLayout(nodes, edges)
        for rel in nodes:
            radius = 8.0 + 2.5 * math.sqrt(degree[rel])
            item = _NodeItem(rel, labels.get(rel, rel), radius, self)
            x, y = self._layout.positions[rel]
            item.setPos(x, y)
            self._scene.addItem(item)
            self._node_items[rel] = item
        for a, b in edges:
            self._scene.addItem(_EdgeItem(self._node_items[a],
                                          self._node_items[b],
                                          self._edge_pen, self._accent_pen))
        self._restyle_nodes()
        self._apply_search(self._search.text())
        self._fit()
        if not self._layout.done:
            self._timer.start()

    def _resolve_colors(self) -> None:
        """Derive scene colors from the live palette + theme accents, at
        build time so a refresh after a theme switch re-themes the graph.

        Nodes/edges are blended from the base background toward the text
        color rather than taken from the Button/Mid roles: on the dark
        theme those roles sit too close to the near-black page and the
        graph reads as barely-visible smudges."""
        pal = self.palette()
        accent = QColor(theme.editor_colors(theme.active()).link)
        base = pal.base().color()
        text = pal.windowText().color()
        self._scene.setBackgroundBrush(pal.base())
        self._text_color = text
        # Nodes: a clearly-lighter fill with a brighter rim so each circle
        # stands off the page in both themes. Edges: a mid-contrast line.
        self._node_brush = QBrush(_blend(base, text, 0.42))
        self._node_pen = QPen(_blend(base, text, 0.75), 1.4)
        self._current_pen = QPen(accent, 3.0)
        self._edge_pen = QPen(_blend(base, text, 0.55), 1.3)
        self._accent_pen = QPen(accent, 2.2)

    def _restyle_nodes(self) -> None:
        for rel, item in self._node_items.items():
            pen = self._current_pen if rel == self._current_rel \
                else self._node_pen
            item.apply_style(self._node_brush, pen, self._text_color)

    def set_current(self, rel: str | None) -> None:
        """Move the 'you are here' accent without rebuilding the scene."""
        if rel != self._current_rel and self._node_items:
            self._current_rel = rel
            self._restyle_nodes()
        else:
            self._current_rel = rel

    # -- animation ------------------------------------------------------

    def _tick(self) -> None:
        layout = self._layout
        if layout is None:
            self._timer.stop()
            return
        for _ in range(self._STEPS_PER_TICK):
            layout.step()
        for rel, (x, y) in layout.positions.items():
            if rel not in layout.pinned:
                self._node_items[rel].setPos(x, y)
        if not self._view.user_navigated:
            self._fit()
        if layout.done:
            self._timer.stop()

    def _fit(self) -> None:
        rect = self._scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
        self._scene.setSceneRect(rect)
        self._view.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    # -- interaction (called by the items) --------------------------------

    def _node_dragged(self, item: _NodeItem) -> None:
        if self._layout is not None:
            pos = item.pos()
            self._layout.pin(item.rel, pos.x(), pos.y())

    def _node_clicked(self, rel: str, *, ctrl: bool, double: bool) -> None:
        mode = self._follow_mode
        follow = ((mode == LINK_FOLLOW_DOUBLE and double)
                  or (mode == LINK_FOLLOW_CTRL and ctrl and not double)
                  or (mode == LINK_FOLLOW_SINGLE and not double and not ctrl))
        if follow:
            self.pageRequested.emit(rel)

    def _apply_search(self, query: str) -> None:
        query = query.strip().lower()
        for rel, item in self._node_items.items():
            match = not query or query in rel.lower()
            item.setOpacity(1.0 if match else 0.25)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)
