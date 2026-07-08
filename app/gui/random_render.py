"""Poster rendering for inline random tools (page/random.py).

``render_random(spec, colors, dpr)`` draws a spec's resting state to a QImage
with plain QPainter — no matplotlib. The editor registers the image as a
document resource and tags the format (see tabs.py), same scheme as charts.

``colors`` is ``{"bg", "fg", "grid", "accent"}`` (theme-resolved by the
caller) so posters match the page in both themes.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

from page.random import RandomSpec, default_size

_KIND_LABELS = {
    "number": "Random Number",
    "die": "Die",
    "spinner": "Spinner",
    "cards": "Cards",
    "table": "Weighted Table",
}


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Blend ``a`` toward ``b`` by ``t`` (0..1)."""
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def _wedge_color(i: int, n: int, base: QColor, dark_bg: bool) -> QColor:
    """A distinct, muted fill per spinner wedge (hue-rotated from the accent
    so adjacent wedges always differ)."""
    hue = (base.hsvHue() + round(i * 360 / max(1, n))) % 360
    sat = 110 if dark_bg else 90
    val = 150 if dark_bg else 220
    return QColor.fromHsv(hue, sat, val)


def _elide(painter: QPainter, text: str, width: int) -> str:
    fm = painter.fontMetrics()
    return fm.elidedText(text, Qt.TextElideMode.ElideRight, width)


def _base_font(painter: QPainter) -> QFont:
    """The clean font every poster text derives from. Subpixel antialiasing is
    disabled: posters are offscreen images, and ClearType-style rendering bakes
    red/blue fringes into them that read as artifacts on the page."""
    font = QFont(painter.font())
    font.setBold(False)
    font.setStyleStrategy(QFont.StyleStrategy.NoSubpixelAntialias)
    return font


def _font(base: QFont, size: float, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def render_random(spec: RandomSpec, colors: dict, dpr: float = 1.0,
                  anim: dict | None = None) -> QImage:
    """Draw ``spec``'s resting state. ``anim`` renders one animation frame
    instead: ``{"spin_offset": deg}`` (spinner mid-spin, wheel at that
    rotation) or ``{"fly": t}`` (cards, a card in flight at 0..1 between the
    deck and the discard pile)."""
    w, h = default_size(spec)
    dpr = max(1.0, float(dpr))
    image = QImage(round(w * dpr), round(h * dpr),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)  # painter below works in logical w,h units
    image.fill(Qt.GlobalColor.transparent)

    bg = QColor(colors.get("bg", "#ffffff"))
    fg = QColor(colors.get("fg", "#000000"))
    grid = QColor(colors.get("grid", "#888888"))
    accent = QColor(colors.get("accent", "#2a6dd6"))
    dark_bg = bg.lightness() < 128
    card = _mix(bg, fg, 0.05)
    anim = anim or {}

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    base = _base_font(painter)
    painter.setPen(QPen(grid, 1))
    painter.setBrush(card)
    painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 6, 6)

    # Title row: the tool's name (falls back to the kind label).
    painter.setFont(_font(base, 8.5))
    painter.setPen(_mix(fg, bg, 0.35))
    title = spec.name or _KIND_LABELS.get(spec.kind, "Random")
    painter.drawText(QRect(10, 4, w - 20, 16),
                     int(Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignVCenter),
                     _elide(painter, title, w - 20))

    body = QRect(8, 22, w - 16, h - 44)
    if spec.kind == "number":
        _draw_number(painter, body, spec, fg, base)
        caption = f"{spec.min_expr} – {spec.max_expr}"
    elif spec.kind == "die":
        _draw_die(painter, body, spec, fg, accent, bg, base)
        caption = f"d{spec.sides_expr}"
    elif spec.kind == "spinner":
        _draw_spinner(painter, body, spec, fg, accent, bg, dark_bg, base,
                      offset=anim.get("spin_offset"))
        caption = ("…" if "spin_offset" in anim
                   else spec.result or "click to spin")
    elif spec.kind == "cards":
        _draw_cards(painter, body, spec, fg, accent, bg, grid, base,
                    fly=anim.get("fly"), shuffle=anim.get("shuffle"))
        if "shuffle" in anim:
            caption = "shuffling…"
        else:
            remaining = (len(spec.order) if spec.order or spec.drawn
                         else len(spec.cards))
            caption = f"{remaining} in deck · {len(spec.drawn)} drawn"
    else:  # table
        _draw_table(painter, body, spec, fg, accent, grid, base)
        caption = spec.result or "click to roll"

    painter.setFont(_font(base, 8.5))
    painter.setPen(_mix(fg, bg, 0.35))
    painter.drawText(QRect(10, h - 20, w - 20, 16),
                     int(Qt.AlignmentFlag.AlignHCenter
                         | Qt.AlignmentFlag.AlignVCenter),
                     _elide(painter, caption, w - 20))
    painter.end()
    return image


def _draw_number(painter: QPainter, body: QRect, spec: RandomSpec,
                 fg: QColor, base: QFont) -> None:
    painter.setFont(_font(base, 22, bold=True))
    painter.setPen(fg)
    painter.drawText(body, int(Qt.AlignmentFlag.AlignCenter),
                     spec.result or "?")


_PIP_LAYOUT = {
    1: [(0, 0)],
    2: [(-1, -1), (1, 1)],
    3: [(-1, -1), (0, 0), (1, 1)],
    4: [(-1, -1), (1, -1), (-1, 1), (1, 1)],
    5: [(-1, -1), (1, -1), (0, 0), (-1, 1), (1, 1)],
    6: [(-1, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (1, 1)],
}


def _draw_die(painter: QPainter, body: QRect, spec: RandomSpec,
              fg: QColor, accent: QColor, bg: QColor, base: QFont) -> None:
    size = min(body.width(), body.height()) - 8
    x = body.center().x() - size / 2
    y = body.center().y() - size / 2
    face = QRectF(x, y, size, size)
    painter.setPen(QPen(accent, 2))
    painter.setBrush(_mix(bg, accent, 0.10))
    painter.drawRoundedRect(face, size * 0.18, size * 0.18)
    value = None
    try:
        value = int(float(spec.result))
    except (TypeError, ValueError):
        pass
    if value is not None and value in _PIP_LAYOUT:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        r = size * 0.075
        off = size * 0.24
        cx, cy = face.center().x(), face.center().y()
        for dx, dy in _PIP_LAYOUT[value]:
            painter.drawEllipse(QPointF(cx + dx * off, cy + dy * off), r, r)
    else:
        painter.setFont(_font(base, size * 0.32, bold=True))
        painter.setPen(fg)
        painter.drawText(face.toRect(), int(Qt.AlignmentFlag.AlignCenter),
                         spec.result or "?")


def _draw_spinner(painter: QPainter, body: QRect, spec: RandomSpec,
                  fg: QColor, accent: QColor, bg: QColor,
                  dark_bg: bool, base: QFont,
                  offset: float | None = None) -> None:
    n = len(spec.sections)
    radius = min(body.width(), body.height() - 10) / 2 - 8
    if radius < 10:
        return
    cx = body.center().x()
    cy = body.top() + 10 + radius
    wheel = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
    if n == 0:
        painter.setPen(QPen(fg, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(wheel)
        return
    span = 360.0 / n
    # Rotate the wheel so the winning wedge's center sits under the pointer
    # (top, 90° in Qt's CCW-from-3-o'clock convention). An animation frame
    # passes an explicit mid-spin ``offset`` instead.
    if offset is None:
        sel = spec.sel if 0 <= spec.sel < n else -1
        offset = 90.0 - (sel + 0.5) * span if sel >= 0 else 90.0
    painter.setPen(QPen(_mix(bg, fg, 0.4), 1))
    for i in range(n):
        painter.setBrush(_wedge_color(i, n, accent, dark_bg))
        painter.drawPie(wheel, round((offset + i * span) * 16),
                        round(span * 16))
    # Wedge labels along each wedge's bisector.
    painter.setFont(_font(base, 8))
    fm = painter.fontMetrics()
    for i in range(n):
        mid = math.radians(offset + (i + 0.5) * span)
        lx = cx + math.cos(mid) * radius * 0.62
        ly = cy - math.sin(mid) * radius * 0.62
        label = _elide(painter, spec.sections[i], round(radius * 0.8))
        rect = QRectF(lx - radius * 0.45, ly - fm.height() / 2,
                      radius * 0.9, fm.height())
        painter.setPen(QColor("#000000") if not dark_bg else QColor("#ffffff"))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), label)
    # Hub + pointer.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_mix(bg, fg, 0.7))
    painter.drawEllipse(QPointF(cx, cy), radius * 0.06, radius * 0.06)
    pointer = QPolygonF([
        QPointF(cx - 7, cy - radius - 6),
        QPointF(cx + 7, cy - radius - 6),
        QPointF(cx, cy - radius + 8),
    ])
    painter.setBrush(accent)
    painter.drawPolygon(pointer)


def _draw_cards(painter: QPainter, body: QRect, spec: RandomSpec,
                fg: QColor, accent: QColor, bg: QColor, grid: QColor,
                base: QFont, fly: float | None = None,
                shuffle: float | None = None) -> None:
    """Two piles whose heights track the deck state: face-down remaining on
    the left, face-up drawn on the right (top card shows the last result).
    ``fly`` (0..1) draws a card in flight from deck to discard; ``shuffle``
    (0..1) collapses the two piles back into one deck while cards riffle."""
    max_stack = 6  # cards drawn per pile before the height stops growing
    step = 2       # px offset per stacked card
    reserve = max_stack * step
    card_w = (body.width() - 40) / 2
    card_h = body.height() - reserve - 6
    remaining = (len(spec.order) if spec.order or spec.drawn
                 else len(spec.cards))
    drawn_n = len(spec.drawn)
    if shuffle is not None:
        # Interpolate the pile heights from the pre-shuffle state toward the
        # shuffled deck (everything back on the left, discard empty).
        t = max(0.0, min(1.0, shuffle))
        total = len(spec.cards)
        remaining = round(remaining + (total - remaining) * t)
        drawn_n = round(drawn_n * (1 - t))
    # Pile bases sit at the bottom; each stacked card shifts up-left a step.
    left_base = QRectF(body.left() + 12, body.top() + reserve + 2,
                       card_w, card_h)
    right_base = QRectF(body.right() - card_w - 12 - reserve,
                        body.top() + reserve + 2, card_w, card_h)

    def pile_rect(base_rect: QRectF, i: int) -> QRectF:
        return base_rect.translated(-i * step, -i * step)

    def draw_back(rect: QRectF) -> None:
        painter.setPen(QPen(_mix(accent, bg, 0.2), 1))
        painter.setBrush(_mix(bg, accent, 0.35))
        painter.drawRoundedRect(rect, 6, 6)

    def draw_face(rect: QRectF, text: str) -> None:
        painter.setPen(QPen(grid, 1))
        painter.setBrush(_mix(bg, fg, 0.08))
        painter.drawRoundedRect(rect, 6, 6)
        if text:
            painter.setPen(fg)
            painter.setFont(_font(base, 9))
            painter.drawText(rect.adjusted(6, 6, -6, -6).toRect(),
                             int(Qt.AlignmentFlag.AlignCenter)
                             | int(Qt.TextFlag.TextWordWrap), text)

    def draw_empty(base_rect: QRectF) -> None:
        pen = QPen(_mix(bg, fg, 0.3), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(base_rect, 6, 6)

    # Left pile: face-down remaining.
    if remaining <= 0:
        draw_empty(left_base)
    else:
        for i in range(min(remaining, max_stack)):
            draw_back(pile_rect(left_base, i))
    # Right pile: face-up drawn, result on top.
    if drawn_n <= 0:
        draw_empty(right_base)
    else:
        for i in range(min(drawn_n, max_stack) - 1):
            draw_face(pile_rect(right_base, i), "")
        top = pile_rect(right_base, min(drawn_n, max_stack) - 1)
        draw_face(top, "" if fly is not None else
                  spec.result or "click to draw")
    if (drawn_n <= 0 and fly is None and shuffle is None
            and remaining > 0):
        painter.setPen(_mix(fg, bg, 0.45))
        painter.setFont(_font(base, 9))
        painter.drawText(right_base.toRect(),
                         int(Qt.AlignmentFlag.AlignCenter), "click to draw")

    # Riffle: a fan of face-down cards mostly splaying sideways over the deck
    # (with a small hop), the motion decaying as the shuffle settles. Kept
    # within the poster body so it never overpaints the title row.
    if shuffle is not None:
        t = max(0.0, min(1.0, shuffle))
        amp = 1 - t
        top_i = min(max(remaining, 1), max_stack) - 1
        top = pile_rect(left_base, top_i)
        n_rif = 5
        for k in range(n_rif):
            phase = t * math.pi * 4 + k * (math.pi * 2 / n_rif)
            dx = math.sin(phase) * (card_w * 0.6) * amp
            dy = -abs(math.cos(phase)) * (card_h * 0.22) * amp
            rect = top.translated(dx, dy)
            if rect.top() < body.top():
                rect.moveTop(body.top())
            draw_back(rect)

    # A card in flight from the deck to the drawn pile (flips at midpoint).
    if fly is not None:
        t = max(0.0, min(1.0, fly))
        src = pile_rect(left_base, min(max(remaining, 1), max_stack) - 1)
        dst = pile_rect(right_base, min(drawn_n + 1, max_stack) - 1)
        cx = src.center().x() + (dst.center().x() - src.center().x()) * t
        cy = (src.center().y() + (dst.center().y() - src.center().y()) * t
              - 18 * 4 * t * (1 - t))  # small arc
        # The flip: width shrinks to a sliver at the midpoint and grows back.
        wscale = abs(1 - 2 * t) * 0.8 + 0.2
        rect = QRectF(0, 0, card_w * wscale, card_h)
        rect.moveCenter(QPointF(cx, cy))
        if t < 0.5:
            draw_back(rect)
        else:
            draw_face(rect, "")


def _draw_table(painter: QPainter, body: QRect, spec: RandomSpec,
                fg: QColor, accent: QColor, grid: QColor,
                base: QFont) -> None:
    painter.setFont(_font(base, 9))
    fm = painter.fontMetrics()
    row_h = fm.height() + 4
    visible = max(1, body.height() // row_h)
    n = len(spec.rows)
    rows = spec.rows[:visible]
    y = body.top()
    weight_w = 42
    for i, (w_expr, text) in enumerate(rows):
        rect = QRect(body.left(), y, body.width(), row_h)
        if i == spec.sel:
            hl = QColor(accent)
            hl.setAlpha(70)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(hl)
            painter.drawRect(rect)
        painter.setPen(_mix(fg, QColor(grid), 0.4))
        painter.drawText(QRect(rect.left() + 6, y, weight_w, row_h),
                         int(Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter),
                         _elide(painter, w_expr.strip() or "1", weight_w))
        painter.setPen(fg)
        painter.drawText(QRect(rect.left() + 6 + weight_w + 6, y,
                               rect.width() - weight_w - 24, row_h),
                         int(Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter),
                         _elide(painter, text,
                                rect.width() - weight_w - 24))
        y += row_h
    if n > len(rows):
        painter.setPen(_mix(fg, QColor(grid), 0.4))
        painter.drawText(QRect(body.left() + 6, y - 2, body.width() - 12,
                               row_h),
                         int(Qt.AlignmentFlag.AlignLeft),
                         f"… {n - len(rows)} more")


__all__ = ["render_random"]
