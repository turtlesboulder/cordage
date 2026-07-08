"""The tabbed page area: one PageEditor per open page.

PageEditor is a rich-text view of a page. Links are real character-format
anchors (like an <a>): auto-links are derived from notebook page names and
are ephemeral (recomputed on every edit); manual links and explicit
un-links ("suppressed" spans) are stored in the page document and never
auto-removed.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from PySide6.QtCore import (
    Qt, QKeyCombination, QPointF, QRect, QRectF, QSize, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter,
    QPalette, QPen, QPixmap, QPolygonF, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextFormat, QTextFrameFormat, QTextImageFormat,
    QTextLength, QTextTable, QTextTableCellFormat, QTextTableFormat,
)
from PySide6.QtWidgets import (
    QHBoxLayout, QInputDialog, QLabel, QMessageBox, QSlider, QStyle,
    QTabWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
    HAVE_MULTIMEDIA = True
except Exception:  # QtMultimedia not present in this build
    HAVE_MULTIMEDIA = False

from notebookmodel import Notebook
from page import (
    CHART_CHAR, CHECKBOX_CHECKED, CHECKBOX_UNCHECKED, CalendarBlock,
    CellContent, ChartSpan, ChartSpec, CheckboxSpan, Expression, FormatSpan,
    ImageSpan, Link, Page, PageDocument, MusicSpan, RandomSpan, RandomSpec,
    TableBlock, TextBlock, VideoSpan, cell_address,
    random_spec_from_dict, random_spec_to_dict, spec_from_dict, spec_to_dict,
)
from page.random import (
    activate as random_activate,
    numeric_result as random_numeric_result,
    shuffle as random_shuffle,
)
from page.calendar import (
    iso_date, month_name, month_weeks, shift_month, weekday_headers,
)
from page import _calendar_block_from_json, _calendar_block_to_json
from page.arithmetic import (
    definition_pattern,
    evaluate,
    find_definitions,
    find_expression_around,
    find_reference_candidates,
    format_value,
)
from settings import (
    DEFAULT_HIGHLIGHT_COLOR,
    DEFAULT_LINK_COLOR,
    LINK_FOLLOW_CTRL,
    LINK_FOLLOW_DOUBLE,
    LINK_FOLLOW_SINGLE,
    Settings,
)

AUTOSAVE_DELAY_MS = 1000
LINK_COLOR = QColor("#2a6dd6")

# A link target is an *external* URL (vs. a notebook page id) when it carries a
# web/file/mail scheme. External links open in the browser and are never touched
# by autolink or page rename/delete (they don't match any page id).
_URL_SCHEMES = ("http://", "https://", "ftp://", "ftps://", "mailto:", "file://")


def _is_external_url(target: str) -> bool:
    return bool(target) and target.startswith(_URL_SCHEMES)

PROP_MANUAL = QTextFormat.Property.UserProperty
PROP_SUPPRESSED = QTextFormat.Property.UserProperty + 1
# Mark fragments where the user explicitly set foreground / underline, so
# link styling doesn't blow them away on the next autolink pass.
PROP_USER_FG = QTextFormat.Property.UserProperty + 2
PROP_USER_UL = QTextFormat.Property.UserProperty + 3
# Expression markers (arithmetic). Definitions show the literal "name = expr"
# text; references show the most recently computed value.
PROP_EXPR_KIND = QTextFormat.Property.UserProperty + 4  # "def" or "ref"
PROP_EXPR_FORMULA = QTextFormat.Property.UserProperty + 5
# Stored on a QTextTable's format to carry the user-facing table name (used to
# seed cell variable names, e.g. ``Budget_A1``).
PROP_TABLE_NAME = QTextFormat.Property.UserProperty + 6
# Inline video: rendered as a poster QTextImageFormat (custom text objects via
# QTextObjectInterface are not invoked in this PySide6 build, so a real image is
# used instead) carrying these markers; the U+FFFC char holds the format.
PROP_VIDEO_KIND = QTextFormat.Property.UserProperty + 7  # marks a video poster
PROP_VIDEO_SRC = QTextFormat.Property.UserProperty + 8
PROP_VIDEO_W = QTextFormat.Property.UserProperty + 9
PROP_VIDEO_H = QTextFormat.Property.UserProperty + 10
DEFAULT_VIDEO_W = 480
DEFAULT_VIDEO_H = 270
# Inline music: same poster-image scheme as video, distinct markers.
PROP_MUSIC_KIND = QTextFormat.Property.UserProperty + 11
PROP_MUSIC_SRC = QTextFormat.Property.UserProperty + 12
PROP_MUSIC_W = QTextFormat.Property.UserProperty + 13
PROP_MUSIC_H = QTextFormat.Property.UserProperty + 14
DEFAULT_MUSIC_W = 320
DEFAULT_MUSIC_H = 48
# Interactive checklist checkbox: the ballot-box char carries these markers.
PROP_CHECKBOX = QTextFormat.Property.UserProperty + 15  # marks a checkbox char
PROP_CHECKED = QTextFormat.Property.UserProperty + 16
# Inline chart/graph: a poster QTextImageFormat (matplotlib-rendered) tagged
# with these; the spec round-trips as a JSON string in PROP_CHART_SPEC.
PROP_CHART_KIND = QTextFormat.Property.UserProperty + 17  # marks a chart poster
PROP_CHART_SPEC = QTextFormat.Property.UserProperty + 18
# Signature of the data last rendered, so var-bound charts can refresh on the
# idle tick only when their computed series actually changed.
PROP_CHART_DATASIG = QTextFormat.Property.UserProperty + 19
# Calendar: rendered as a QTextTable whose *format* carries PROP_CALENDAR_KIND
# and PROP_CALENDAR_STATE (the full date-keyed model as JSON, so off-screen
# months survive). Inside it, a day-number fragment is tagged PROP_CALENDAR_DAY
# (its ISO date) and a nav-arrow glyph PROP_CALENDAR_NAV (-1 prev / +1 next).
PROP_CALENDAR_KIND = QTextFormat.Property.UserProperty + 20
PROP_CALENDAR_STATE = QTextFormat.Property.UserProperty + 21
PROP_CALENDAR_DAY = QTextFormat.Property.UserProperty + 22
PROP_CALENDAR_NAV = QTextFormat.Property.UserProperty + 23
# A downscaled image is rendered from a smoothly pre-scaled resource under a
# size-specific key, so PROP_IMAGE_SRC keeps the real notebook-relative src for
# extraction/resize (the format's name() is then the scaled key, not the src).
PROP_IMAGE_SRC = QTextFormat.Property.UserProperty + 24
# Inline random tool (die/spinner/cards/...): a poster QTextImageFormat tagged
# with these; the spec (config + last result) round-trips as JSON.
PROP_RANDOM_KIND = QTextFormat.Property.UserProperty + 25
PROP_RANDOM_SPEC = QTextFormat.Property.UserProperty + 26

# File extensions recognized when a media file is dragged (or pasted) onto the
# editor. Kept in sync with the Insert menu's file-dialog filters.
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".avi", ".mkv", ".m4v"}
MUSIC_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"}


def _media_kind(path: str) -> str | None:
    """Classify a path as ``"image"``/``"video"``/``"music"`` by its extension,
    or ``None`` if it isn't a recognized media file."""
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in MUSIC_EXTS:
        return "music"
    return None


def _media_urls(source) -> list:
    """Local media file paths carried by a drag/clipboard mime ``source``, in
    order. Empty when it has no URLs or none point at a recognized media file."""
    if not source.hasUrls():
        return []
    paths = []
    for url in source.urls():
        if url.isLocalFile():
            path = url.toLocalFile()
            if _media_kind(path) is not None:
                paths.append(path)
    return paths


def _video_poster(rel: str, w: int, h: int, dpr: float = 1.0) -> QImage:
    """A poster image for a video placeholder: a dark box with a play triangle
    and the file name. Rendered at ``dpr``× resolution (with the device pixel
    ratio set) so it stays crisp on a high-DPI / scaled display."""
    w = max(16, int(w))
    h = max(16, int(h))
    dpr = max(1.0, float(dpr))
    image = QImage(round(w * dpr), round(h * dpr),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)  # painter below works in logical w,h units
    # A mid-tone box (with a border) so the placeholder is visible on both a
    # light and a dark page, not blending into either.
    image.fill(QColor("#3a3a40"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#5a5a62"))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(0, 0, w - 1, h - 1)
    size = min(w, h) * 0.28
    cx, cy = w / 2, h / 2
    triangle = QPolygonF([
        QPointF(cx - size * 0.4, cy - size * 0.6),
        QPointF(cx - size * 0.4, cy + size * 0.6),
        QPointF(cx + size * 0.7, cy),
    ])
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 210))
    painter.drawPolygon(triangle)
    name = (rel or "").rsplit("/", 1)[-1]
    painter.setPen(QColor("#cfcfcf"))
    painter.drawText(QRect(4, h - 22, w - 8, 18),
                     int(Qt.AlignmentFlag.AlignHCenter
                         | Qt.AlignmentFlag.AlignVCenter), name)
    painter.end()
    return image


def _music_poster(rel: str, w: int, h: int, dpr: float = 1.0) -> QImage:
    """A poster for a music placeholder: a music-note glyph and the file name.
    Rendered at ``dpr``× resolution so it stays crisp when scaled."""
    w = max(48, int(w))
    h = max(24, int(h))
    dpr = max(1.0, float(dpr))
    image = QImage(round(w * dpr), round(h * dpr),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)  # painter below works in logical w,h units
    image.fill(QColor("#3a3a40"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#5a5a62"))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(0, 0, w - 1, h - 1)
    r = min(h * 0.22, 9.0)
    cx, cy = 14 + r, h / 2 + r * 0.5
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#e0e0e0"))
    painter.drawEllipse(QPointF(cx, cy), r, r * 0.8)  # note head
    painter.fillRect(QRect(int(cx + r * 0.6), int(cy - r * 3.0),
                           max(2, int(r * 0.3)), int(r * 3.2)),
                     QColor("#e0e0e0"))               # stem
    name = (rel or "").rsplit("/", 1)[-1]
    painter.setPen(QColor("#dddddd"))
    text_left = int(cx + r * 2)
    painter.drawText(QRect(text_left, 0, w - text_left - 6, h),
                     int(Qt.AlignmentFlag.AlignVCenter
                         | Qt.AlignmentFlag.AlignLeft), name)
    painter.end()
    return image


def _media_glyph(kind: str, color: QColor, size: int = 18) -> QIcon:
    """Draw a transport-bar glyph (play/pause/volume/muted/close) centered in a
    ``size``×``size`` icon in ``color``. Drawn (not platform standard icons) so
    they're always the right size, centered, and the theme's text color."""
    dpr = 2  # render at 2x for crispness, then mark the dpr
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    m = float(size)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if kind == "play":
        p.drawPolygon(QPolygonF([
            QPointF(m * 0.32, m * 0.22), QPointF(m * 0.32, m * 0.78),
            QPointF(m * 0.78, m * 0.50)]))
    elif kind == "pause":
        p.drawRect(QRectF(m * 0.30, m * 0.22, m * 0.13, m * 0.56))
        p.drawRect(QRectF(m * 0.57, m * 0.22, m * 0.13, m * 0.56))
    elif kind in ("volume", "muted"):
        p.drawRect(QRectF(m * 0.16, m * 0.40, m * 0.13, m * 0.20))
        p.drawPolygon(QPolygonF([
            QPointF(m * 0.29, m * 0.40), QPointF(m * 0.48, m * 0.24),
            QPointF(m * 0.48, m * 0.76), QPointF(m * 0.29, m * 0.60)]))
        pen = QPen(color)
        pen.setWidthF(max(1.0, m * 0.07))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "volume":
            p.drawArc(QRectF(m * 0.46, m * 0.30, m * 0.30, m * 0.40),
                      -55 * 16, 110 * 16)
        else:
            p.drawLine(QPointF(m * 0.60, m * 0.40), QPointF(m * 0.80, m * 0.60))
            p.drawLine(QPointF(m * 0.80, m * 0.40), QPointF(m * 0.60, m * 0.60))
    elif kind == "close":
        pen = QPen(color)
        pen.setWidthF(max(1.2, m * 0.10))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(m * 0.30, m * 0.30), QPointF(m * 0.70, m * 0.70))
        p.drawLine(QPointF(m * 0.70, m * 0.30), QPointF(m * 0.30, m * 0.70))
    p.end()
    return QIcon(pm)


def _fmt_time(ms: int) -> str:
    ms = max(0, int(ms))
    total = ms // 1000
    return f"{total // 60}:{total % 60:02d}"


class _ClickSlider(QSlider):
    """A horizontal slider where clicking anywhere on the groove jumps the
    handle to the cursor (and lets you drag from there), rather than the
    default page-step. Drives sliderPressed/sliderReleased so callers can
    detect user interaction (used by the seek bar)."""

    def _value_at(self, x: float) -> int:
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), int(x), self.width())

    def mousePressEvent(self, event) -> None:
        if (event.button() == Qt.MouseButton.LeftButton
                and self.maximum() > self.minimum()):
            self.setSliderDown(True)  # emits sliderPressed
            self.setValue(self._value_at(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.isSliderDown():
            self.setValue(self._value_at(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)  # emits sliderReleased
            event.accept()
            return
        super().mouseReleaseEvent(event)


if HAVE_MULTIMEDIA:
    class _VideoView(QWidget):
        """Paints frames pulled from a ``QVideoSink``. Unlike ``QVideoWidget``
        this is an ordinary (non-native) widget, so overlaying it on the editor
        doesn't promote the window to native-backed (which breaks popup menus).
        A left click toggles play/pause via the callback."""

        def __init__(self, sink, on_click, parent=None) -> None:
            super().__init__(parent)
            self._image = None
            self._on_click = on_click
            sink.videoFrameChanged.connect(self._on_frame)

        def _on_frame(self, frame) -> None:
            image = frame.toImage() if frame.isValid() else None
            self._image = image if (image is not None and not image.isNull()) else None
            self.update()

        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor("black"))
            if self._image is not None:
                scaled = self._image.scaled(
                    self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                painter.drawImage((self.width() - scaled.width()) // 2,
                                  (self.height() - scaled.height()) // 2, scaled)

        def mousePressEvent(self, event) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                self._on_click()
                event.accept()
            else:
                super().mousePressEvent(event)

        def mouseReleaseEvent(self, event) -> None:
            # Consume the release too, so it doesn't fall through to the editor
            # (whose mouseReleaseEvent would otherwise re-play the video).
            if event.button() == Qt.MouseButton.LeftButton:
                event.accept()
            else:
                super().mouseReleaseEvent(event)

    class _MediaControls(QWidget):
        """The shared transport bar (play/pause, seek, time, mute, volume,
        close) used by both the video and audio players. Opaque background so
        the poster placeholder underneath doesn't show through."""

        def __init__(self, player, audio, on_close, parent=None) -> None:
            super().__init__(parent)
            self._player = player
            self._audio = audio
            self._seeking = False
            self.setAutoFillBackground(True)  # hide the poster behind the bar

            # Drawn glyphs in the bar's text color (always centered, right size,
            # and visible on a dark bar — unlike the dark platform media icons).
            glyph = self.palette().color(QPalette.ColorRole.WindowText)
            self._icon_play = _media_glyph("play", glyph)
            self._icon_pause = _media_glyph("pause", glyph)
            self._icon_vol = _media_glyph("volume", glyph)
            self._icon_muted = _media_glyph("muted", glyph)

            row = QHBoxLayout(self)
            row.setContentsMargins(6, 2, 6, 2)
            row.setSpacing(6)
            self._play = QToolButton(self)
            self._play.setIcon(self._icon_pause)
            self._play.clicked.connect(self.toggle)
            self._pos = _ClickSlider(Qt.Orientation.Horizontal, self)
            self._pos.setRange(0, 0)
            self._pos.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
            self._pos.sliderReleased.connect(self._seek_released)
            self._time = QLabel("0:00 / 0:00", self)
            self._mute = QToolButton(self)
            self._mute.setIcon(self._icon_vol)
            self._mute.clicked.connect(self._toggle_mute)
            self._vol = _ClickSlider(Qt.Orientation.Horizontal, self)
            self._vol.setRange(0, 100)
            self._vol.setFixedWidth(70)
            self._vol.setValue(int(audio.volume() * 100))
            self._vol.valueChanged.connect(lambda v: audio.setVolume(v / 100))
            close = QToolButton(self)
            close.setIcon(_media_glyph("close", glyph))
            # Drop the clicked(bool) arg so it doesn't clobber on_close's
            # kind argument (the lambda would otherwise receive `checked`).
            close.clicked.connect(lambda *_: on_close())
            for button in (self._play, self._mute, close):
                button.setIconSize(QSize(18, 18))
            for w in (self._play, self._pos, self._time, self._mute,
                      self._vol, close):
                row.addWidget(w)

            player.positionChanged.connect(self._on_position)
            player.durationChanged.connect(self._on_duration)
            player.playbackStateChanged.connect(self._on_state)

        def toggle(self) -> None:
            if (self._player.playbackState()
                    == QMediaPlayer.PlaybackState.PlayingState):
                self._player.pause()
            else:
                self._player.play()

        def _toggle_mute(self) -> None:
            self._audio.setMuted(not self._audio.isMuted())
            self._mute.setIcon(self._icon_muted if self._audio.isMuted()
                               else self._icon_vol)

        def _seek_released(self) -> None:
            self._player.setPosition(self._pos.value())
            self._seeking = False

        def _on_position(self, ms: int) -> None:
            if not self._seeking:
                self._pos.setValue(ms)
            self._time.setText(
                f"{_fmt_time(ms)} / {_fmt_time(self._player.duration())}")

        def _on_duration(self, ms: int) -> None:
            self._pos.setRange(0, ms)
            self._time.setText(
                f"{_fmt_time(self._player.position())} / {_fmt_time(ms)}")

        def _on_state(self, state) -> None:
            playing = state == QMediaPlayer.PlaybackState.PlayingState
            self._play.setIcon(self._icon_pause if playing else self._icon_play)

    class _VideoPanel(QWidget):
        """Overlay player for a video: a frame view above the transport bar."""

        def __init__(self, player, audio, on_close, parent=None) -> None:
            super().__init__(parent)
            self.sink = QVideoSink(self)
            player.setVideoSink(self.sink)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            self._controls = _MediaControls(player, audio, on_close, self)
            self._view = _VideoView(self.sink, self._controls.toggle, self)
            layout.addWidget(self._view, 1)
            layout.addWidget(self._controls)

        def toggle(self) -> None:
            self._controls.toggle()

    class _AudioPanel(QWidget):
        """Overlay player for a music file: just the transport bar."""

        def __init__(self, player, audio, on_close, parent=None) -> None:
            super().__init__(parent)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            self._controls = _MediaControls(player, audio, on_close, self)
            layout.addWidget(self._controls)

        def toggle(self) -> None:
            self._controls.toggle()

# References get a distinct foreground (like links use blue). Using a
# foreground — not a background/italic — means the styling rides on the same
# mechanism as links and is stripped by _user_only_format (which only keeps a
# foreground the user explicitly set), so it never bleeds into typed text.
EXPR_REF_COLOR = QColor("#2e7d32")

_WORD = re.compile(r"\w", re.UNICODE)


def _link_format(target: str, manual: bool) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setAnchor(True)
    fmt.setAnchorHref(target)
    fmt.setForeground(LINK_COLOR)
    fmt.setFontUnderline(True)
    fmt.setProperty(PROP_MANUAL, manual)
    return fmt


def _suppressed_format() -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setProperty(PROP_SUPPRESSED, True)
    fmt.setProperty(PROP_MANUAL, True)
    return fmt


def _plain_format() -> QTextCharFormat:
    return QTextCharFormat()


def _format_from_span(span: FormatSpan) -> QTextCharFormat:
    """Build a QTextCharFormat that sets exactly the user attrs in ``span``.
    Sets PROP_USER_FG/UL markers when color/underline are explicitly set so
    link styling won't override them later."""
    fmt = QTextCharFormat()
    if span.bold: fmt.setFontWeight(QFont.Weight.Bold)
    if span.italic: fmt.setFontItalic(True)
    if span.underline is not None:
        fmt.setFontUnderline(span.underline)
        fmt.setProperty(PROP_USER_UL, True)
    if span.strikethrough: fmt.setFontStrikeOut(True)
    if span.font_size is not None: fmt.setFontPointSize(span.font_size)
    if span.color is not None:
        fmt.setForeground(QColor(span.color))
        fmt.setProperty(PROP_USER_FG, True)
    if span.background is not None: fmt.setBackground(QColor(span.background))
    return fmt


def _user_only_format(fmt: QTextCharFormat) -> QTextCharFormat:
    """Strip link/suppressed visuals (anchor, link blue, link underline) but
    keep user formatting — including foreground/underline if the user
    explicitly set them (PROP_USER_FG/UL)."""
    new = QTextCharFormat()
    if fmt.fontWeight() != QFont.Weight.Normal:
        new.setFontWeight(fmt.fontWeight())
    if fmt.fontItalic(): new.setFontItalic(True)
    if fmt.fontStrikeOut(): new.setFontStrikeOut(True)
    sz = fmt.fontPointSize()
    if sz > 0: new.setFontPointSize(sz)
    if fmt.background().style() != Qt.BrushStyle.NoBrush:
        new.setBackground(fmt.background())
    if fmt.boolProperty(PROP_USER_FG):
        new.setForeground(fmt.foreground())
        new.setProperty(PROP_USER_FG, True)
    if fmt.boolProperty(PROP_USER_UL):
        new.setFontUnderline(fmt.fontUnderline())
        new.setProperty(PROP_USER_UL, True)
    return new


def _user_span(start: int, end: int, fmt: QTextCharFormat,
               is_anchor: bool) -> FormatSpan | None:
    """Extract a FormatSpan of the user attrs from a fragment. Anchor frags
    contribute foreground/underline only when the user explicitly set them
    (PROP_USER_FG / PROP_USER_UL)."""
    span = FormatSpan(start, end)
    if fmt.fontWeight() == QFont.Weight.Bold: span.bold = True
    if fmt.fontItalic(): span.italic = True
    user_ul = fmt.boolProperty(PROP_USER_UL)
    if user_ul:
        span.underline = fmt.fontUnderline()
    elif not is_anchor and fmt.fontUnderline():
        span.underline = True
    if fmt.fontStrikeOut(): span.strikethrough = True
    sz = fmt.fontPointSize()
    if sz > 0: span.font_size = sz
    user_fg = fmt.boolProperty(PROP_USER_FG)
    fg = fmt.foreground()
    if user_fg and fg.style() != Qt.BrushStyle.NoBrush:
        span.color = fg.color().name()
    elif not is_anchor and fg.style() != Qt.BrushStyle.NoBrush:
        span.color = fg.color().name()
    bg = fmt.background()
    if bg.style() != Qt.BrushStyle.NoBrush:
        span.background = bg.color().name()
    return None if span.is_empty() else span


class PageEditor(QTextEdit):
    linkActivated = Signal(str)  # target id

    def __init__(self, page: Page, doc: PageDocument, notebook: Notebook,
                 settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self.page = page
        self.notebook = notebook
        self._suspend = False
        self._match_scope: list[tuple[int, int]] = []
        # Active column-border drag: (QTextTable, boundary_index, widths) or None.
        self._col_drag = None
        self.setAcceptRichText(False)
        # Needed so the split-cursor appears on hover over a column border.
        self.setMouseTracking(True)

        # Inline media (video / music): a poster image marks the placeholder;
        # one player + overlay panel per kind, created lazily. State keyed by
        # kind ("video" | "music").
        self._media_players = {}   # kind -> QMediaPlayer
        self._media_audios = {}    # kind -> QAudioOutput
        self._media_panels = {}    # kind -> overlay panel widget
        self._media_active = {}    # kind -> (start, src) currently overlaid
        # Monotonic id so each chart render gets a fresh image-resource key
        # (Qt caches resources by name; reusing a name would show a stale plot).
        self._chart_seq = 0
        self._random_seq = 0   # same, for random-tool posters
        self._rand_anim = None  # in-flight roll animation state (dict)
        # Tests flip this off so activation commits synchronously.
        self.random_animations_enabled = True
        self.verticalScrollBar().valueChanged.connect(self._reposition_media)
        self.horizontalScrollBar().valueChanged.connect(self._reposition_media)

        self._settings = settings or Settings()
        self._resolve_theme_colors()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._settings.autosave_delay_ms)
        self._timer.timeout.connect(self._on_idle)
        # Autopass runs OUTSIDE the textChanged signal context (beginEditBlock
        # crashes when called from inside it). Member QTimer (not singleShot)
        # so undo/redo can cancel a queued pass before it re-applies anything
        # they're reverting.
        self._autopass_timer = QTimer(self)
        self._autopass_timer.setSingleShot(True)
        self._autopass_timer.setInterval(0)
        self._autopass_timer.timeout.connect(self._run_autopass)
        self.textChanged.connect(self._on_text_changed)

        # Snapshot-based undo. Qt's built-in per-edit undo stack is disabled
        # in favor of a list of PageDocument snapshots, taken ~500ms after
        # the user stops editing. Restoring a snapshot replays the full
        # document state, which keeps undo coherent despite the autolink/
        # cascade passes injecting their own format edits between keystrokes.
        self.setUndoRedoEnabled(False)
        self._undo_stack: list[PageDocument] = []
        self._undo_pos: int = -1
        self._snapshot_timer = QTimer(self)
        self._snapshot_timer.setSingleShot(True)
        self._snapshot_timer.setInterval(500)
        self._snapshot_timer.timeout.connect(self._take_snapshot)

        self._apply_palette()
        self._apply_default_font()
        self.set_document(doc)

    # ---- settings ----------------------------------------------------

    def _resolve_theme_colors(self) -> None:
        """Pick the editor's accent colors: a user-customized link/highlight in
        Settings wins; otherwise (and always for the computed-reference color)
        use the active theme's defaults so they stay readable on its page bg."""
        from gui import theme as _theme
        ec = _theme.editor_colors(self._settings.theme)
        link = (self._settings.link_color
                if self._settings.link_color != DEFAULT_LINK_COLOR else ec.link)
        highlight = (self._settings.highlight_color
                     if self._settings.highlight_color != DEFAULT_HIGHLIGHT_COLOR
                     else ec.highlight)
        self._link_color = QColor(link)
        self._highlight_color = QColor(highlight)
        self._expr_color = QColor(ec.expression)

    def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        self._resolve_theme_colors()
        if settings.autosave_delay_ms > 0:
            self._timer.setInterval(settings.autosave_delay_ms)
        self._apply_palette()
        self._apply_default_font()
        # Re-derive link styling so both manual and auto-links pick up the
        # new color (anything where the user explicitly set a color is
        # preserved by _apply_link_over via PROP_USER_FG/UL).
        self._suspend_during(self._refresh_link_styles)
        # Re-run the autolink pass so toggling "auto link page names" takes
        # effect immediately (off strips derived links, on re-derives them).
        self._autolink()
        # Recolor existing references for the (possibly new) theme.
        self._suspend_during(self._refresh_expression_styles)
        # Re-render chart / random-tool posters for the (possibly new) theme.
        self._retheme_charts()
        self._retheme_randoms()
        # Sigil / cross-page settings may change values; recompute references.
        self._cascade_expressions()

    def _apply_palette(self) -> None:
        # Some platforms ignore per-fragment foreground for anchors and use
        # the palette's Link role instead, which can be near-black.
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Link, self._link_color)
        self.setPalette(palette)

    def _apply_default_font(self) -> None:
        size = self._settings.default_font_size
        font = self.document().defaultFont()
        if size > 0:
            font.setPointSize(size)
        # Hinting preference controls if glyphs snap to the pixel grid.
        # More hinting results in sharper text, but can distort shapes.
        # (Try NoSubpixelAntialias in the style strategy if red/blue color
        # fringing on thin strokes is distracting.)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        self.document().setDefaultFont(font)
        # Setting the widget font too makes editor.font().pointSize() reflect
        # the setting, so the ribbon's "current size" picks it up.
        widget_font = self.font()
        if size > 0:
            widget_font.setPointSize(size)
        widget_font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        self.setFont(widget_font)

    def _refresh_link_styles(self) -> None:
        spans: list[tuple[int, int, str, bool]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    if fmt.isAnchor():
                        start = frag.position()
                        spans.append((
                            start, start + frag.length(),
                            fmt.anchorHref(),
                            bool(fmt.boolProperty(PROP_MANUAL)),
                        ))
                it += 1
            block = block.next()
        for start, end, target, manual in spans:
            self._apply_link_over(start, end, target, manual)
        # Refresh autolinks so any newly-default link styling is applied to
        # auto-matched ranges as well.
        self._autolink()

    def _suspend_during(self, fn) -> None:
        prev, self._suspend = self._suspend, True
        try:
            fn()
        finally:
            self._suspend = prev

    # ---- load / save --------------------------------------------------

    def set_document(self, doc: PageDocument) -> None:
        """Public: load a document. Resets the undo stack to ``doc`` as the
        new baseline."""
        self._apply_document(doc)
        self.document().setModified(False)
        self._undo_stack = [doc]
        self._undo_pos = 0

    def _apply_document(self, doc: PageDocument) -> None:
        """Apply ``doc`` to the editor without touching the undo stack.
        Shared by ``set_document`` and snapshot restoration. Rebuilds the full
        block structure (prose runs and tables) so undo/restore preserve
        embedded structures."""
        # A pending timer would snapshot/autopass the load itself; stop both.
        self._autopass_timer.stop()
        self._snapshot_timer.stop()
        self._hide_all_media()  # overlaid players belong to the old content
        prev_suspend = self._suspend
        self._suspend = True
        try:
            # Reset the cursor's "current" char format BEFORE inserting —
            # otherwise the freshly-inserted text inherits whatever style the
            # cursor was sitting on (e.g. size 16 from a recent ribbon
            # action), and every character of the restored snapshot ends up
            # carrying it.
            self.setCurrentCharFormat(QTextCharFormat())
            self.clear()
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self._build_blocks(cursor, doc.blocks, top_level=True)
            self._autolink()
            self._cascade_expressions()
        finally:
            self._suspend = prev_suspend

    def _build_blocks(self, cursor: QTextCursor, blocks: list,
                      top_level: bool = False) -> None:
        """Insert an ordered list of blocks at ``cursor``. Consecutive text
        blocks get a paragraph break between them; a text block following a
        table reuses the table's auto-created trailing paragraph."""
        first = True
        prev_was_text = False
        for block in blocks:
            if isinstance(block, CalendarBlock):
                self._build_calendar_block(cursor, block)
                prev_was_text = False
            elif isinstance(block, TableBlock):
                self._build_table_block(cursor, block)
                prev_was_text = False
            else:  # TextBlock
                if not first and prev_was_text:
                    cursor.insertBlock()
                self._build_text_block(cursor, block)
                prev_was_text = True
            first = False

    def _build_text_block(self, cursor: QTextCursor, block: TextBlock) -> None:
        base = cursor.position()
        cursor.insertText(block.text)
        for span in block.formats:
            self._span_cursor(base + span.start, base + span.end) \
                .mergeCharFormat(_format_from_span(span))
        for link in block.links:
            cur = self._span_cursor(base + link.start, base + link.end)
            if link.suppressed:
                cur.mergeCharFormat(_suppressed_format())
            else:
                cur.mergeCharFormat(_link_format(link.target, link.manual))
        for expr in block.expressions:
            fmt = self._expression_format(expr.formula, "ref")
            self._span_cursor(base + expr.start, base + expr.end) \
                .mergeCharFormat(fmt)
        for image in block.images:
            self._register_image(image.src)
            self._span_cursor(base + image.start, base + image.start + 1) \
                .setCharFormat(self._image_format(image.src, image.width,
                                                  image.height))
        for video in block.videos:
            self._span_cursor(base + video.start, base + video.start + 1) \
                .setCharFormat(self._video_format(video.src, video.width,
                                                  video.height))
        for music in block.musics:
            self._span_cursor(base + music.start, base + music.start + 1) \
                .setCharFormat(self._music_format(music.src, music.width,
                                                  music.height))
        for cb in block.checkboxes:
            glyph = CHECKBOX_CHECKED if cb.checked else CHECKBOX_UNCHECKED
            # Replace the stored glyph so it always matches `checked`, keeping
            # any user formatting already applied (from block.formats above).
            cur = self._span_cursor(base + cb.start, base + cb.start + 1)
            cbase = _user_only_format(cur.charFormat())
            cur.insertText(glyph, self._checkbox_format(cb.checked, cbase))
        for chart in block.charts:
            self._span_cursor(base + chart.start, base + chart.start + 1) \
                .setCharFormat(self._chart_format(chart.spec))
        for rnd in block.randoms:
            self._span_cursor(base + rnd.start, base + rnd.start + 1) \
                .setCharFormat(self._random_format(rnd.spec))

    @staticmethod
    def _checkbox_format(checked: bool,
                         base: QTextCharFormat | None = None) -> QTextCharFormat:
        fmt = QTextCharFormat(base) if base is not None else QTextCharFormat()
        fmt.setProperty(PROP_CHECKBOX, True)
        fmt.setProperty(PROP_CHECKED, bool(checked))
        return fmt

    # ---- charts ------------------------------------------------------

    def _chart_series(self, spec: ChartSpec) -> list:
        """Resolve a spec's data to ``[(label, x, y), ...]``. Variables are
        evaluated against the page env; CSV columns are read from the stored
        copy. Returns [] when data can't be resolved (drawn as an empty plot)."""
        if spec.source == "csv":
            if not spec.csv or self.notebook is None:
                return []
            from gui.chart_render import read_csv_columns
            try:
                _headers, cols = read_csv_columns(
                    self.notebook.attachment_path(spec.csv))
            except OSError:
                return []
            x = cols.get(spec.x_col) if spec.x_col else None
            series = []
            for name in spec.y_cols:
                if name in cols:
                    series.append((name, x, cols[name]))
            return series
        # variables
        env = self._build_env()
        x = None
        if spec.x_expr:
            xv = evaluate(spec.x_expr, env, resolver=self._resolve_cross_page,
                          degrees=self._degrees)
            if isinstance(xv, list):
                x = xv
        series = []
        for expr in spec.y_exprs:
            yv = evaluate(expr, env, resolver=self._resolve_cross_page,
                          degrees=self._degrees)
            if yv is None:
                continue
            series.append((expr, x, yv if isinstance(yv, list) else [yv]))
        return series

    def _chart_format(self, spec: ChartSpec) -> QTextImageFormat:
        """Render ``spec`` to a poster image, register it under a fresh key,
        and return a QTextImageFormat tagged with the spec (JSON) for extraction
        and editing."""
        from gui.chart_render import render_chart
        from gui import theme as _theme
        series = self._chart_series(spec)
        image = render_chart(spec.kind, spec.title, spec.connect,
                             spec.width, spec.height, series,
                             colors=_theme.chart_colors(self._settings.theme),
                             dpr=max(1.0, float(self.devicePixelRatioF())))
        self._chart_seq += 1
        key = f"chart/{id(self)}/{self._chart_seq}"
        self.document().addResource(QTextDocument.ResourceType.ImageResource,
                                    QUrl(key), image)
        fmt = QTextImageFormat()
        fmt.setName(key)
        fmt.setWidth(spec.width)
        fmt.setHeight(spec.height)
        fmt.setProperty(PROP_CHART_KIND, True)
        fmt.setProperty(PROP_CHART_SPEC, json.dumps(spec_to_dict(spec)))
        fmt.setProperty(PROP_CHART_DATASIG, self._series_sig(series))
        return fmt

    @staticmethod
    def _series_sig(series) -> str:
        return str(hash(repr(series)))

    def _refresh_dynamic_charts(self) -> None:
        """Re-render variable-bound charts whose computed series changed since
        their last render (run on the idle tick — not snapshotted, so it
        doesn't pollute undo). CSV charts refresh only on explicit Refresh."""
        updates: list[tuple[int, ChartSpec]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().boolProperty(PROP_CHART_KIND):
                    cf = frag.charFormat()
                    try:
                        spec = spec_from_dict(
                            json.loads(cf.stringProperty(PROP_CHART_SPEC)))
                    except (ValueError, TypeError):
                        spec = None
                    if spec is not None and spec.source == "vars":
                        sig = self._series_sig(self._chart_series(spec))
                        if sig != cf.stringProperty(PROP_CHART_DATASIG):
                            updates.append((frag.position(), spec))
                it += 1
            block = block.next()
        if not updates:
            return
        prev = self._suspend
        self._suspend = True
        try:
            for start, spec in updates:
                self._span_cursor(start, start + 1).setCharFormat(
                    self._chart_format(spec))
        finally:
            self._suspend = prev
        self.viewport().update()

    def _retheme_charts(self) -> None:
        """Re-render every chart poster so it picks up the current theme's
        colors (run on a theme/settings change; not snapshotted)."""
        updates: list[tuple[int, ChartSpec]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().boolProperty(PROP_CHART_KIND):
                    try:
                        spec = spec_from_dict(json.loads(
                            frag.charFormat().stringProperty(PROP_CHART_SPEC)))
                    except (ValueError, TypeError):
                        spec = None
                    if spec is not None:
                        updates.append((frag.position(), spec))
                it += 1
            block = block.next()
        if not updates:
            return
        prev = self._suspend
        self._suspend = True
        try:
            for start, spec in updates:
                self._span_cursor(start, start + 1).setCharFormat(
                    self._chart_format(spec))
        finally:
            self._suspend = prev
        self.viewport().update()

    def _chart_spec_at(self, position: int):
        """(start, spec) of a chart at/just-before ``position``, else None."""
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().boolProperty(PROP_CHART_KIND):
                start = frag.position()
                if start <= position <= start + frag.length():
                    raw = frag.charFormat().stringProperty(PROP_CHART_SPEC)
                    try:
                        spec = spec_from_dict(json.loads(raw))
                    except (ValueError, TypeError):
                        spec = ChartSpec()
                    return (start, spec)
            it += 1
        return None

    def _import_chart_csv(self, spec: ChartSpec) -> bool:
        """Copy a CSV source into the notebook, rewriting ``spec.csv`` to the
        notebook-relative path. Returns False on failure."""
        if spec.source == "csv" and spec.csv and self.notebook is not None:
            try:
                spec.csv = self.notebook.add_attachment(spec.csv)
            except OSError as exc:
                QMessageBox.critical(self, "Chart",
                                     f"Could not import the CSV:\n{exc}")
                return False
        return True

    def insert_chart(self, spec: ChartSpec) -> None:
        if self.notebook is None or not self._import_chart_csv(spec):
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self.textCursor().insertImage(self._chart_format(spec))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _set_chart(self, start: int, spec: ChartSpec) -> None:
        """Re-render and apply ``spec`` over the chart char at ``start``."""
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).setCharFormat(
                self._chart_format(spec))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().markContentsDirty(start, 1)
        self.viewport().update()
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def edit_chart(self, start: int, spec: ChartSpec) -> None:
        from gui.insert import ChartDialog
        csv_abs = (str(self.notebook.attachment_path(spec.csv))
                   if spec.source == "csv" and spec.csv else None)
        dialog = ChartDialog(spec, csv_abs, self)
        if not dialog.exec() or dialog.spec is None:
            return
        new_spec = dialog.spec
        if not self._import_chart_csv(new_spec):
            return
        self._set_chart(start, new_spec)

    def refresh_chart(self, start: int, spec: ChartSpec) -> None:
        self._set_chart(start, spec)

    def resize_chart(self, start: int, spec: ChartSpec) -> None:
        from gui.insert import ImageSizeDialog
        dialog = ImageSizeDialog(spec.width, spec.height,
                                 spec.width, spec.height, self)
        if not dialog.exec():
            return
        spec.width, spec.height = dialog.width, dialog.height
        self._set_chart(start, spec)

    def _delete_chart(self, start: int) -> None:
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).removeSelectedText()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    # ---- random tools ------------------------------------------------

    def _random_format(self, spec: RandomSpec,
                       display_spec: RandomSpec | None = None,
                       anim: dict | None = None) -> QTextImageFormat:
        """Render a poster image under a fresh resource key and return a
        QTextImageFormat tagged with ``spec``. An animation frame passes
        ``display_spec``/``anim`` to draw an intermediate state while the
        tagged spec stays the committed outcome (so a save mid-animation
        persists the real result)."""
        from gui.random_render import render_random
        from gui import theme as _theme
        from page.random import default_size
        colors = dict(_theme.chart_colors(self._settings.theme))
        colors["accent"] = _theme.editor_colors(self._settings.theme).link
        image = render_random(display_spec or spec, colors,
                              dpr=max(1.0, float(self.devicePixelRatioF())),
                              anim=anim)
        self._random_seq += 1
        key = f"randposter/{id(self)}/{self._random_seq}"
        self.document().addResource(QTextDocument.ResourceType.ImageResource,
                                    QUrl(key), image)
        w, h = default_size(spec)
        fmt = QTextImageFormat()
        fmt.setName(key)
        fmt.setWidth(w)
        fmt.setHeight(h)
        fmt.setProperty(PROP_RANDOM_KIND, True)
        fmt.setProperty(PROP_RANDOM_SPEC,
                        json.dumps(random_spec_to_dict(spec)))
        return fmt

    def _iter_random_frags(self):
        """Yield ``(start, spec)`` for every random tool in the document
        (document().begin()/next() walks table-cell blocks too)."""
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if (frag.isValid()
                        and frag.charFormat().boolProperty(PROP_RANDOM_KIND)):
                    raw = frag.charFormat().stringProperty(PROP_RANDOM_SPEC)
                    try:
                        spec = random_spec_from_dict(json.loads(raw))
                    except (ValueError, TypeError):
                        spec = None
                    if spec is not None:
                        yield frag.position(), spec
                it += 1
            block = block.next()

    def _random_var_env(self, base_env: dict) -> dict:
        """Variables published by named random tools (``<sigil><name>`` —
        folded into _build_env so a roll cascades into the page's
        expressions). A text outcome that is itself an arithmetic expression
        (a spinner landing on ``num + 5``) publishes its evaluated value."""
        sigil = self._settings.variable_sigil
        eval_num = self._random_eval_num(base_env)
        env: dict[str, float] = {}
        for _pos, spec in self._iter_random_frags():
            if spec.name:
                value = random_numeric_result(spec, eval_num)
                if value is not None:
                    env[f"{sigil}{spec.name}"] = value
        return env

    def _random_at(self, position: int):
        """(start, spec) of a random tool at/just-before ``position``."""
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if (frag.isValid()
                    and frag.charFormat().boolProperty(PROP_RANDOM_KIND)):
                start = frag.position()
                if start <= position <= start + frag.length():
                    raw = frag.charFormat().stringProperty(PROP_RANDOM_SPEC)
                    try:
                        spec = random_spec_from_dict(json.loads(raw))
                    except (ValueError, TypeError):
                        spec = RandomSpec()
                    return (start, spec)
            it += 1
        return None

    def insert_random(self, spec: RandomSpec) -> None:
        if self.notebook is None:
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self.textCursor().insertImage(self._random_format(spec))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _set_random(self, start: int, spec: RandomSpec) -> None:
        """Re-render and apply ``spec`` over the random-tool char at ``start``."""
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).setCharFormat(
                self._random_format(spec))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().markContentsDirty(start, 1)
        self.viewport().update()
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _random_eval_num(self, env: dict):
        """A numeric-expression evaluator over ``env`` for the domain's
        activation functions (arrays are rejected — bounds are scalars)."""
        def eval_num(expr: str):
            value = evaluate(expr, env, resolver=self._resolve_cross_page,
                             degrees=self._degrees)
            return float(value) if isinstance(value, (int, float)) else None
        return eval_num

    def activate_random(self, start: int, spec: RandomSpec) -> None:
        """Roll the tool at ``start``: evaluate its expressions against the
        live page env, commit the outcome into the spec, re-render, and
        cascade (a named tool's result is a page variable). Spinners and
        cards play a short animation before the committed state lands."""
        self._finish_random_anim()  # a re-click lands the previous roll first
        before = copy.deepcopy(spec)  # pre-roll state, for animation frames
        env = self._build_env()
        specs_by_name = {s.name: s for _p, s in self._iter_random_frags()
                         if s.name}
        result = random_activate(spec, self._random_eval_num(env),
                                 lookup=specs_by_name.get)
        if result is None:
            QMessageBox.warning(
                self, "Random Tool",
                "Could not produce a result — check the tool's settings "
                "(bounds, sides, weights, or cards).")
            return
        stages = None
        if self.random_animations_enabled:
            if spec.kind == "spinner":
                stages = [("spin", before)]
            elif spec.kind == "cards":
                if not before.order and before.drawn:
                    # The click auto-reshuffled an exhausted deck: play the
                    # shuffle first, then draw from the freshly full deck.
                    mid = copy.deepcopy(spec)
                    mid.order = [spec.sel] + list(spec.order)
                    mid.drawn = []
                    mid.result, mid.sel = "", -1
                    stages = [("shuffle", before), ("draw", mid)]
                else:
                    stages = [("draw", before)]
        if stages is not None:
            self._start_random_anim(start, spec, stages)
        else:
            self._set_random(start, spec)
            self._cascade_expressions()

    # A roll animation swaps poster frames on a timer. Frames are cosmetic:
    # the outcome is already committed and every frame's format is tagged with
    # the final spec, so a save (or an interrupting second click) mid-spin
    # persists the real result. The tracked QTextCursor keeps the position
    # valid if the user edits elsewhere while it runs. An animation is a queue
    # of ``(mode, display_spec)`` stages played back to back — e.g. drawing on
    # an exhausted deck plays "shuffle" then "draw". Modes: "spin" (spinner),
    # "draw" (card flying to the discard pile), "shuffle" (cards riffling
    # back into one deck).
    _RAND_ANIM_FRAMES = {"spin": 22, "draw": 8, "shuffle": 16}
    _RAND_ANIM_INTERVAL = 40  # ms

    def _start_random_anim(self, start: int, final_spec: RandomSpec,
                           stages: list[tuple[str, RandomSpec]]) -> None:
        cursor = self._span_cursor(start, start + 1)
        timer = QTimer(self)
        timer.setInterval(self._RAND_ANIM_INTERVAL)
        timer.timeout.connect(self._random_anim_step)
        self._rand_anim = {
            "cursor": cursor,
            "timer": timer,
            "final": final_spec,
            "stages": stages,
            "stage": 0,
            "frame": 0,
        }
        self._random_anim_step()  # frame 0 right away
        timer.start()

    def _random_anim_frame_format(self, st: dict, t: float):
        """The poster format for animation progress ``t`` (0..1) of the
        current stage."""
        final: RandomSpec = st["final"]
        mode, before = st["stages"][st["stage"]]
        ease = 1 - (1 - t) ** 3  # decelerate
        if mode == "spin":
            n = max(1, len(final.sections))
            span = 360.0 / n
            sel = final.sel if 0 <= final.sel < n else 0
            landing = 90.0 - (sel + 0.5) * span
            # Two full extra turns, easing out into the landing offset.
            offset = landing + 720.0 * (1 - ease)
            return self._random_format(final, display_spec=before,
                                       anim={"spin_offset": offset})
        if mode == "shuffle":
            # Piles collapse back into one deck while the cards riffle.
            return self._random_format(final, display_spec=before,
                                       anim={"shuffle": ease})
        # draw: the pre-draw piles with a card in flight between them
        return self._random_format(final, display_spec=before,
                                   anim={"fly": ease})

    def _random_anim_step(self) -> None:
        st = self._rand_anim
        if st is None:
            return
        pos = st["cursor"].selectionStart()
        # The poster may be gone (undo, document reload) — just stop.
        if self._random_at(pos) is None:
            st["timer"].stop()
            self._rand_anim = None
            return
        frames = self._RAND_ANIM_FRAMES[st["stages"][st["stage"]][0]]
        if st["frame"] >= frames:
            if st["stage"] + 1 < len(st["stages"]):
                st["stage"] += 1
                st["frame"] = 0
                frames = self._RAND_ANIM_FRAMES[st["stages"][st["stage"]][0]]
            else:
                self._finish_random_anim()
                return
        t = st["frame"] / frames
        fmt = self._random_anim_frame_format(st, t)
        prev = self._suspend
        self._suspend = True
        try:
            self._span_cursor(pos, pos + 1).setCharFormat(fmt)
        finally:
            self._suspend = prev
        self.viewport().update()
        st["frame"] += 1

    def _finish_random_anim(self) -> None:
        """Land the in-flight animation immediately (last frame, snapshot,
        cascade). Safe to call when none is running."""
        st = self._rand_anim
        if st is None:
            return
        st["timer"].stop()
        self._rand_anim = None
        pos = st["cursor"].selectionStart()
        if self._random_at(pos) is None:
            return
        self._set_random(pos, st["final"])
        self._cascade_expressions()

    def shuffle_random(self, start: int, spec: RandomSpec) -> None:
        self._finish_random_anim()
        before = copy.deepcopy(spec)
        random_shuffle(spec)
        if self.random_animations_enabled:
            self._start_random_anim(start, spec, [("shuffle", before)])
        else:
            self._set_random(start, spec)
            self._cascade_expressions()

    def edit_random(self, start: int, spec: RandomSpec) -> None:
        from gui.insert import RandomDialog
        dialog = RandomDialog(spec, self)
        if not dialog.exec() or dialog.spec is None:
            return
        new_spec = dialog.spec
        new_spec.width, new_spec.height = spec.width, spec.height
        if new_spec.kind == spec.kind:
            if new_spec.kind == "cards":
                if new_spec.cards == spec.cards:
                    # Same deck: the shuffle/draw state survives an edit.
                    new_spec.order = list(spec.order)
                    new_spec.drawn = list(spec.drawn)
                    new_spec.result, new_spec.sel = spec.result, spec.sel
            else:
                new_spec.result, new_spec.sel = spec.result, spec.sel
        # A stale selection index (options were removed) must not render.
        limit = {"spinner": len(new_spec.sections),
                 "table": len(new_spec.rows),
                 "cards": len(new_spec.cards)}.get(new_spec.kind)
        if limit is not None and new_spec.sel >= limit:
            new_spec.sel, new_spec.result = -1, ""
        self._set_random(start, new_spec)
        self._cascade_expressions()

    def resize_random(self, start: int, spec: RandomSpec) -> None:
        from gui.insert import ImageSizeDialog
        from page.random import default_size
        w, h = default_size(spec)
        dialog = ImageSizeDialog(w, h, w, h, self)
        if not dialog.exec():
            return
        spec.width, spec.height = dialog.width, dialog.height
        self._set_random(start, spec)

    def _delete_random(self, start: int) -> None:
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).removeSelectedText()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()
        self._cascade_expressions()

    def _retheme_randoms(self) -> None:
        """Re-render every random-tool poster for the current theme (not
        snapshotted, like _retheme_charts)."""
        updates = list(self._iter_random_frags())
        if not updates:
            return
        prev = self._suspend
        self._suspend = True
        try:
            for start, spec in updates:
                self._span_cursor(start, start + 1).setCharFormat(
                    self._random_format(spec))
        finally:
            self._suspend = prev
        self.viewport().update()

    def _register_image(self, rel: str) -> None:
        """Load a stored attachment into the document's image resources under
        its notebook-relative path so a QTextImageFormat named ``rel`` renders."""
        path = self.notebook.attachment_path(rel)
        image = QImage(str(path))
        self.document().addResource(
            QTextDocument.ResourceType.ImageResource, QUrl(rel), image)

    def _image_format(self, rel: str, width: int = 0, height: int = 0
                      ) -> QTextImageFormat:
        """Format for an inline image. When it's displayed smaller than its
        natural size, register a smoothly pre-scaled copy (at the display size ×
        device pixel ratio) and point the format at that, so Qt draws it 1:1
        instead of doing a grainy paint-time downscale. The real ``rel`` is
        stashed in PROP_IMAGE_SRC for extraction/resize."""
        fmt = QTextImageFormat()
        fmt.setProperty(PROP_IMAGE_SRC, rel)
        name = rel
        if width and height and self.notebook is not None:
            src = QImage(str(self.notebook.attachment_path(rel)))
            if not src.isNull() and (width < src.width() or height < src.height()):
                dpr = max(1.0, float(self.devicePixelRatioF()))
                tw = max(1, int(round(width * dpr)))
                th = max(1, int(round(height * dpr)))
                scaled = src.scaled(
                    tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                scaled.setDevicePixelRatio(dpr)
                name = f"imgscaled/{rel}/{width}x{height}@{dpr:.2f}"
                self.document().addResource(
                    QTextDocument.ResourceType.ImageResource, QUrl(name), scaled)
        fmt.setName(name)
        if width:
            fmt.setWidth(width)
        if height:
            fmt.setHeight(height)
        return fmt

    def _video_format(self, rel: str, width: int = 0, height: int = 0
                      ) -> QTextImageFormat:
        """A video placeholder as a poster image (reliably laid out/painted),
        tagged with PROP_VIDEO_* so it's recognized as a video on click and
        extraction."""
        w = int(width) or DEFAULT_VIDEO_W
        h = int(height) or DEFAULT_VIDEO_H
        # Plain path-like key (no ':' scheme or '#' fragment, which QUrl would
        # mangle so the resource wouldn't resolve and the box would render gray).
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = f"videoposter/{rel}/{w}x{h}@{dpr:.2f}"
        self.document().addResource(QTextDocument.ResourceType.ImageResource,
                                    QUrl(key), _video_poster(rel, w, h, dpr))
        fmt = QTextImageFormat()
        fmt.setName(key)
        fmt.setWidth(w)
        fmt.setHeight(h)
        fmt.setProperty(PROP_VIDEO_KIND, True)
        fmt.setProperty(PROP_VIDEO_SRC, rel)
        fmt.setProperty(PROP_VIDEO_W, w)
        fmt.setProperty(PROP_VIDEO_H, h)
        return fmt

    def _build_table_block(self, cursor: QTextCursor, tbl: TableBlock) -> None:
        rows = max(1, tbl.rows)
        cols = max(1, tbl.cols)
        fmt = QTextTableFormat()
        fmt.setProperty(PROP_TABLE_NAME, tbl.name)
        fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        if tbl.col_widths and len(tbl.col_widths) == cols:
            fmt.setColumnWidthConstraints([
                QTextLength(QTextLength.Type.PercentageLength, float(w))
                for w in tbl.col_widths
            ])
        table = cursor.insertTable(rows, cols, fmt)
        for r in range(rows):
            for c in range(cols):
                blocks = []
                if r < len(tbl.cells) and c < len(tbl.cells[r]):
                    blocks = tbl.cells[r][c].blocks
                if blocks:
                    self._build_blocks(table.cellAt(r, c).firstCursorPosition(),
                                       blocks)
        # Park the build cursor in the paragraph Qt created after the table so
        # the next block fills it instead of creating a spurious empty one.
        cursor.setPosition(table.lastPosition())
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock)

    # ---- calendar ----------------------------------------------------

    @staticmethod
    def _day_number_format(date: str) -> QTextCharFormat:
        """Char format for a day-number label: tagged with its ISO date so the
        cell can be mapped back and the number stripped on extract."""
        fmt = QTextCharFormat()
        fmt.setProperty(PROP_CALENDAR_DAY, date)
        return fmt

    @staticmethod
    def _nav_format(direction: int) -> QTextCharFormat:
        """Char format for a ``‹``/``›`` nav arrow (direction -1 / +1)."""
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Weight.Bold)
        fmt.setProperty(PROP_CALENDAR_NAV, direction)
        return fmt

    def _build_calendar_block(self, cursor: QTextCursor,
                              cal: CalendarBlock) -> None:
        """Render a CalendarBlock as a QTextTable: a nav/title row, a weekday
        header row, then one row per week. Day cells get a tagged day-number
        line plus that date's stored content. The full model is stashed on the
        table format (PROP_CALENDAR_STATE) so off-screen months survive."""
        weeks = month_weeks(cal.year, cal.month, cal.week_start)
        headers = weekday_headers(cal.week_start)
        rows = 2 + len(weeks)
        cols = 7
        fmt = QTextTableFormat()
        fmt.setProperty(PROP_CALENDAR_KIND, True)
        fmt.setProperty(PROP_CALENDAR_STATE,
                        json.dumps(_calendar_block_to_json(cal)))
        fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        # Fixed column widths (equal by default) so columns don't auto-resize to
        # their content as the user types; they stay draggable.
        widths = cal.col_widths if len(cal.col_widths) == cols else [100 / cols] * cols
        fmt.setColumnWidthConstraints([
            QTextLength(QTextLength.Type.PercentageLength, float(w)) for w in widths
        ])
        table = cursor.insertTable(rows, cols, fmt)
        # Row 0: ‹  Month YYYY  › — arrows in the corner cells, a merged title.
        table.mergeCells(0, 1, 1, 5)
        table.cellAt(0, 0).firstCursorPosition().insertText("‹", self._nav_format(-1))
        table.cellAt(0, 6).firstCursorPosition().insertText("›", self._nav_format(+1))
        title = f"{month_name(cal.month)} {cal.year}"
        tcur = table.cellAt(0, 1).firstCursorPosition()
        tfmt = QTextCharFormat()
        tfmt.setFontWeight(QFont.Weight.Bold)
        tcur.insertText(title, tfmt)
        # Row 1: weekday headers.
        hfmt = QTextCharFormat()
        hfmt.setFontWeight(QFont.Weight.Bold)
        for c, label in enumerate(headers):
            table.cellAt(1, c).firstCursorPosition().insertText(label, hfmt)
        # Rows 2..: the weeks.
        for w, week in enumerate(weeks):
            for c, day in enumerate(week):
                if day == 0:
                    continue  # padding cell from an adjacent month
                date = iso_date(cal.year, cal.month, day)
                self._fill_day_cell(table.cellAt(w + 2, c), day, date,
                                    cal.entries.get(date))
        cursor.setPosition(table.lastPosition())
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock)

    def _fill_day_cell(self, cell, day: int, date: str, entry) -> None:
        """Write a day cell: the tagged day-number line, then ``entry``'s rich
        blocks (if any) in following paragraphs. Today's cell gets a thicker
        accent border so it stands out at a glance."""
        cur = cell.firstCursorPosition()
        cur.insertText(str(day), self._day_number_format(date))
        if entry is not None and entry.blocks:
            cur.insertBlock(QTextBlockFormat(), QTextCharFormat())
            self._build_blocks(cur, entry.blocks)
        # Explicitly set (or clear) the border every fill/rebuild — a cell
        # position's date changes across month navigation, and the frame-level
        # cell format isn't touched by clearing the cell's text.
        self._set_today_border(cell, date == self._today_iso())

    @staticmethod
    def _today_iso() -> str:
        import datetime
        return datetime.date.today().isoformat()

    def _set_today_border(self, cell, is_today: bool) -> None:
        """Give today's day cell a thicker solid accent border; otherwise clear
        any per-cell border override so it falls back to the table's default."""
        cf = QTextTableCellFormat()
        if is_today:
            for edge in ("Top", "Bottom", "Left", "Right"):
                getattr(cf, f"set{edge}Border")(1)
                getattr(cf, f"set{edge}BorderStyle")(
                    QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                getattr(cf, f"set{edge}BorderBrush")(self._link_color)
        cell.setFormat(cf)

    def reload(self) -> None:
        self.set_document(self.page.read_document())

    def to_document(self) -> PageDocument:
        """Extract the page as an ordered block list by walking the document's
        frame structure: prose runs become ``TextBlock``s (with block-local
        spans), ``QTextTable`` frames become ``TableBlock``s (recursing into
        cells)."""
        return PageDocument(blocks=self._extract_content(self.document().rootFrame()))

    def _extract_content(self, owner) -> list:
        """Walk a frame / table cell (anything with ``begin()``), returning its
        ordered blocks. Consecutive paragraphs coalesce into one ``TextBlock``;
        nested tables recurse."""
        out: list = []
        run: list = []  # consecutive QTextBlocks forming the current prose run

        def flush() -> None:
            tb = self._extract_text_run(run)
            run.clear()
            if tb is not None:
                out.append(tb)

        it = owner.begin()
        while not it.atEnd():
            child = it.currentFrame()
            if isinstance(child, QTextTable):
                flush()
                if child.format().boolProperty(PROP_CALENDAR_KIND):
                    out.append(self._extract_calendar(child))
                else:
                    out.append(self._extract_table(child))
            else:
                block = it.currentBlock()
                if block.isValid():
                    run.append(block)
            it += 1
        flush()
        return out

    def _extract_text_run(self, qblocks: list) -> TextBlock | None:
        """Build a ``TextBlock`` from consecutive QTextBlocks. Offsets are
        local to the run (paragraphs joined by ``\\n``; the block separator
        occupies one position, matching the join). Returns None for an empty
        run (e.g. the blank paragraph Qt keeps around a table)."""
        if not qblocks:
            return None
        run_start = qblocks[0].position()
        texts: list[str] = []
        links: list[Link] = []
        formats: list[FormatSpan] = []
        exprs: list[Expression] = []
        images: list[ImageSpan] = []
        videos: list[VideoSpan] = []
        musics: list[MusicSpan] = []
        checkboxes: list[CheckboxSpan] = []
        charts: list[ChartSpan] = []
        randoms: list[RandomSpan] = []
        for block in qblocks:
            texts.append(block.text())
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    start = frag.position() - run_start
                    end = start + frag.length()
                    if fmt.boolProperty(PROP_CHECKBOX):
                        checkboxes.append(CheckboxSpan(
                            start, fmt.boolProperty(PROP_CHECKED)))
                        # Fall through so any user formatting on the glyph is
                        # also captured as a FormatSpan (round-trips + survives
                        # a toggle). The glyph is never a video/music/image, so
                        # those branches below are skipped naturally.
                    if fmt.boolProperty(PROP_CHART_KIND):
                        raw = fmt.stringProperty(PROP_CHART_SPEC)
                        try:
                            spec = spec_from_dict(json.loads(raw))
                        except (ValueError, TypeError):
                            spec = ChartSpec()
                        charts.append(ChartSpan(start, spec))
                        it += 1
                        continue
                    if fmt.boolProperty(PROP_RANDOM_KIND):
                        raw = fmt.stringProperty(PROP_RANDOM_SPEC)
                        try:
                            rspec = random_spec_from_dict(json.loads(raw))
                        except (ValueError, TypeError):
                            rspec = RandomSpec()
                        randoms.append(RandomSpan(start, rspec))
                        it += 1
                        continue
                    if fmt.boolProperty(PROP_VIDEO_KIND):
                        videos.append(VideoSpan(
                            start, fmt.stringProperty(PROP_VIDEO_SRC),
                            fmt.intProperty(PROP_VIDEO_W),
                            fmt.intProperty(PROP_VIDEO_H)))
                        it += 1
                        continue
                    if fmt.boolProperty(PROP_MUSIC_KIND):
                        musics.append(MusicSpan(
                            start, fmt.stringProperty(PROP_MUSIC_SRC),
                            fmt.intProperty(PROP_MUSIC_W),
                            fmt.intProperty(PROP_MUSIC_H)))
                        it += 1
                        continue
                    if fmt.isImageFormat():
                        img = QTextImageFormat(fmt)
                        src = fmt.stringProperty(PROP_IMAGE_SRC) or img.name()
                        images.append(ImageSpan(
                            start, src,
                            int(img.width()), int(img.height())))
                        it += 1
                        continue
                    is_anchor = fmt.isAnchor()
                    if is_anchor:
                        links.append(Link(start, end, fmt.anchorHref(),
                                          bool(fmt.property(PROP_MANUAL))))
                    elif fmt.boolProperty(PROP_SUPPRESSED):
                        links.append(Link(start, end, "", True))
                    span = _user_span(start, end, fmt, is_anchor)
                    if span is not None:
                        formats.append(span)
                    if fmt.property(PROP_EXPR_KIND) == "ref":
                        formula = fmt.property(PROP_EXPR_FORMULA) or ""
                        if formula:
                            exprs.append(Expression(start, end, formula))
                it += 1
        tb = TextBlock(
            text="\n".join(texts),
            links=self._merge_links(links),
            formats=self._merge_formats(formats),
            expressions=self._merge_expressions(exprs),
            images=images,
            videos=videos,
            musics=musics,
            checkboxes=checkboxes,
            charts=charts,
            randoms=randoms,
        )
        if (not tb.text and not tb.links and not tb.formats
                and not tb.expressions and not tb.images and not tb.videos
                and not tb.musics and not tb.checkboxes and not tb.charts
                and not tb.randoms):
            return None
        return tb

    def _extract_table(self, table: QTextTable) -> TableBlock:
        rows, cols = table.rows(), table.columns()
        fmt = table.format()
        name = fmt.property(PROP_TABLE_NAME) or ""
        constraints = fmt.columnWidthConstraints()
        widths = [c.rawValue() for c in constraints] if constraints else []
        if widths and not any(widths):
            widths = []
        cells = [
            [CellContent(blocks=self._extract_content(table.cellAt(r, c)))
             for c in range(cols)]
            for r in range(rows)
        ]
        return TableBlock(name=str(name), rows=rows, cols=cols,
                          col_widths=list(widths), cells=cells)

    def _extract_calendar(self, table: QTextTable) -> CalendarBlock:
        """Rebuild a CalendarBlock: start from the stashed full model
        (PROP_CALENDAR_STATE — carries the off-screen months) and overlay the
        live day cells of the displayed month (so just-typed edits win)."""
        raw = table.format().stringProperty(PROP_CALENDAR_STATE)
        try:
            cal = _calendar_block_from_json(json.loads(raw))
        except (ValueError, TypeError):
            cal = CalendarBlock()
        constraints = table.format().columnWidthConstraints()
        widths = [c.rawValue() for c in constraints] if constraints else []
        cal.col_widths = widths if (widths and any(widths)) else []
        weeks = month_weeks(cal.year, cal.month, cal.week_start)
        for w, week in enumerate(weeks):
            for c, day in enumerate(week):
                if day == 0:
                    continue
                date = iso_date(cal.year, cal.month, day)
                blocks = self._extract_content(table.cellAt(w + 2, c))
                blocks = self._strip_leading_line(blocks)
                if blocks:
                    cal.entries[date] = CellContent(blocks=blocks)
                else:
                    cal.entries.pop(date, None)
        return cal

    @staticmethod
    def _strip_leading_line(blocks: list) -> list:
        """Drop the day-number line (the cell's first paragraph) from extracted
        cell blocks, shifting the first TextBlock's spans. Returns the entry's
        blocks (possibly empty)."""
        if not blocks or not isinstance(blocks[0], TextBlock):
            return blocks
        tb = blocks[0]
        nl = tb.text.find("\n")
        removed = len(tb.text) if nl == -1 else nl + 1

        def keep_range(spans):
            out = []
            for s in spans:
                if s.start >= removed:
                    s.start -= removed
                    s.end -= removed
                    out.append(s)
                elif s.end > removed:  # straddles the boundary — clamp
                    s.start = 0
                    s.end -= removed
                    out.append(s)
            return out

        def keep_point(spans):
            out = []
            for s in spans:
                if s.start >= removed:
                    s.start -= removed
                    out.append(s)
            return out

        tb.text = "" if nl == -1 else tb.text[removed:]
        tb.links = keep_range(tb.links)
        tb.formats = keep_range(tb.formats)
        tb.expressions = keep_range(tb.expressions)
        tb.images = keep_point(tb.images)
        tb.videos = keep_point(tb.videos)
        tb.musics = keep_point(tb.musics)
        tb.checkboxes = keep_point(tb.checkboxes)
        tb.charts = keep_point(tb.charts)
        empty = (not tb.text and not tb.links and not tb.formats
                 and not tb.expressions and not tb.images and not tb.videos
                 and not tb.musics and not tb.checkboxes and not tb.charts)
        return blocks[1:] if empty else blocks

    @staticmethod
    def _merge_expressions(spans: list[Expression]) -> list[Expression]:
        spans.sort(key=lambda x: x.start)
        merged: list[Expression] = []
        for span in spans:
            prev = merged[-1] if merged else None
            if (prev is not None and prev.end == span.start
                    and prev.formula == span.formula):
                prev.end = span.end
            else:
                merged.append(span)
        return merged

    @staticmethod
    def _merge_links(spans: list[Link]) -> list[Link]:
        spans.sort(key=lambda lk: lk.start)
        merged: list[Link] = []
        for span in spans:
            prev = merged[-1] if merged else None
            if (prev is not None and prev.end == span.start
                    and prev.target == span.target
                    and prev.manual == span.manual):
                prev.end = span.end
            else:
                merged.append(span)
        return merged

    @staticmethod
    def _merge_formats(spans: list[FormatSpan]) -> list[FormatSpan]:
        spans.sort(key=lambda fs: fs.start)
        merged: list[FormatSpan] = []
        for span in spans:
            prev = merged[-1] if merged else None
            same = (prev is not None and prev.end == span.start
                    and prev.bold == span.bold
                    and prev.italic == span.italic
                    and prev.underline == span.underline
                    and prev.strikethrough == span.strikethrough
                    and prev.font_size == span.font_size
                    and prev.color == span.color
                    and prev.background == span.background)
            if same:
                prev.end = span.end
            else:
                merged.append(span)
        return merged

    def schedule_save(self) -> None:
        """Run the idle handler soon (used by formatting changes which don't
        emit textChanged on their own). No-op when autosave is disabled."""
        if self._settings.autosave_delay_ms > 0:
            self._timer.start()

    def match_ranges(self, query: str, *, case_sensitive: bool = True,
                     whole_word: bool = False) -> list[tuple[int, int]]:
        """List of (start, end) ranges for every occurrence of ``query``."""
        if not query:
            return []
        flags = 0 if case_sensitive else re.IGNORECASE
        body = re.escape(query)
        if whole_word:
            body = r"(?<!\w)" + body + r"(?!\w)"
        try:
            pattern = re.compile(body, flags)
        except re.error:
            return []
        ranges: list[tuple[int, int]] = []
        for blk_start, blk_text, _blk in self._iter_doc_blocks():
            for m in pattern.finditer(blk_text):
                ranges.append((blk_start + m.start(), blk_start + m.end()))
        return ranges

    def scope_to_matches(self, ranges: list[tuple[int, int]]) -> None:
        """Remember a list of ranges so the next ribbon format action applies
        to all of them at once. One-shot: consumed by apply_format_to_scope
        or cleared explicitly."""
        self._match_scope = list(ranges)

    def has_match_scope(self) -> bool:
        return bool(self._match_scope)

    def clear_match_scope(self) -> None:
        self._match_scope = []

    def apply_format_to_scope(self, fmt: QTextCharFormat) -> None:
        ranges = self._match_scope
        if not ranges:
            return
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            for start, end in ranges:
                self._span_cursor(start, end).mergeCharFormat(fmt)
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self.schedule_save()
        self._match_scope = []

    def set_highlights(self, query: str, *, case_sensitive: bool = True,
                       whole_word: bool = False) -> int:
        """Paint a yellow background behind every match of ``query`` in this
        page using extraSelections. Returns the number of matches."""
        selections: list[QTextEdit.ExtraSelection] = []
        if query:
            flags = 0 if case_sensitive else re.IGNORECASE
            body = re.escape(query)
            if whole_word:
                body = r"(?<!\w)" + body + r"(?!\w)"
            try:
                pattern = re.compile(body, flags)
            except re.error:
                pattern = None
            if pattern is not None:
                fmt = QTextCharFormat()
                fmt.setBackground(self._highlight_color)
                for blk_start, blk_text, _blk in self._iter_doc_blocks():
                    for match in pattern.finditer(blk_text):
                        sel = QTextEdit.ExtraSelection()
                        sel.cursor = self._span_cursor(
                            blk_start + match.start(), blk_start + match.end())
                        sel.format = fmt
                        selections.append(sel)
        self.setExtraSelections(selections)
        return len(selections)

    def save(self) -> bool:
        if not self.document().isModified():
            return True
        try:
            self.page.write_document(self.to_document())
        except OSError as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save page:\n{exc}")
            return False
        self.document().setModified(False)
        return True

    # ---- auto-linking -------------------------------------------------

    def _on_text_changed(self) -> None:
        if self._suspend:
            return
        # Schedule the autopass (autolink + cascade) one event-loop tick
        # away.
        if not self._autopass_timer.isActive():
            self._autopass_timer.start()
        # Debounced snapshot for the undo stack — taken ~500ms after the
        # user pauses, so a burst of typing collapses into one undo step.
        self._snapshot_timer.start()
        if self._settings.autosave_delay_ms > 0:
            self._timer.start()
        # An edit above a playing media shifts it; keep the overlay aligned.
        self._reposition_media()

    def _run_autopass(self) -> None:
        if self._suspend:
            return
        # No edit-block wrap here — wrapping an empty pass (which is what
        # almost every keystroke produces, since most don't complete a page
        # name or change a definition) records a cursor-only entry on the
        # undo stack, leading to alternating "cursor moves to start" and
        # "one char removed" undo steps. _autolink and _cascade_expressions
        # internally wrap themselves in beginEditBlock only when they have
        # actual edits to make.
        self._autolink()
        self._cascade_expressions()
        # Bleed reset: only run setCurrentCharFormat (which itself is one
        # undo entry's worth of state change) when the cursor truly sits on
        # auto-link or expression styling.
        fmt = self.currentCharFormat()
        bleed = (
            (fmt.isAnchor() and not fmt.boolProperty(PROP_MANUAL))
            or fmt.property(PROP_EXPR_KIND) in ("def", "ref")
        )
        if bleed:
            plain = _user_only_format(fmt)
            plain.clearProperty(PROP_EXPR_KIND)
            plain.clearProperty(PROP_EXPR_FORMULA)
            self.setCurrentCharFormat(plain)

    # ---- snapshot-based undo -----------------------------------------

    def _take_snapshot(self) -> None:
        """Snapshot the current document onto the undo stack. Called by the
        debounce timer or forced by undo() before navigating away."""
        if self._suspend:
            return
        # Run the autopass first so the snapshot reflects the same state
        # the user is looking at (autolink + cascade already applied).
        if self._autopass_timer.isActive():
            self._autopass_timer.stop()
            self._run_autopass()
        doc = self.to_document()
        # Truncate any forward (redo) branch.
        self._undo_stack = self._undo_stack[: self._undo_pos + 1]
        # Skip if identical to the previous snapshot.
        if self._undo_stack and self._docs_equal(self._undo_stack[-1], doc):
            return
        self._undo_stack.append(doc)
        self._undo_pos = len(self._undo_stack) - 1
        # Cap memory at ~200 snapshots.
        excess = len(self._undo_stack) - 200
        if excess > 0:
            del self._undo_stack[:excess]
            self._undo_pos -= excess

    @staticmethod
    def _docs_equal(a: PageDocument, b: PageDocument) -> bool:
        # PageDocument.__eq__ compares the full block tree (text + spans +
        # tables/cells) via the dataclasses' generated __eq__.
        return a == b

    def undo(self) -> None:
        # Flush any pending snapshot first so the user doesn't lose what
        # they just typed (otherwise Ctrl+Z mid-burst would skip past the
        # current state).
        if self._snapshot_timer.isActive():
            self._snapshot_timer.stop()
            self._take_snapshot()
        if self._undo_pos <= 0:
            return
        self._undo_pos -= 1
        self._restore_snapshot()

    def redo(self) -> None:
        if self._undo_pos >= len(self._undo_stack) - 1:
            return
        self._undo_pos += 1
        self._restore_snapshot()

    def _restore_snapshot(self) -> None:
        self._apply_document(self._undo_stack[self._undo_pos])
        self.document().setModified(True)
        self.schedule_save()

    def _on_idle(self) -> None:
        if self._settings.auto_evaluate_expressions:
            self._convert_all_expressions()
        self._refresh_dynamic_charts()
        self.save()

    def _protected_ranges(self) -> list[tuple[int, int]]:
        ranges: list[tuple[int, int]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().boolProperty(PROP_MANUAL):
                    start = frag.position()
                    ranges.append((start, start + frag.length()))
                it += 1
            block = block.next()
        return ranges

    def _clear_auto_links(self) -> None:
        block = self.document().begin()
        clears: list[tuple[int, int, QTextCharFormat]] = []
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    if fmt.isAnchor() and not fmt.boolProperty(PROP_MANUAL):
                        start = frag.position()
                        clears.append((start, start + frag.length(),
                                       _user_only_format(fmt)))
                it += 1
            block = block.next()
        for start, end, fmt in clears:
            self._span_cursor(start, end).setCharFormat(fmt)

    def _autolink(self) -> None:
        # Compute the set of edits BEFORE touching the document. If there's
        # nothing to clear and nothing to apply, return without opening any
        # edit block — wrapping an empty pass would add a no-op entry to the
        # undo stack (a cursor-state-only entry) which alternates with the
        # user's keystrokes and ruins Ctrl+Z.
        clears = self._collect_auto_link_clears()
        # Auto-linking disabled: apply nothing. The clears still run, so any
        # previously derived auto link is stripped on this pass (manual links
        # are untouched — clears only collect non-manual anchors).
        if not self._settings.auto_link:
            index = {}
        else:
            index = self.notebook.name_index_from(self.page.path)
            try:
                self_id = self.notebook.rel_id(self.page.path)
                index = {n: i for n, i in index.items() if i != self_id}
            except ValueError:
                pass
        applications: list[tuple[int, int, str]] = []
        if index:
            protected = self._protected_ranges()
            names = sorted(index, key=len, reverse=True)
            pattern = re.compile("|".join(re.escape(n) for n in names))
            # Match per block (block.text()), converting to document positions
            # via the block start. Matching the whole toPlainText() would be
            # wrong once tables exist (offsets diverge from positions) and would
            # also let names span cell boundaries.
            for blk_start, blk_text, _blk in self._iter_doc_blocks():
                for match in pattern.finditer(blk_text):
                    start, end = match.start(), match.end()
                    if not self._word_boundary(blk_text, start, end):
                        continue
                    abs_start, abs_end = blk_start + start, blk_start + end
                    if not any(abs_start < pe and abs_end > ps
                               for ps, pe in protected):
                        applications.append(
                            (abs_start, abs_end, index[match.group()]))
        if not clears and not applications:
            return
        self._suspend = True
        block = self.textCursor()
        # Merge with the keystroke that triggered this pass (when there is one)
        # so a single Ctrl+Z reverts both the typing and the autolink styling.
        block.joinPreviousEditBlock()
        try:
            for start, end, fmt in clears:
                self._span_cursor(start, end).setCharFormat(fmt)
            for start, end, target in applications:
                self._apply_link_over(start, end, target, False)
        finally:
            block.endEditBlock()
            self._suspend = False

    def _collect_auto_link_clears(self) -> list[tuple[int, int, QTextCharFormat]]:
        block = self.document().begin()
        clears: list[tuple[int, int, QTextCharFormat]] = []
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    if fmt.isAnchor() and not fmt.boolProperty(PROP_MANUAL):
                        start = frag.position()
                        clears.append((start, start + frag.length(),
                                       _user_only_format(fmt)))
                it += 1
            block = block.next()
        return clears

    def _apply_link_over(self, start: int, end: int, target: str,
                         manual: bool) -> None:
        """Apply link styling over [start, end) per-fragment, respecting any
        user-set foreground/underline (so a user-colored link stays that
        color)."""
        actions: list[tuple[int, int, QTextCharFormat]] = []
        block = self.document().findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fs = max(frag.position(), start)
                    fe = min(frag.position() + frag.length(), end)
                    if fs < fe:
                        existing = frag.charFormat()
                        fmt = QTextCharFormat()
                        fmt.setAnchor(True)
                        fmt.setAnchorHref(target)
                        fmt.setProperty(PROP_MANUAL, manual)
                        if not existing.boolProperty(PROP_USER_FG):
                            fmt.setForeground(self._link_color)
                        if not existing.boolProperty(PROP_USER_UL):
                            fmt.setFontUnderline(True)
                        actions.append((fs, fe, fmt))
                it += 1
            block = block.next()
        for fs, fe, fmt in actions:
            self._span_cursor(fs, fe).mergeCharFormat(fmt)

    @staticmethod
    def _word_boundary(text: str, start: int, end: int) -> bool:
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        return not _WORD.match(before) and not _WORD.match(after)

    # ---- arithmetic expressions --------------------------------------

    def _expression_format(self, formula: str, kind: str,
                           base: QTextCharFormat | None = None) -> QTextCharFormat:
        fmt = QTextCharFormat(base) if base is not None else QTextCharFormat()
        fmt.setForeground(self._expr_color)
        fmt.setProperty(PROP_EXPR_KIND, kind)
        fmt.setProperty(PROP_EXPR_FORMULA, formula)
        return fmt

    def _refresh_expression_styles(self) -> None:
        """Re-tag every existing reference with the current expression color
        (text unchanged) so a live theme switch recolors open pages."""
        for start, end, formula in self._gather_existing_refs():
            cursor = self._span_cursor(start, end)
            cursor.mergeCharFormat(self._expression_format(
                formula, "ref", _user_only_format(cursor.charFormat())))

    @property
    def _degrees(self) -> bool:
        return self._settings.trig_units == "degrees"

    def _resolve_cross_page(self, name: str, page_rel: str):
        """Look up a variable defined on another page in the same notebook."""
        try:
            page = self.notebook.page_for_id(page_rel)
        except Exception:
            return None
        if not page.exists():
            return None
        try:
            text = page.read_document().full_text()
        except OSError:
            return None
        defs = find_definitions(text, self._settings.variable_sigil)
        env: dict[str, float] = {}
        for _s, _e, dname, formula in defs:
            value = evaluate(formula, env, degrees=self._degrees)
            env[dname] = value if value is not None else 0
            if dname == name:
                return value
        return env.get(name)

    def _gather_existing_refs(self) -> list[tuple[int, int, str]]:
        refs: list[tuple[int, int, str]] = []
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    if fmt.property(PROP_EXPR_KIND) == "ref":
                        formula = fmt.property(PROP_EXPR_FORMULA) or ""
                        if formula:
                            refs.append((frag.position(),
                                         frag.position() + frag.length(),
                                         formula))
                it += 1
            block = block.next()
        # Merge contiguous fragments with the same formula so one reference
        # split across fragments isn't rewritten piecewise.
        refs.sort()
        merged: list[tuple[int, int, str]] = []
        for start, end, formula in refs:
            if merged and merged[-1][1] == start and merged[-1][2] == formula:
                ps, _pe, pf = merged[-1]
                merged[-1] = (ps, end, pf)
            else:
                merged.append((start, end, formula))
        return merged

    def _gather_definitions(self, refs) -> list[tuple[str, str]]:
        """``(name, formula)`` for every ``name = expr`` definition in document
        order. When a definition's RHS is itself a computed reference (e.g.
        ``hours = days * 24`` evaluated to ``hours = 24``), the *reference's*
        stored formula is used instead of the displayed literal, so chained
        definitions cascade."""
        defs: list[tuple[str, str]] = []
        for blk_start, blk_text, _blk in self._iter_doc_blocks():
            for ds, de, name, rhs in find_definitions(
                blk_text, self._settings.variable_sigil
            ):
                abs_ds, abs_de = blk_start + ds, blk_start + de
                formula = rhs
                for rs, re_, rf in refs:
                    if (abs_ds <= rs and re_ <= abs_de
                            and self._text_at(rs, re_) == rhs):
                        formula = rf
                        break
                defs.append((name, formula))
        return defs

    def _apply_definitions(self, defs, env: dict) -> None:
        """Evaluate ``defs`` in order into ``env`` (later defs see earlier
        ones)."""
        for name, formula in defs:
            value = evaluate(formula, env,
                             resolver=self._resolve_cross_page,
                             degrees=self._degrees)
            env[name] = value if value is not None else 0

    def _build_env(self) -> dict[str, float]:
        """Map variable name -> value, scanning every block (including table
        cells) plus the variables published by named random tools.

        Definitions, table cells and random-tool variables can reference one
        another (a die feeds ``hp = die + 2``; a spinner option can read that
        ``hp`` back). When named random tools are present these mutual
        dependencies are resolved by iterating to a fixpoint; without them a
        single forward pass already suffices, so that fast path is preserved
        unchanged."""
        refs = self._gather_existing_refs()  # document positions
        defs = self._gather_definitions(refs)
        n_random = sum(1 for _p, s in self._iter_random_frags() if s.name)
        if n_random == 0:
            env: dict[str, float] = {}
            self._apply_definitions(defs, env)
            env.update(self._table_cell_env(env))
            return env
        # Fixpoint: each pass re-publishes random-tool variables against the
        # previous pass's full env, then recomputes definitions and cells on
        # top. Bounded by the longest possible dependency chain.
        env = {}
        for _ in range(len(defs) + n_random + 2):
            prev = dict(env)
            env = self._random_var_env(prev)
            self._apply_definitions(defs, env)
            env.update(self._table_cell_env(env))
            if env == prev:
                break
        return env

    def _iter_tables(self):
        """Yield every QTextTable in the document (descending into cells),
        paired with a name (the user's table name, or ``TableN`` for an unnamed
        / duplicate one so cell variables stay distinct)."""
        used: dict[str, int] = {}
        counter = [0]

        def name_for(table: QTextTable) -> str:
            raw = str(table.format().property(PROP_TABLE_NAME) or "").strip()
            counter[0] += 1
            if not raw:
                raw = f"Table{counter[0]}"
            if raw in used:
                used[raw] += 1
                raw = f"{raw}_{used[raw]}"
            else:
                used[raw] = 0
            return raw

        def walk(owner):
            it = owner.begin()
            while not it.atEnd():
                child = it.currentFrame()
                if isinstance(child, QTextTable):
                    # Calendars publish no cell variables — skip the whole
                    # subtree (nothing inside one becomes a variable either).
                    if child.format().boolProperty(PROP_CALENDAR_KIND):
                        it += 1
                        continue
                    yield child, name_for(child)
                    for r in range(child.rows()):
                        for c in range(child.columns()):
                            yield from walk(child.cellAt(r, c))
                it += 1

        yield from walk(self.document().rootFrame())

    def _cell_text(self, cell) -> str:
        cur = cell.firstCursorPosition()
        cur.setPosition(cell.lastCursorPosition().position(),
                        QTextCursor.MoveMode.KeepAnchor)
        return cur.selectedText().replace(" ", " ").strip()

    def _cell_source(self, cell, refs: list) -> str:
        """The expression a cell publishes from: if the whole cell is a single
        computed reference, its stored *formula* (so chained cell variables
        cascade like ``hours = days * 24`` does); otherwise the cell's literal
        text."""
        text = self._cell_text(cell)
        if not text:
            return ""
        lo, hi = cell.firstPosition(), cell.lastPosition()
        for s, e, formula in refs:
            if lo <= s and e <= hi and self._text_at(s, e) == text:
                return formula
        return text

    def _table_cell_env(self, base_env: dict) -> dict:
        """Publish each table cell that resolves to a number as a variable
        ``<sigil><TableName>_<A1>`` (e.g. ``Budget_A1`` or ``$Budget_A1``).

        Cells publish from their *formula* when they hold a reference, and the
        whole set is iterated to a fixpoint, so a chain of cell variables
        (A1 -> A2 -> A3) percolates fully in a single env build regardless of
        cell order."""
        sigil = self._settings.variable_sigil
        refs = self._gather_existing_refs()
        sources: list[tuple[str, str]] = []
        for table, name in self._iter_tables():
            for r in range(table.rows()):
                for c in range(table.columns()):
                    src = self._cell_source(table.cellAt(r, c), refs)
                    if src:
                        sources.append((f"{sigil}{name}_{cell_address(r, c)}",
                                        src))
        cell_vars: dict[str, float] = {}
        for _ in range(len(sources) + 1):
            changed = False
            for key, src in sources:
                value = evaluate(src, {**base_env, **cell_vars},
                                 resolver=self._resolve_cross_page,
                                 degrees=self._degrees)
                if value is not None and cell_vars.get(key) != value:
                    cell_vars[key] = value
                    changed = True
            if not changed:
                break
        return cell_vars

    def _cascade_expressions(self) -> None:
        """Recompute every *existing* reference. Does NOT create new
        references (that's the evaluate key or autosave) and does NOT style
        definition lines (they stay plain text)."""
        env = self._build_env()
        edits: list[tuple[int, int, str | None, str, str]] = []
        for start, end, formula in self._gather_existing_refs():
            value = evaluate(formula, env,
                             resolver=self._resolve_cross_page,
                             degrees=self._degrees)
            display = format_value(value)
            # Compare against the live text at those document positions (not a
            # toPlainText() slice, whose offsets diverge once tables exist).
            if self._text_at(start, end) != display:
                edits.append((start, end, display, formula, "ref"))
        if not edits:
            return
        prev_suspend = self._suspend
        self._suspend = True
        block = self.textCursor()
        block.joinPreviousEditBlock()
        try:
            self._apply_expression_edits(edits)
        finally:
            block.endEditBlock()
            self._suspend = prev_suspend

    def _convert_all_expressions(self) -> None:
        """Auto-detect every un-evaluated expression and convert it (used when
        auto-evaluation is enabled)."""
        prev_suspend = self._suspend
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            env = self._build_env()
            env_names = set(env)
            existing = self._gather_existing_refs()  # document positions
            edits: list[tuple[int, int, str | None, str, str]] = []
            # Scan each block's own text; candidates and skip ranges are
            # block-local, then converted to document positions via blk_start.
            for blk_start, blk_text, _blk in self._iter_doc_blocks():
                blk_end = blk_start + len(blk_text)
                skip = [(s, e) for s, e, *_ in find_definitions(
                    blk_text, self._settings.variable_sigil)]
                skip.extend((rs - blk_start, re_ - blk_start)
                            for rs, re_, _f in existing
                            if blk_start <= rs and re_ <= blk_end)
                for start, end, body in find_reference_candidates(
                    blk_text, env_names, skip,
                    sigil=self._settings.variable_sigil
                ):
                    value = evaluate(body, env,
                                     resolver=self._resolve_cross_page,
                                     degrees=self._degrees)
                    if value is not None:
                        edits.append((blk_start + start, blk_start + end,
                                      format_value(value), body, "ref"))
            self._apply_expression_edits(edits)
        finally:
            self._suspend = prev_suspend
            block.endEditBlock()
        # Recompute references afterwards so the cascade stays consistent.
        self._cascade_expressions()

    def _apply_expression_edits(
        self, edits: list[tuple[int, int, str | None, str, str]]
    ) -> None:
        # Apply back-to-front so earlier positions stay valid.
        for start, end, new_text, formula, kind in sorted(
            edits, key=lambda x: x[0], reverse=True
        ):
            cursor = self._span_cursor(start, end)
            base = _user_only_format(cursor.charFormat())
            fmt = self._expression_format(formula, kind, base)
            if new_text is None:
                self._span_cursor(start, end).mergeCharFormat(fmt)
            else:
                cursor.insertText(new_text, fmt)

    def evaluate_at_cursor(self) -> bool:
        """Convert the arithmetic expression the cursor is in/just after into a
        computed reference. Handles variable expressions, bare variable names,
        variable-free arithmetic (e.g. ``5^3``), and function calls
        (e.g. ``log(8, 2)``). Returns True if something was converted."""
        env = self._build_env()
        cursor = self.textCursor()
        pos = cursor.position()
        block = cursor.block()
        block_start = block.position()
        rel = pos - block_start
        line = block.text()

        # A definition's LHS (``name =``) is declarative: the evaluate key must
        # not touch the name (converting it into its value). But the RHS is an
        # ordinary expression and should collapse to its value when the cursor
        # sits in it — e.g. the evaluate key on ``y = x + 3`` turns the RHS into
        # a reference reading ``y = 8`` (whose stored formula still cascades via
        # _build_env). ``=`` is a boundary for find_expression_around, so the
        # candidate never reaches back over the name. When the cursor is on the
        # LHS we skip, so Enter there just starts a new line. A plain literal RHS
        # (``x = 5``) is already its own value, so nothing collapses and Enter
        # falls through to a newline.
        rhs_start = self._definition_rhs_start(line, rel)
        if rhs_start is not None and rel < rhs_start:
            return False

        result = find_expression_around(line, rel, env,
                                        self._resolve_cross_page,
                                        degrees=self._degrees,
                                        sigil=self._settings.variable_sigil)
        if result is None and env:
            # Fallback: a bare known variable name at the cursor.
            word, ws, we = self._identifier_at(line, rel)
            if word and word in env:
                result = (ws, we, word, env[word])
        if result is None:
            return False
        start, end, body, value = result
        display = format_value(value)
        # If the expression is already displaying its computed value (e.g. the
        # user just typed ``5`` and pressed the evaluate key), don't bother
        # tagging it — let the key fall through to its normal action.
        if body.strip() == display:
            return False
        abs_start, abs_end = block_start + start, block_start + end
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            target = self._span_cursor(abs_start, abs_end)
            fmt = self._expression_format(
                body, "ref", _user_only_format(target.charFormat())
            )
            target.insertText(display, fmt)
            self._reset_cursor_format()
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._cascade_expressions()
        self.schedule_save()
        return True

    def _definition_rhs_start(self, line: str, rel: int) -> int | None:
        """If ``rel`` is on a ``name = expr`` definition line, return the offset
        where its RHS (the expression after ``=``) begins; otherwise None. The
        evaluate key uses this to protect the declarative LHS (name/``=``) while
        still letting the RHS collapse to its value."""
        line = line.replace(" ", "\n").replace(" ", "\n")
        for m in definition_pattern(self._settings.variable_sigil).finditer(line):
            if m.start() <= rel <= m.end():
                return m.start(2)
        return None

    @staticmethod
    def _identifier_at(line: str, rel: int) -> tuple[str, int, int]:
        for match in re.finditer(r"[A-Za-z_]\w*", line):
            if match.start() <= rel <= match.end():
                return match.group(), match.start(), match.end()
        return "", -1, -1

    def _reset_cursor_format(self) -> None:
        fmt = self.currentCharFormat()
        plain = _user_only_format(fmt)
        plain.clearProperty(PROP_EXPR_KIND)
        plain.clearProperty(PROP_EXPR_FORMULA)
        self.setCurrentCharFormat(plain)

    def _reference_spans(self) -> list[tuple[int, int, str]]:
        return self._gather_existing_refs()

    def _explode_reference(self, start: int, end: int, formula: str) -> None:
        """Replace a reference's displayed value with its formula text and
        un-tag it, so it can be edited / deleted as plain text."""
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            cursor = self._span_cursor(start, end)
            plain = _user_only_format(cursor.charFormat())
            plain.clearProperty(PROP_EXPR_KIND)
            plain.clearProperty(PROP_EXPR_FORMULA)
            cursor.insertText(formula, plain)
            moved = self.textCursor()
            moved.setPosition(start + len(formula))
            self.setTextCursor(moved)
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)

    def _is_evaluate_key(self, event) -> bool:
        target = self._settings.expr_evaluate_key
        if not target:
            return False
        key = event.key()
        if key in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            key = Qt.Key.Key_Return
        try:
            combo = QKeyCombination(event.modifiers(), Qt.Key(key))
            pressed = QKeySequence(combo)
        except Exception:
            return False
        return pressed == QKeySequence(target)

    # ---- tables ------------------------------------------------------

    def insert_table(self, rows: int, cols: int, name: str = "") -> None:
        """Insert a table at the cursor and snapshot it for undo."""
        rows = max(1, rows)
        cols = max(1, cols)
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            fmt = QTextTableFormat()
            fmt.setProperty(PROP_TABLE_NAME, name)
            # Fill the editor width from the start (otherwise Qt renders a
            # tightly-compressed table that only expands once a column is set).
            fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
            cursor = self.textCursor()
            table = cursor.insertTable(rows, cols, fmt)
            self.setTextCursor(table.cellAt(0, 0).firstCursorPosition())
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    # ---- calendar ----------------------------------------------------

    def insert_calendar(self) -> None:
        """Insert a calendar for the current month at the cursor; snapshot it."""
        import datetime
        today = datetime.date.today()
        cal = CalendarBlock(year=today.year, month=today.month)
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._build_calendar_block(self.textCursor(), cal)
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    @staticmethod
    def _cell_nav_direction(cell):
        """If ``cell`` contains a nav-arrow glyph, its direction (-1/+1); else
        None. Used so only the arrow cells navigate — not the title beside
        them."""
        cur = cell.firstCursorPosition()
        last = cell.lastCursorPosition().position()
        block = cur.block()
        while block.isValid() and block.position() <= last:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().hasProperty(PROP_CALENDAR_NAV):
                    return frag.charFormat().intProperty(PROP_CALENDAR_NAV)
                it += 1
            block = block.next()
        return None

    def _calendar_nav_hit(self, point):
        """(table, direction) if ``point`` (viewport coords) is inside a calendar
        nav-arrow *cell*, else None. Cell-scoped so clicking the month title
        (the cell next to the arrow) never navigates."""
        cur = self.cursorForPosition(point)
        table = cur.currentTable()
        if table is None or not table.format().boolProperty(PROP_CALENDAR_KIND):
            return None
        direction = self._cell_nav_direction(table.cellAt(cur))
        return (table, direction) if direction else None

    # ---- calendar editability ---------------------------------------

    def _calendar_region(self, position: int) -> str:
        """Classify ``position`` within a calendar: 'protected' (nav/title/
        weekday header rows or a blank padding day cell), 'daynum' (the day-
        number line of a real day cell), 'entry' (a real day cell's editable
        area), or '' (not in a calendar)."""
        cur = QTextCursor(self.document())
        cur.setPosition(position)
        table = cur.currentTable()
        if table is None or not table.format().boolProperty(PROP_CALENDAR_KIND):
            return ""
        cell = table.cellAt(cur)
        if cell.row() <= 1:
            return "protected"  # nav/title + weekday header rows
        # A week-row cell is a real day only if it carries a day-number tag.
        numblock = self._cell_day_number_block(cell)
        if numblock is None:
            return "protected"  # padding cell bleeding from an adjacent month
        return "daynum" if cur.block() == numblock else "entry"

    @staticmethod
    def _cell_day_number_block(cell):
        """The QTextBlock holding ``cell``'s day-number (the tagged run), or
        None if the cell has no day number (a padding cell)."""
        cur = cell.firstCursorPosition()
        last = cell.lastCursorPosition().position()
        block = cur.block()
        while block.isValid() and block.position() <= last:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().hasProperty(PROP_CALENDAR_DAY):
                    return block
                it += 1
            block = block.next()
        return None

    def _calendar_blocks_edit(self, event) -> bool:
        """Guard edits inside calendars: refuse changes to controls / header /
        padding cells, and keep the day-number line intact (typing there drops
        into the day's note area instead). Returns True if the key was handled
        (swallowed or redirected)."""
        cursor = self.textCursor()
        key = event.key()
        text = event.text()
        is_typing = bool(text) and text.isprintable() and not (
            event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                 | Qt.KeyboardModifier.AltModifier
                                 | Qt.KeyboardModifier.MetaModifier))
        is_edit = is_typing or key in (
            Qt.Key.Key_Backspace, Qt.Key.Key_Delete,
            Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if not is_edit:
            return False
        # A selection touching a protected region: block the edit outright.
        if cursor.hasSelection():
            for pos in (cursor.selectionStart(), cursor.selectionEnd()):
                if self._calendar_region(pos) == "protected":
                    return True
            return False
        region = self._calendar_region(cursor.position())
        if region == "protected":
            return True  # uneditable cell
        if region == "daynum":
            if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                return True  # don't let the number be eaten
            # Typing or Enter on the number line: drop into the note area below.
            self._enter_day_note_area()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return True  # the move already opened a fresh note line
            return False  # let the character insert at the new cursor
        return False

    def _enter_day_note_area(self) -> None:
        """Move the cursor to the start of the editable note area of the day
        cell it's in, creating that paragraph after the day number if needed."""
        cursor = self.textCursor()
        table = cursor.currentTable()
        if table is None:
            return
        cell = table.cellAt(cursor)
        numblock = self._cell_day_number_block(cell)
        if numblock is None:
            return
        nxt = numblock.next()
        cell_last = cell.lastCursorPosition().position()
        if nxt.isValid() and nxt.position() <= cell_last:
            target = QTextCursor(nxt)  # existing note area
        else:
            c = QTextCursor(numblock)
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            c.insertBlock(QTextBlockFormat(), QTextCharFormat())
            target = c
        self.setTextCursor(target)

    def _navigate_calendar(self, table: QTextTable, delta: int) -> None:
        cal = self._extract_calendar(table)
        year, month = shift_month(cal.year, cal.month, delta)
        self._rebuild_calendar(table, cal, year, month)

    def _goto_calendar_month(self, table: QTextTable, year: int,
                             month: int) -> None:
        cal = self._extract_calendar(table)
        self._rebuild_calendar(table, cal, year, month)

    def _rebuild_calendar(self, table: QTextTable, cal: CalendarBlock,
                          year: int, month: int) -> None:
        """Re-project ``cal`` (its entries already capture the displayed
        month's live edits) onto ``year``/``month`` in place: grow/shrink the
        week rows, rewrite the title + every day cell, refresh the state."""
        new_cal = CalendarBlock(year=year, month=month, entries=cal.entries,
                                week_start=cal.week_start,
                                col_widths=cal.col_widths)
        weeks = month_weeks(year, month, new_cal.week_start)

        def fn() -> None:
            need = 2 + len(weeks)
            have = table.rows()
            if need > have:
                table.appendRows(need - have)
            elif need < have:
                table.removeRows(need, have - need)
            self._set_cell_text(table.cellAt(0, 1),
                                f"{month_name(month)} {year}", bold=True)
            for w, week in enumerate(weeks):
                for c, day in enumerate(week):
                    cell = table.cellAt(w + 2, c)
                    self._clear_cell(cell)
                    if day != 0:
                        date = iso_date(year, month, day)
                        self._fill_day_cell(cell, day, date,
                                            new_cal.entries.get(date))
                    else:
                        # Padding cell from an adjacent month: no _fill_day_cell
                        # call to reset the border, so explicitly clear a stale
                        # one this table position may have carried from a prior
                        # month's "today" cell.
                        self._set_today_border(cell, False)
            fmt = table.format()
            fmt.setProperty(PROP_CALENDAR_STATE,
                            json.dumps(_calendar_block_to_json(new_cal)))
            table.setFormat(fmt)
        self._modify_table(fn)

    def _clear_cell(self, cell) -> None:
        cur = cell.firstCursorPosition()
        cur.setPosition(cell.lastCursorPosition().position(),
                        QTextCursor.MoveMode.KeepAnchor)
        cur.removeSelectedText()

    def _set_cell_text(self, cell, text: str, bold: bool = False) -> None:
        self._clear_cell(cell)
        fmt = QTextCharFormat()
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        cell.firstCursorPosition().insertText(text, fmt)

    def _goto_calendar_dialog(self, table: QTextTable) -> None:
        from gui.insert import CalendarDialog
        cal = self._extract_calendar(table)
        dlg = CalendarDialog(self, cal.year, cal.month)
        if dlg.exec():
            year, month = dlg.result_year_month()
            self._goto_calendar_month(table, year, month)

    # ---- checklists --------------------------------------------------

    def insert_checklist(self, count: int = 1) -> None:
        """Insert ``count`` empty checklist items at the cursor, each on its
        own line. Clicking the checkbox toggles it; Return continues the list."""
        count = max(1, count)
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            cursor = self.textCursor()
            # Start on a fresh line if the current paragraph already has text.
            if cursor.block().text():
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                cursor.insertBlock()
            for i in range(count):
                if i:
                    cursor.insertBlock()
                self._insert_checkbox(cursor, False)
            self.setTextCursor(cursor)
            self._reset_cursor_format()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _insert_checkbox(self, cursor: QTextCursor, checked: bool) -> None:
        """Insert a checkbox glyph (tagged interactive) + a plain space."""
        glyph = CHECKBOX_CHECKED if checked else CHECKBOX_UNCHECKED
        cursor.insertText(glyph, self._checkbox_format(checked))
        cursor.insertText(" ", QTextCharFormat())

    def _checkbox_at(self, position: int):
        """(start, checked) of an interactive checkbox at/just-before
        ``position``, else None."""
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().boolProperty(PROP_CHECKBOX):
                start = frag.position()
                if start <= position <= start + frag.length():
                    return (start, frag.charFormat().boolProperty(PROP_CHECKED))
            it += 1
        return None

    def _toggle_checkbox(self, start: int, checked: bool) -> None:
        new_checked = not checked
        glyph = CHECKBOX_CHECKED if new_checked else CHECKBOX_UNCHECKED
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            cur = self._span_cursor(start, start + 1)
            # Preserve any user formatting on the glyph (size/color/bold/...).
            base = _user_only_format(cur.charFormat())
            cur.insertText(glyph, self._checkbox_format(new_checked, base))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _handle_checklist_return(self) -> bool:
        """Return on a checklist line: a new item if the line has content, or
        end the list (remove the checkbox) if the item is empty. Returns True
        when handled."""
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block = cursor.block()
        it = block.begin()
        first = it.fragment() if not it.atEnd() else None
        if (first is None or not first.isValid()
                or not first.charFormat().boolProperty(PROP_CHECKBOX)):
            return False
        line = block.text()
        has_content = line[1:].strip() != ""
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            if has_content:
                # Split here into a new checklist item (text after the cursor
                # moves down after the new checkbox).
                c = self.textCursor()
                c.insertBlock()
                c.setCharFormat(QTextCharFormat())
                self._insert_checkbox(c, False)
                self.setTextCursor(c)
            else:
                # Empty item: drop the checkbox, ending the list on a plain
                # (now empty) paragraph.
                c = self._span_cursor(block.position(),
                                      block.position() + len(line))
                c.insertText("", QTextCharFormat())
                self.setTextCursor(c)
            self._reset_cursor_format()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()
        return True

    # ---- images ------------------------------------------------------

    def insert_image(self, path) -> None:
        """Copy ``path`` into the notebook, then insert it at the cursor.
        Oversized images are scaled down to fit the editor width by default."""
        if self.notebook is None:
            return
        try:
            rel = self.notebook.add_attachment(path)
        except OSError as exc:
            QMessageBox.critical(self, "Insert Image",
                                 f"Could not copy the image:\n{exc}")
            return
        image = QImage(str(self.notebook.attachment_path(rel)))
        if image.isNull():
            QMessageBox.warning(self, "Insert Image",
                                "That file is not a readable image.")
            return
        self._register_image(rel)
        width = height = 0
        max_w = max(64, self.viewport().width() - 24)
        if image.width() > max_w:
            width = max_w
            height = round(image.height() * max_w / image.width())
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self.textCursor().insertImage(self._image_format(rel, width, height))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _image_at(self, position: int):
        """(start, src, width, height) of an image at/just-before ``position``."""
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            cf = frag.charFormat() if frag.isValid() else None
            if (cf is not None and cf.isImageFormat()
                    and not cf.boolProperty(PROP_VIDEO_KIND)
                    and not cf.boolProperty(PROP_MUSIC_KIND)
                    and not cf.boolProperty(PROP_CHART_KIND)
                    and not cf.boolProperty(PROP_RANDOM_KIND)):
                start = frag.position()
                if start <= position <= start + frag.length():
                    img = QTextImageFormat(cf)
                    src = cf.stringProperty(PROP_IMAGE_SRC) or img.name()
                    return (start, src, int(img.width()),
                            int(img.height()))
            it += 1
        return None

    def resize_image(self, start: int, rel: str,
                     cur_w: int, cur_h: int) -> None:
        from gui.insert import ImageSizeDialog
        natural = QImage(str(self.notebook.attachment_path(rel)))
        nat_w = natural.width() or cur_w or 1
        nat_h = natural.height() or cur_h or 1
        dialog = ImageSizeDialog(cur_w or nat_w, cur_h or nat_h,
                                 nat_w, nat_h, self)
        if not dialog.exec():
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).setCharFormat(
                self._image_format(rel, dialog.width, dialog.height))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _delete_image(self, start: int) -> None:
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            cursor = self._span_cursor(start, start + 1)
            cursor.removeSelectedText()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    # ---- videos ------------------------------------------------------

    def insert_video(self, path) -> None:
        """Copy ``path`` into the notebook and insert a playable video at the
        cursor (a placeholder until clicked)."""
        if self.notebook is None:
            return
        if not HAVE_MULTIMEDIA:
            QMessageBox.warning(self, "Insert Video",
                                "Video playback is unavailable (QtMultimedia "
                                "is not installed).")
            return
        try:
            rel = self.notebook.add_attachment(path)
        except OSError as exc:
            QMessageBox.critical(self, "Insert Video",
                                 f"Could not copy the video:\n{exc}")
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self.textCursor().insertImage(self._video_format(rel))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _video_at(self, position: int):
        """(start, src, width, height) of a video at/just-before ``position``."""
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().boolProperty(PROP_VIDEO_KIND):
                start = frag.position()
                if start <= position <= start + frag.length():
                    fmt = frag.charFormat()
                    return (start, fmt.stringProperty(PROP_VIDEO_SRC),
                            fmt.intProperty(PROP_VIDEO_W),
                            fmt.intProperty(PROP_VIDEO_H))
            it += 1
        return None

    def resize_video(self, start: int, rel: str,
                     cur_w: int, cur_h: int) -> None:
        self._resize_media("video", start, rel, cur_w, cur_h)

    def _delete_video(self, start: int) -> None:
        self._delete_media("video", start)

    # ---- music (audio) -----------------------------------------------

    def _music_format(self, rel: str, width: int = 0, height: int = 0
                      ) -> QTextImageFormat:
        """A music placeholder as a poster image, tagged PROP_MUSIC_*."""
        w = int(width) or DEFAULT_MUSIC_W
        h = int(height) or DEFAULT_MUSIC_H
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = f"musicposter/{rel}/{w}x{h}@{dpr:.2f}"
        self.document().addResource(QTextDocument.ResourceType.ImageResource,
                                    QUrl(key), _music_poster(rel, w, h, dpr))
        fmt = QTextImageFormat()
        fmt.setName(key)
        fmt.setWidth(w)
        fmt.setHeight(h)
        fmt.setProperty(PROP_MUSIC_KIND, True)
        fmt.setProperty(PROP_MUSIC_SRC, rel)
        fmt.setProperty(PROP_MUSIC_W, w)
        fmt.setProperty(PROP_MUSIC_H, h)
        return fmt

    def insert_music(self, path) -> None:
        """Copy ``path`` into the notebook and insert a playable music file."""
        if self.notebook is None:
            return
        if not HAVE_MULTIMEDIA:
            QMessageBox.warning(self, "Insert Music",
                                "Audio playback is unavailable (QtMultimedia "
                                "is not installed).")
            return
        try:
            rel = self.notebook.add_attachment(path)
        except OSError as exc:
            QMessageBox.critical(self, "Insert Music",
                                 f"Could not copy the music file:\n{exc}")
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self.textCursor().insertImage(self._music_format(rel))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _music_at(self, position: int):
        block = self.document().findBlock(position)
        if not block.isValid():
            return None
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().boolProperty(PROP_MUSIC_KIND):
                start = frag.position()
                if start <= position <= start + frag.length():
                    fmt = frag.charFormat()
                    return (start, fmt.stringProperty(PROP_MUSIC_SRC),
                            fmt.intProperty(PROP_MUSIC_W),
                            fmt.intProperty(PROP_MUSIC_H))
            it += 1
        return None

    def resize_music(self, start: int, rel: str,
                     cur_w: int, cur_h: int) -> None:
        self._resize_media("music", start, rel, cur_w, cur_h)

    def _delete_music(self, start: int) -> None:
        self._delete_media("music", start)

    # ---- shared media helpers (video + music) ------------------------

    def _media_format(self, kind: str, rel: str, w: int, h: int):
        return (self._video_format(rel, w, h) if kind == "video"
                else self._music_format(rel, w, h))

    def _media_info(self, kind: str, position: int):
        return (self._video_at(position) if kind == "video"
                else self._music_at(position))

    def _media_default_size(self, kind: str) -> tuple[int, int]:
        return ((DEFAULT_VIDEO_W, DEFAULT_VIDEO_H) if kind == "video"
                else (DEFAULT_MUSIC_W, DEFAULT_MUSIC_H))

    def _resize_media(self, kind: str, start: int, rel: str,
                      cur_w: int, cur_h: int) -> None:
        from gui.insert import ImageSizeDialog
        dw, dh = self._media_default_size(kind)
        w, h = cur_w or dw, cur_h or dh
        dialog = ImageSizeDialog(w, h, w, h, self)
        if not dialog.exec():
            return
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).setCharFormat(
                self._media_format(kind, rel, dialog.width, dialog.height))
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().markContentsDirty(start, 1)
        self.viewport().update()
        self._reposition_media()
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _delete_media(self, kind: str, start: int) -> None:
        if self._media_active.get(kind) and self._media_active[kind][0] == start:
            self._hide_media(kind)
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            self._span_cursor(start, start + 1).removeSelectedText()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    # ---- media playback overlay --------------------------------------

    def _ensure_media(self, kind: str) -> None:
        if kind in self._media_players:
            return
        player = QMediaPlayer(self)
        audio = QAudioOutput(self)
        player.setAudioOutput(audio)
        panel_cls = _VideoPanel if kind == "video" else _AudioPanel
        panel = panel_cls(player, audio,
                          lambda k=kind: self._hide_media(k), self.viewport())
        self._media_players[kind] = player
        self._media_audios[kind] = audio
        self._media_panels[kind] = panel

    def _play_media(self, kind: str, start: int, src: str) -> None:
        if not HAVE_MULTIMEDIA or self.notebook is None:
            return
        self._ensure_media(kind)
        # Only one media plays at a time.
        for other in list(self._media_active):
            if other != kind:
                self._hide_media(other)
        if self._media_active.get(kind) != (start, src):
            self._media_active[kind] = (start, src)
            self._media_players[kind].setSource(QUrl.fromLocalFile(
                str(self.notebook.attachment_path(src))))
        self._position_media(kind)
        self._media_panels[kind].show()
        self._media_panels[kind].raise_()
        self._media_players[kind].play()

    def _toggle_media(self, kind: str, start: int, src: str) -> None:
        panel = self._media_panels.get(kind)
        if (self._media_active.get(kind) == (start, src)
                and panel is not None and panel.isVisible()):
            panel.toggle()
        else:
            self._play_media(kind, start, src)

    def _position_media(self, kind: str) -> None:
        panel = self._media_panels.get(kind)
        active = self._media_active.get(kind)
        if panel is None or active is None:
            return
        start, _src = active
        info = self._media_info(kind, start)
        if info is None:
            self._hide_media(kind)
            return
        _s, _src2, w, h = info
        dw, dh = self._media_default_size(kind)
        caret = self.cursorRect(self._span_cursor(start, start))
        panel.setGeometry(QRect(caret.left(), caret.top(), w or dw, h or dh))

    def _reposition_media(self) -> None:
        for kind in list(self._media_active):
            if self._media_active.get(kind) is not None:
                self._position_media(kind)

    def _hide_media(self, kind: str) -> None:
        player = self._media_players.get(kind)
        panel = self._media_panels.get(kind)
        if player is not None:
            player.stop()
        if panel is not None:
            panel.hide()
        self._media_active[kind] = None

    def _hide_all_media(self) -> None:
        for kind in list(self._media_players):
            self._hide_media(kind)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reposition_media()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Posters/charts are first built before the editor is on its real
        # screen, so their device-pixel-ratio can be wrong (1.0) and they end
        # up upscaled/blurry. Re-render them once the editor is shown and the
        # true ratio is known.
        self._rerender_dpr_media()

    def _rerender_dpr_media(self) -> None:
        """Re-render video/music posters (and charts) at the current device
        pixel ratio, once, when it differs from what they were built with."""
        dpr = max(1.0, float(self.devicePixelRatioF()))
        if getattr(self, "_media_dpr", None) == dpr:
            return
        self._media_dpr = dpr
        jobs = []  # (start, new_format) — collected first; iteration-safe
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    cf = frag.charFormat()
                    start = frag.position()
                    if cf.boolProperty(PROP_VIDEO_KIND):
                        jobs.append((start, self._video_format(
                            cf.stringProperty(PROP_VIDEO_SRC),
                            cf.intProperty(PROP_VIDEO_W),
                            cf.intProperty(PROP_VIDEO_H))))
                    elif cf.boolProperty(PROP_MUSIC_KIND):
                        jobs.append((start, self._music_format(
                            cf.stringProperty(PROP_MUSIC_SRC),
                            cf.intProperty(PROP_MUSIC_W),
                            cf.intProperty(PROP_MUSIC_H))))
                it += 1
            block = block.next()
        prev = self._suspend
        self._suspend = True
        try:
            for start, fmt in jobs:
                self._span_cursor(start, start + 1).setCharFormat(fmt)
        finally:
            self._suspend = prev
        self._retheme_charts()  # charts too, in case they were built at dpr 1
        self._retheme_randoms()

    def _modify_table(self, fn) -> None:
        """Run a structural table edit ``fn`` with the usual bookkeeping:
        suspend autopass during the edit, then re-run autolink/cascade and
        snapshot so the change is undoable."""
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            fn()
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._autolink()
        self._cascade_expressions()
        self._snapshot_timer.stop()
        self._take_snapshot()
        self.schedule_save()

    def _handle_table_tab(self, event) -> bool:
        """Tab / Shift+Tab move to the next / previous cell when the cursor is
        inside a table. Tab past the last cell appends a new row. Returns True
        if handled (so the key doesn't insert a literal tab)."""
        cursor = self.textCursor()
        table = cursor.currentTable()
        if table is None:
            return False
        cell = table.cellAt(cursor)
        rows, cols = table.rows(), table.columns()
        idx = cell.row() * cols + cell.column()
        backward = (event.key() == Qt.Key.Key_Backtab
                    or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        is_calendar = table.format().boolProperty(PROP_CALENDAR_KIND)
        if is_calendar:
            # Hop only between real day cells, skipping controls / padding, and
            # never grow the fixed grid.
            step = -1 if backward else 1
            i = idx + step
            while 0 <= i < rows * cols:
                target = table.cellAt(i // cols, i % cols)
                if (target.isValid()
                        and self._cell_day_number_block(target) is not None):
                    self.setTextCursor(self._day_note_start(target))
                    return True
                i += step
            return True
        if backward:
            if idx == 0:
                return True  # at first cell; swallow rather than de-indent
            idx -= 1
        else:
            idx += 1
            if idx >= rows * cols:
                self._modify_table(lambda: table.appendRows(1))
                cols = table.columns()
        target = table.cellAt(idx // cols, idx % cols)
        if target.isValid():
            self.setTextCursor(target.firstCursorPosition())
        return True

    def _day_note_start(self, cell) -> QTextCursor:
        """A cursor at the start of ``cell``'s note area (the paragraph after
        the day number), or at the day number if there's no note yet."""
        numblock = self._cell_day_number_block(cell)
        if numblock is not None:
            nxt = numblock.next()
            if nxt.isValid() and nxt.position() <= cell.lastCursorPosition().position():
                return QTextCursor(nxt)
        return cell.firstCursorPosition()

    def _delete_table(self, table: QTextTable) -> None:
        def fn() -> None:
            count = table.rows()
            if count:
                table.removeRows(0, count)
        self._modify_table(fn)

    def _rename_table(self, table: QTextTable) -> None:
        # Resolve the *effective* current name (the user's name, or the TableN
        # fallback) so references to either get rewritten.
        old = ""
        for tbl, nm in self._iter_tables():
            if tbl.firstPosition() == table.firstPosition():
                old = nm
                break
        name, ok = QInputDialog.getText(
            self, "Rename Table", "Table name:",
            text=str(table.format().property(PROP_TABLE_NAME) or ""))
        if not ok:
            return
        new = name.strip()

        def fn() -> None:
            fmt = table.format()
            fmt.setProperty(PROP_TABLE_NAME, new)
            table.setFormat(fmt)
            if old and new and old != new:
                self._rename_cell_var_refs(old, new)
        self._modify_table(fn)

    def _rename_cell_var_refs(self, old: str, new: str) -> None:
        """Rewrite every expression formula on the page that references the
        renamed table's cell variables: ``<sigil>old_<A1>`` -> ``<sigil>new_<A1>``."""
        sigil = self._settings.variable_sigil
        prefix = re.escape(sigil) + re.escape(old) + r"_([A-Za-z]+\d+)"
        pattern = re.compile(rf"(?<![\w]){prefix}")
        repl = f"{sigil}{new}_" + r"\1"
        self._rewrite_ref_formulas(lambda f: pattern.sub(repl, f))

    def _rewrite_ref_formulas(self, transform) -> None:
        """Apply ``transform(formula) -> formula`` to every existing reference,
        re-tagging the span (text unchanged) when the formula changes. The
        following cascade recomputes displayed values against the new env."""
        edits: list[tuple[int, int, str]] = []
        for start, end, formula in self._gather_existing_refs():
            new_formula = transform(formula)
            if new_formula != formula:
                edits.append((start, end, new_formula))
        for start, end, new_formula in sorted(edits, key=lambda x: x[0],
                                              reverse=True):
            cursor = self._span_cursor(start, end)
            cursor.mergeCharFormat(
                self._expression_format(new_formula, "ref",
                                        _user_only_format(cursor.charFormat())))

    def _add_table_menu(self, menu, table: QTextTable, cell_cursor) -> None:
        if table.format().boolProperty(PROP_CALENDAR_KIND):
            self._add_calendar_menu(menu, table)
            return
        cell = table.cellAt(cell_cursor)
        r, c = cell.row(), cell.column()
        menu.addSeparator()
        menu.addAction("Insert Row Above",
                       lambda: self._modify_table(lambda: table.insertRows(r, 1)))
        menu.addAction("Insert Row Below",
                       lambda: self._modify_table(lambda: table.insertRows(r + 1, 1)))
        menu.addAction("Insert Column Left",
                       lambda: self._insert_column(table, c))
        menu.addAction("Insert Column Right",
                       lambda: self._insert_column(table, c + 1))
        menu.addSeparator()
        if table.rows() > 1:
            menu.addAction("Delete Row",
                           lambda: self._modify_table(lambda: table.removeRows(r, 1)))
        if table.columns() > 1:
            menu.addAction("Delete Column",
                           lambda: self._delete_column(table, c))
        menu.addAction("Rename Table...", lambda: self._rename_table(table))
        menu.addAction("Delete Table", lambda: self._delete_table(table))

    def _add_calendar_menu(self, menu, table: QTextTable) -> None:
        menu.addSeparator()
        menu.addAction("Previous Month",
                       lambda: self._navigate_calendar(table, -1))
        menu.addAction("Next Month",
                       lambda: self._navigate_calendar(table, +1))
        menu.addAction("Go to Month...",
                       lambda: self._goto_calendar_dialog(table))
        menu.addSeparator()
        menu.addAction("Delete Calendar", lambda: self._delete_table(table))

    def _apply_widths(self, table: QTextTable, widths: list[float]) -> None:
        total = sum(widths) or 1.0
        fmt = table.format()
        fmt.setColumnWidthConstraints([
            QTextLength(QTextLength.Type.PercentageLength, w / total * 100)
            for w in widths
        ])
        table.setFormat(fmt)

    def _insert_column(self, table: QTextTable, at: int) -> None:
        # Redistribute widths *as the column is added* (the new column takes an
        # average share) so the table doesn't visibly jump on the first drag.
        def fn() -> None:
            widths = self._table_column_widths(table)
            avg = sum(widths) / len(widths) if widths else 1.0
            widths.insert(min(at, len(widths)), avg)
            table.insertColumns(at, 1)
            self._apply_widths(table, widths)
        self._modify_table(fn)

    def _delete_column(self, table: QTextTable, at: int) -> None:
        def fn() -> None:
            widths = self._table_column_widths(table)
            if 0 <= at < len(widths):
                del widths[at]
            table.removeColumns(at, 1)
            if widths:
                self._apply_widths(table, widths)
        self._modify_table(fn)

    def keyPressEvent(self, event) -> None:
        # Intercept undo/redo so the keyboard shortcut goes through the
        # snapshot-based overrides (QTextEdit's C++ key handler would
        # otherwise call the document's undo directly and bypass them).
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
            return
        if event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
            return
        if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) \
                and self._handle_table_tab(event):
            return
        if self._calendar_blocks_edit(event):
            return
        if self._is_evaluate_key(event) and self.evaluate_at_cursor():
            return
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers()
                and self._handle_checklist_return()):
            return
        if self._maybe_explode_for_edit(event):
            return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, source) -> bool:
        # Accept drops/pastes of local media files and raw image data (both
        # handled in insertFromMimeData). The image branch matters because the
        # editor is setAcceptRichText(False), so Qt's default would reject
        # image data and disable (grey out) the context-menu Paste — even
        # though insertFromMimeData handles it fine.
        if _media_urls(source):
            return True
        if source.hasImage() and self.notebook is not None:
            return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        # Don't let paste (or drag-drop) land in an uneditable calendar cell.
        cursor = self.textCursor()
        if cursor.hasSelection():
            for pos in (cursor.selectionStart(), cursor.selectionEnd()):
                if self._calendar_region(pos) == "protected":
                    return
        if self._calendar_region(cursor.position()) == "protected":
            return
        if self._calendar_region(cursor.position()) == "daynum":
            self._enter_day_note_area()
        # A drag/paste of media files inserts real attachments (image / video /
        # music) at the cursor rather than dropping the raw file path as text.
        media = _media_urls(source)
        if media:
            self._insert_media_files(media)
            return
        # Raw image data (e.g. a copied screenshot) — capture it as a new
        # attachment so it persists, rather than Qt's transient inline image.
        if self._paste_image_data(source):
            return
        super().insertFromMimeData(source)

    def _insert_media_files(self, paths) -> None:
        """Insert each local media file at the cursor, by kind, in order."""
        for path in paths:
            kind = _media_kind(path)
            if kind == "image":
                self.insert_image(path)
            elif kind == "video":
                self.insert_video(path)
            elif kind == "music":
                self.insert_music(path)

    def _paste_image_data(self, source) -> bool:
        """If ``source`` carries raw image data (a copied screenshot/picture
        with no file URL), save it as a PNG attachment and insert it. Returns
        True when handled."""
        if self.notebook is None or not source.hasImage():
            return False
        data = source.imageData()
        if isinstance(data, QImage):
            image = data
        elif isinstance(data, QPixmap):
            image = data.toImage()
        else:
            image = QImage(data)
        if image.isNull():
            return False
        import os
        import shutil
        import tempfile
        # Write under a clean name so the stored attachment is "pasted-image.png"
        # (add_attachment makes it unique on collision), not a random temp name.
        tmpdir = tempfile.mkdtemp(prefix="cordage-paste-")
        tmp = os.path.join(tmpdir, "pasted-image.png")
        try:
            if not image.save(tmp, "PNG"):
                return False
            self.insert_image(tmp)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        return True

    # ---- printing ----------------------------------------------------

    def printable_document(self, printer) -> QTextDocument:
        """A clone of this editor's document with oversized images/posters
        scaled down to fit the printer's printable area, so wide images/charts
        aren't clipped off the right edge and tall images aren't cut at the page
        break when printing / exporting to PDF. (Text wraps and tables/calendars
        use percentage widths, so only fixed-pixel images need clamping.)"""
        from PySide6.QtGui import QPageLayout
        doc = self.document().clone(self)
        # Available content box in the document's 96-dpi logical pixels — the
        # unit QTextDocument.print_ lays out in, and the same unit image sizes
        # are stored in.
        paint = printer.pageLayout().paintRect(QPageLayout.Unit.Inch)
        margins = 2 * doc.documentMargin()
        avail_w = paint.width() * 96.0 - margins
        avail_h = paint.height() * 96.0 - margins
        if avail_w > 0 and avail_h > 0:
            self._shrink_oversized_images(doc, avail_w, avail_h)
        return doc

    @staticmethod
    def _shrink_oversized_images(doc: QTextDocument, avail_w: float,
                                 avail_h: float) -> None:
        """Scale every top-level image larger than the printable box down to fit
        (aspect-preserving). Natural-size images (no explicit width/height) are
        measured from their registered resource so they're clamped too. Targets
        are collected first, then applied, so reformatting doesn't invalidate
        the fragment iterator."""
        targets = []
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().isImageFormat():
                    img = frag.charFormat().toImageFormat()
                    w, h = img.width(), img.height()
                    if not (w and h):
                        res = doc.resource(
                            QTextDocument.ResourceType.ImageResource,
                            QUrl(img.name()))
                        nat = (res if isinstance(res, QImage)
                               else res.toImage() if isinstance(res, QPixmap)
                               else None)
                        if nat is not None and not nat.isNull():
                            w = w or nat.width()
                            h = h or nat.height()
                    if w and h:
                        scale = min(1.0, avail_w / w, avail_h / h)
                        if scale < 1.0:
                            img.setWidth(w * scale)
                            img.setHeight(h * scale)
                            targets.append((frag.position(), frag.length(), img))
                it += 1
            block = block.next()
        for pos, length, img in targets:
            cur = QTextCursor(doc)
            cur.setPosition(pos)
            cur.setPosition(pos + length, QTextCursor.MoveMode.KeepAnchor)
            cur.setCharFormat(img)

    def _maybe_explode_for_edit(self, event) -> bool:
        """Editing keys that would only *partially* change a reference first
        revert it to its formula (so it's editable as plain text). Deleting a
        reference whole — a selection that fully covers it, or backspacing a
        single-char value — just deletes it. Returns True if the key was
        consumed."""
        cursor = self.textCursor()
        key = event.key()
        is_backspace = key == Qt.Key.Key_Backspace
        is_delete = key == Qt.Key.Key_Delete
        text = event.text()
        is_typing = bool(text) and text.isprintable() and not (
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier
               | Qt.KeyboardModifier.AltModifier
               | Qt.KeyboardModifier.MetaModifier)
        )
        if not (is_backspace or is_delete or is_typing):
            return False
        spans = self._reference_spans()

        if cursor.hasSelection():
            sel_start, sel_end = cursor.selectionStart(), cursor.selectionEnd()
            # Explode only references the selection partially overlaps;
            # fully-covered references are removed by the normal delete.
            partial = [(s, e, f) for s, e, f in spans
                       if s < sel_end and e > sel_start
                       and not (sel_start <= s and e <= sel_end)]
            if partial:
                for s, e, f in sorted(partial, key=lambda x: x[0], reverse=True):
                    self._explode_reference(s, e, f)
                return True
            return False

        pos = cursor.position()
        for s, e, f in spans:
            inside = s < pos < e
            at_end = is_backspace and e == pos
            at_start = is_delete and s == pos
            if inside or at_end or at_start:
                # A single-char value being backspaced/deleted is removed whole.
                if (e - s == 1) and (at_end or at_start):
                    return False
                self._explode_reference(s, e, f)
                return True
        # Typing right at a reference boundary: make sure the new character
        # doesn't inherit the reference's styling/markers (no bleed).
        if is_typing:
            fmt = self.currentCharFormat()
            if (fmt.property(PROP_EXPR_KIND) in ("def", "ref")
                    or fmt.boolProperty(PROP_CHECKBOX)):
                # Don't let a typed char inherit a reference's or checkbox's
                # markers (e.g. typing left of a checkbox at block start, where
                # the cursor format follows the checkbox to its right).
                plain = _user_only_format(fmt)  # already drops these markers
                plain.clearProperty(PROP_EXPR_KIND)
                plain.clearProperty(PROP_EXPR_FORMULA)
                plain.clearProperty(PROP_CHECKBOX)
                plain.clearProperty(PROP_CHECKED)
                self.setCurrentCharFormat(plain)
        return False

    def _expression_at(self, position: int
                       ) -> tuple[int, int, str, str] | None:
        """(start, end, formula, kind) of the expression at ``position``."""
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    kind = fmt.property(PROP_EXPR_KIND)
                    if kind in ("def", "ref"):
                        start = frag.position()
                        end = start + frag.length()
                        if start <= position < end:
                            formula = fmt.property(PROP_EXPR_FORMULA) or ""
                            return (start, end, formula, kind)
                it += 1
            block = block.next()
        return None

    def edit_expression(self, start: int, end: int, formula: str,
                        kind: str) -> None:
        new_formula, ok = QInputDialog.getText(
            self, "Edit Formula", "Formula:", text=formula
        )
        if not ok:
            return
        new_formula = new_formula.strip()
        if not new_formula:
            return
        if kind == "def":
            # Definitions live in the page text as "name = formula". Rewrite
            # the RHS in place; the cascade will recompute references.
            name = self._text_at(start, end).split("=", 1)[0].strip()
            new_line = f"{name} = {new_formula}"
            self._suspend = True
            cursor = self._span_cursor(start, end)
            base = _user_only_format(cursor.charFormat())
            cursor.insertText(new_line, self._expression_format(new_formula, "def", base))
            self._suspend = False
        else:
            # References show a value; replace it with the new formula's value.
            value = evaluate(new_formula, self._current_env(),
                             resolver=self._resolve_cross_page,
                             degrees=self._degrees)
            if value is None:
                QMessageBox.warning(self, "Bad formula",
                                    "Could not evaluate the formula.")
                return
            display = format_value(value)
            self._suspend = True
            cursor = self._span_cursor(start, end)
            base = _user_only_format(cursor.charFormat())
            cursor.insertText(display, self._expression_format(new_formula, "ref", base))
            self._suspend = False
        self._cascade_expressions()
        self.document().setModified(True)
        self.schedule_save()

    def remove_expression(self, start: int, end: int) -> None:
        """Turn a tagged span back into plain text."""
        self._suspend = True
        cursor = self._span_cursor(start, end)
        plain = _user_only_format(cursor.charFormat())
        plain.clearProperty(PROP_EXPR_KIND)
        plain.clearProperty(PROP_EXPR_FORMULA)
        # Re-apply with no background hint so the span looks normal.
        self._span_cursor(start, end).setCharFormat(plain)
        self._suspend = False
        self.document().setModified(True)
        self.schedule_save()

    def insert_expression(self, formula: str) -> None:
        """Insert a reference span computed from ``formula`` at the cursor."""
        value = evaluate(formula, self._current_env(),
                         resolver=self._resolve_cross_page,
                         degrees=self._degrees)
        display = format_value(value)
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            cursor = self.textCursor()
            cursor.insertText(display, self._expression_format(formula, "ref"))
            # Reset the cursor's format so subsequent typing isn't tagged.
            plain = _user_only_format(cursor.charFormat())
            plain.clearProperty(PROP_EXPR_KIND)
            plain.clearProperty(PROP_EXPR_FORMULA)
            self.setCurrentCharFormat(plain)
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self._cascade_expressions()
        self.schedule_save()

    def _current_env(self) -> dict:
        env: dict[str, float] = {}
        for _blk_start, blk_text, _blk in self._iter_doc_blocks():
            for _s, _e, name, formula in find_definitions(
                blk_text, self._settings.variable_sigil
            ):
                value = evaluate(formula, env,
                                 resolver=self._resolve_cross_page,
                                 degrees=self._degrees)
                env[name] = value if value is not None else 0
        return env

    # ---- helpers ------------------------------------------------------

    def _span_cursor(self, start: int, end: int) -> QTextCursor:
        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def _iter_doc_blocks(self):
        """Yield (block_start_position, block_text, QTextBlock) for every
        paragraph in the document, descending into table cells (QTextBlock
        iteration naturally walks all blocks). Lets text operations stay
        block-relative — essential once frames make toPlainText() offsets
        diverge from document positions."""
        block = self.document().begin()
        while block.isValid():
            yield block.position(), block.text(), block
            block = block.next()

    def _text_at(self, start: int, end: int) -> str:
        """Current text between two document positions (single line)."""
        return self._span_cursor(start, end).selectedText()

    def _link_at(self, position: int) -> tuple[int, int, str, bool] | None:
        """(start, end, target, manual) of the link covering a position."""
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    start = frag.position()
                    end = start + frag.length()
                    fmt = frag.charFormat()
                    if fmt.isAnchor() and start <= position < end:
                        return (start, end, fmt.anchorHref(),
                                bool(fmt.property(PROP_MANUAL)))
                it += 1
            block = block.next()
        return None

    # ---- interactions -------------------------------------------------

    # ---- column-width dragging ---------------------------------------

    def _table_column_widths(self, table: QTextTable) -> list[float]:
        """Current column widths as percentages summing to 100. Falls back to
        equal widths when the table has no usable constraints."""
        cols = table.columns()
        constraints = table.format().columnWidthConstraints()
        if (constraints and len(constraints) == cols
                and any(c.rawValue() for c in constraints)):
            vals = [c.rawValue() or 0.0 for c in constraints]
            total = sum(vals) or 1.0
            return [v / total * 100 for v in vals]
        return [100.0 / cols] * cols

    def _set_table_widths_live(self, table: QTextTable,
                               widths: list[float]) -> None:
        """Apply column widths without snapshotting (used during a drag)."""
        prev = self._suspend
        self._suspend = True
        try:
            self._apply_widths(table, widths)
        finally:
            self._suspend = prev

    def _table_geometry(self, table: QTextTable):
        """Geometry of ``table`` in **viewport** coordinates: the list of
        per-column *border* x's (one per column, the visible left edge of each
        column) plus the table's right edge and vertical band. Derived from
        each first cell's cursorRect (already viewport-mapped, so immune to
        document-margin / scroll mistakes), shifted left by the cell inset
        (padding + border + half spacing) so a border sits on the visible line
        rather than at the text content-left."""
        cols = table.columns()
        fmt = table.format()
        # The content-left of a cell sits cellPadding + border + half-spacing in
        # from the column's visible border line; the extra ~1px nudge lands the
        # drag hotspot on the line itself rather than a pixel or two to its right.
        inset = fmt.cellPadding() + fmt.border() + fmt.cellSpacing() / 2 + 1.5
        # A calendar's row 0 has a merged title cell, so its first cells don't
        # line up with the columns — measure from row 1 (the weekday headers),
        # which is a full unmerged row.
        ref = 1 if fmt.boolProperty(PROP_CALENDAR_KIND) else 0
        lefts = [self.cursorRect(table.cellAt(ref, c).firstCursorPosition()).left()
                 - inset for c in range(cols)]
        rect = self.document().documentLayout().frameBoundingRect(table)
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        right = rect.right() - ox
        return lefts, right, rect.top() - oy, rect.bottom() - oy

    def _column_boundary_at(self, point) -> tuple[QTextTable, int] | None:
        """If ``point`` (viewport coords) is over an interior column boundary
        of a table, return (table, boundary_index); else None. Boundary i sits
        between column i and i+1, at column i+1's content-left edge."""
        cursor = self.cursorForPosition(point)
        table = cursor.currentTable()
        if table is None or table.columns() < 2:
            return None
        lefts, _right, top, bottom = self._table_geometry(table)
        if not (top <= point.y() <= bottom):
            return None
        for i in range(len(lefts) - 1):
            if abs(point.x() - lefts[i + 1]) <= 5:
                return (table, i)
        return None

    def _drag_column(self, point) -> None:
        table, index = self._col_drag
        lefts, right, _top, _bottom = self._table_geometry(table)
        widths = self._table_column_widths(table)
        # The dragged border splits the pair (index, index+1); that pair spans
        # from column ``index``'s left edge to column ``index+2``'s left edge
        # (or the table's right edge for the last pair).
        left_bound = lefts[index]
        right_bound = lefts[index + 2] if index + 2 < len(lefts) else right
        span = right_bound - left_bound
        if span <= 0:
            return
        combined = widths[index] + widths[index + 1]
        frac = (point.x() - left_bound) / span
        new_i = max(5.0, min(frac * combined, combined - 5.0))
        new = list(widths)
        new[index] = new_i
        new[index + 1] = combined - new_i
        self._set_table_widths_live(table, new)

    def _checkbox_hit(self, point):
        """(start, checked) when ``point`` (viewport coords) is within a
        checkbox glyph's rendered rect, else None. Bounding to the glyph rect
        avoids the cursor snapping to the checkbox when clicking the empty space
        to its right on an item with no text."""
        cur = self.cursorForPosition(point)
        pos = cur.position()
        cb = self._checkbox_at(pos) or self._checkbox_at(pos - 1)
        if cb is None:
            return None
        start = cb[0]
        r1 = self.cursorRect(self._span_cursor(start, start))
        r2 = self.cursorRect(self._span_cursor(start + 1, start + 1))
        left, right = min(r1.left(), r2.left()), max(r1.left(), r2.left())
        if not (left - 2 <= point.x() <= right + 2):
            return None
        if not (r1.top() <= point.y() <= r1.top() + r1.height()):
            return None
        return cb

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._column_boundary_at(event.position().toPoint())
            if hit is not None:
                self._col_drag = hit  # (table, boundary_index)
                return
            # A calendar nav arrow changes the displayed month on press.
            nav = self._calendar_nav_hit(event.position().toPoint())
            if nav is not None:
                self._navigate_calendar(nav[0], nav[1])
                return
            # Toggle a checkbox on press and consume the event, so it doesn't
            # move the cursor or begin a selection.
            cb = self._checkbox_hit(event.position().toPoint())
            if cb is not None:
                self._toggle_checkbox(cb[0], cb[1])
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._col_drag is not None:
            self._drag_column(event.position().toPoint())
            return
        point = event.position().toPoint()
        # Choose the hover cursor explicitly: split arrows over a column
        # border, a hand over a link, and the text I-beam everywhere else.
        if self._column_boundary_at(point) is not None:
            self.viewport().setCursor(Qt.CursorShape.SplitHCursor)
        elif self.anchorAt(point):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._col_drag is not None:
            self._col_drag = None
            self.viewport().unsetCursor()
            self.document().setModified(True)
            self._snapshot_timer.stop()
            self._take_snapshot()
            self.schedule_save()
            return
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.textCursor().hasSelection()):
            # Checkboxes and calendar nav arrows act on press (see
            # mousePressEvent); swallow the matching release so it doesn't move
            # the cursor.
            if self._checkbox_hit(event.position().toPoint()) is not None:
                return
            if self._calendar_nav_hit(event.position().toPoint()) is not None:
                return
            pos = self.cursorForPosition(event.position().toPoint()).position()
            # A click on a random-tool poster activates it (roll / spin / draw).
            rnd = self._random_at(pos) or self._random_at(pos - 1)
            if rnd is not None:
                self.activate_random(rnd[0], rnd[1])
                return
            for kind, info in (("video", self._video_at(pos) or self._video_at(pos - 1)),
                               ("music", self._music_at(pos) or self._music_at(pos - 1))):
                if info is None:
                    continue
                # If the player is already overlaid here, the panel handles
                # clicks itself — don't restart playback.
                panel = self._media_panels.get(kind)
                showing = (self._media_active.get(kind) is not None
                           and self._media_active[kind][0] == info[0]
                           and panel is not None and panel.isVisible())
                if not showing:
                    self._play_media(kind, info[0], info[1])
                return
            mode = self._settings.link_follow
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            should_follow = (
                mode == LINK_FOLLOW_SINGLE
                or (mode == LINK_FOLLOW_CTRL and ctrl)
            )
            if should_follow:
                pos = self.cursorForPosition(event.position().toPoint()).position()
                link = self._link_at(pos)
                if link and link[2]:
                    self.linkActivated.emit(link[2])
                    return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            # The first press already toggled the checkbox; swallow the
            # double-click so it neither selects the glyph nor toggles again.
            if self._checkbox_hit(event.position().toPoint()) is not None:
                return
            # A double-click on a nav arrow steps a second month (the first
            # press already stepped one), rather than selecting the glyph.
            point = event.position().toPoint()
            nav = self._calendar_nav_hit(point)
            if nav is not None:
                self._navigate_calendar(nav[0], nav[1])
                return
            # Other controls / header / padding cells: don't select-word.
            if self._calendar_region(
                    self.cursorForPosition(point).position()) == "protected":
                return
            # A double-click on a random tool must not select the glyph; the
            # second click's release rolls it again (see mouseReleaseEvent).
            dpos = self.cursorForPosition(point).position()
            if (self._random_at(dpos) or self._random_at(dpos - 1)) is not None:
                return
            if self._settings.link_follow == LINK_FOLLOW_DOUBLE:
                pos = self.cursorForPosition(event.position().toPoint()).position()
                link = self._link_at(pos)
                if link and link[2]:
                    self.linkActivated.emit(link[2])
                    return
        super().mouseDoubleClickEvent(event)

    @staticmethod
    def _remove_menu_action(menu, *labels) -> None:
        """Remove standard-menu actions matching ``labels`` (case-insensitive,
        ignoring accelerators), e.g. the built-in 'Delete'."""
        wanted = {label.lower() for label in labels}
        for act in menu.actions():
            text = act.text().replace("&", "").split("\t")[0].strip().lower()
            if text in wanted:
                menu.removeAction(act)

    def contextMenuEvent(self, event) -> None:
        menu = self.createStandardContextMenu()
        click_cursor = self.cursorForPosition(event.pos())
        pos = click_cursor.position()
        link = self._link_at(pos)
        expression = self._expression_at(pos)
        cursor = self.textCursor()
        table = click_cursor.currentTable()
        if table is not None:
            self._add_table_menu(menu, table, click_cursor)
        image = self._image_at(pos) or self._image_at(pos - 1)
        video = self._video_at(pos) or self._video_at(pos - 1)
        music = self._music_at(pos) or self._music_at(pos - 1)
        chart = self._chart_spec_at(pos) or self._chart_spec_at(pos - 1)
        rnd = self._random_at(pos) or self._random_at(pos - 1)
        is_calendar = (table is not None
                       and table.format().boolProperty(PROP_CALENDAR_KIND))
        # When an object carries its own "Delete X" (works on right-click even
        # with nothing selected), drop the standard selection "Delete" so there
        # aren't two delete entries.
        if (any(x is not None for x in (chart, rnd, video, music, image))
                or is_calendar):
            self._remove_menu_action(menu, "Delete")
        menu.addSeparator()
        if rnd is not None:
            rstart, rspec = rnd
            verb = {"number": "Roll", "die": "Roll Die", "spinner": "Spin",
                    "cards": "Draw Card", "table": "Roll"}.get(rspec.kind,
                                                               "Roll")
            menu.addAction(verb,
                           lambda: self.activate_random(rstart, rspec))
            if rspec.kind == "cards":
                menu.addAction("Shuffle Deck",
                               lambda: self.shuffle_random(rstart, rspec))
            menu.addAction("Edit Random Tool...",
                           lambda: self.edit_random(rstart, rspec))
            menu.addAction("Resize...",
                           lambda: self.resize_random(rstart, rspec))
            menu.addAction("Delete Random Tool",
                           lambda: self._delete_random(rstart))
        elif chart is not None:
            cstart, cspec = chart
            menu.addAction("Edit Chart...",
                           lambda: self.edit_chart(cstart, cspec))
            menu.addAction("Refresh Data",
                           lambda: self.refresh_chart(cstart, cspec))
            menu.addAction("Resize Chart...",
                           lambda: self.resize_chart(cstart, cspec))
            menu.addAction("Delete Chart",
                           lambda: self._delete_chart(cstart))
        elif video is not None:
            vstart, vrel, vw, vh = video
            menu.addAction("Play / Pause",
                           lambda: self._toggle_media("video", vstart, vrel))
            menu.addAction("Resize Video...",
                           lambda: self.resize_video(vstart, vrel, vw, vh))
            menu.addAction("Delete Video",
                           lambda: self._delete_video(vstart))
        elif music is not None:
            mstart, mrel, mw, mh = music
            menu.addAction("Play / Pause",
                           lambda: self._toggle_media("music", mstart, mrel))
            menu.addAction("Resize Player...",
                           lambda: self.resize_music(mstart, mrel, mw, mh))
            menu.addAction("Delete Music",
                           lambda: self._delete_music(mstart))
        elif image is not None:
            istart, irel, iw, ih = image
            menu.addAction("Resize Image...",
                           lambda: self.resize_image(istart, irel, iw, ih))
            menu.addAction("Delete Image",
                           lambda: self._delete_image(istart))
        elif link is not None:
            start, end, target, _ = link
            menu.addAction("Open Link",
                           lambda: self.linkActivated.emit(target))
            menu.addAction("Change Target...",
                           lambda: self._change_target(start, end))
            menu.addAction("Edit Display Text...",
                           lambda: self._edit_display(start, end))
            menu.addAction("Remove Link",
                           lambda: self._remove_link(start, end))
        elif expression is not None:
            s, e, formula, kind = expression
            label = "Edit Definition..." if kind == "def" else "Edit Formula..."
            menu.addAction(label,
                           lambda: self.edit_expression(s, e, formula, kind))
            menu.addAction("Remove Expression",
                           lambda: self.remove_expression(s, e))
        elif cursor.hasSelection():
            menu.addAction("Add Link...", self.add_link)
            menu.addAction("Compute as Expression",
                           self._make_expression_from_selection)
        menu.exec(event.globalPos())

    def _make_expression_from_selection(self) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return
        formula = cursor.selectedText().replace(" ", "\n").strip()
        if not formula:
            return
        value = evaluate(formula, self._current_env(),
                         resolver=self._resolve_cross_page,
                         degrees=self._degrees)
        if value is None:
            QMessageBox.warning(self, "Bad formula",
                                "Could not evaluate the selection as a formula.")
            return
        display = format_value(value)
        self._suspend = True
        base = _user_only_format(cursor.charFormat())
        cursor.insertText(display, self._expression_format(formula, "ref", base))
        self._suspend = False
        self.document().setModified(True)
        self._cascade_expressions()
        self.schedule_save()

    def _choose_target(self, title: str, current: str | None = None) -> str | None:
        """Pick a link target: another page, or an external web address.
        ``current`` pre-fills the dialog when editing an existing link."""
        from gui.insert import LinkTargetDialog
        labels = self.notebook.page_labels() if self.notebook is not None else []
        dialog = LinkTargetDialog(labels, self, title, current)
        if dialog.exec():
            return dialog.result_target()
        return None

    def _set_manual_link(self, start: int, end: int, target: str) -> None:
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            self._apply_link_over(start, end, target, True)
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self.save()

    def _replace_format(self, start: int, end: int,
                        transform) -> None:
        """Walk fragments in [start,end) and replace each with transform(fmt).
        Swaps link styling for suppressed/plain while keeping user formatting
        that varies across the range."""
        actions: list[tuple[int, int, QTextCharFormat]] = []
        block = self.document().findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fs = max(frag.position(), start)
                    fe = min(frag.position() + frag.length(), end)
                    if fs < fe:
                        actions.append((fs, fe, transform(frag.charFormat())))
                it += 1
            block = block.next()
        self._suspend = True
        eb = self.textCursor()
        eb.beginEditBlock()
        try:
            for fs, fe, fmt in actions:
                self._span_cursor(fs, fe).setCharFormat(fmt)
        finally:
            eb.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self.save()

    def add_link(self) -> None:
        """Public entry point so a menu/shortcut can call into the editor."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            QMessageBox.information(self, "Add Link",
                                    "Select some text to make into a link.")
            return
        target = self._choose_target("Add Link")
        if target:
            self._set_manual_link(cursor.selectionStart(),
                                  cursor.selectionEnd(), target)

    def _change_target(self, start: int, end: int) -> None:
        link = self._link_at(start)
        current = link[2] if link else None
        target = self._choose_target("Change Target", current)
        if target:
            self._set_manual_link(start, end, target)

    def _edit_display(self, start: int, end: int) -> None:
        link = self._link_at(start)
        if link is None:
            return
        current = self._text_at(start, end)
        text, ok = QInputDialog.getText(self, "Edit Display Text",
                                        "Display text:", text=current)
        if not ok or not text or text == current:
            return
        self._suspend = True
        block = self.textCursor()
        block.beginEditBlock()
        try:
            cursor = self._span_cursor(start, end)
            # Replace text using only the user formatting at the start of the
            # span, then re-apply link styling so user formatting (bold etc.)
            # is kept.
            base = _user_only_format(cursor.charFormat())
            cursor.insertText(text, base)
            new_end = start + len(text)
            self._apply_link_over(start, new_end, link[2], True)
        finally:
            block.endEditBlock()
            self._suspend = False
        self.document().setModified(True)
        self.save()

    def clear_formatting(self) -> None:
        """Strip every char-format attribute (formatting, links, suppression)
        from the selection — or the cursor itself when nothing is selected,
        so the next characters the user types are also plain."""
        cursor = self.textCursor()
        if cursor.hasSelection():
            self._replace_format(cursor.selectionStart(), cursor.selectionEnd(),
                                 lambda _f: QTextCharFormat())
        # Reset the cursor's "current" format so future typing is plain too.
        self._suspend = True
        self.setCurrentCharFormat(QTextCharFormat())
        self._suspend = False

    def _remove_link(self, start: int, end: int) -> None:
        # Strip the link's anchor/visuals but keep the user's formatting, and
        # mark the span suppressed so auto-linking won't immediately re-add it.
        def transform(fmt: QTextCharFormat) -> QTextCharFormat:
            new = _user_only_format(fmt)
            new.setProperty(PROP_SUPPRESSED, True)
            new.setProperty(PROP_MANUAL, True)
            return new
        self._replace_format(start, end, transform)


class PageTabs(QTabWidget):
    statusMessage = Signal(str)
    currentPageChanged = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setDocumentMode(True)
        self.notebook: Notebook | None = None
        self.settings: Settings = Settings()
        self._editors: dict[str, PageEditor] = {}
        self.tabCloseRequested.connect(self._close_tab)
        self.currentChanged.connect(self._current_changed)

    def apply_settings(self, settings: Settings) -> None:
        self.settings = settings
        for editor in self._editors.values():
            editor.apply_settings(settings)

    def set_notebook(self, notebook: Notebook) -> None:
        self.close_all()
        self.notebook = notebook

    @staticmethod
    def _key(page: Page) -> str:
        return str(page.path.resolve())

    def open_page(self, page: Page) -> None:
        if self.notebook is None:
            return
        key = self._key(page)
        existing = self._editors.get(key)
        if existing is not None:
            self.setCurrentWidget(existing)
            existing.setFocus()
            return
        try:
            doc = page.read_document()
        except OSError as exc:
            QMessageBox.critical(self, "Open failed", f"Could not open page:\n{exc}")
            return
        editor = PageEditor(page, doc, self.notebook, self.settings, self)
        self._editors[key] = editor
        self.addTab(editor, page.name)
        editor.document().modificationChanged.connect(
            lambda modified, e=editor: self._modification_changed(e, modified)
        )
        editor.linkActivated.connect(self._follow)
        self.setCurrentWidget(editor)
        editor.setFocus()

    def _follow(self, target: str) -> None:
        if not target:
            return
        if _is_external_url(target):
            QDesktopServices.openUrl(QUrl(target))
            return
        if self.notebook is None:
            return
        page = self.notebook.page_for_id(target)
        if page.exists():
            self.open_page(page)
        else:
            self.statusMessage.emit(f"Missing linked page: {target}")

    def current_editor(self) -> PageEditor | None:
        widget = self.currentWidget()
        return widget if isinstance(widget, PageEditor) else None

    def open_paths(self) -> list[Path]:
        return [self.widget(i).page.path for i in range(self.count())]

    def active_path(self) -> Path | None:
        editor = self.current_editor()
        return editor.page.path if editor is not None else None

    def flush_all(self) -> None:
        for editor in list(self._editors.values()):
            editor.save()

    def reload_all(self) -> None:
        """Re-read every open editor from disk (after a notebook-wide on-disk
        edit) so open tabs reflect the change and don't re-save stale content.
        A tab whose file was deleted out from under it (e.g. in the OS file
        manager) is skipped rather than crashing the reload."""
        for editor in list(self._editors.values()):
            if editor.page.exists():
                editor.reload()

    def close_all(self) -> None:
        self.flush_all()
        while self.count():
            self.removeTab(0)
        self._editors.clear()

    def close_path(self, path: Path | str) -> bool:
        key = str(Path(path).resolve())
        editor = self._editors.pop(key, None)
        if editor is None:
            return False
        editor.save()
        index = self.indexOf(editor)
        if index != -1:
            self.removeTab(index)
        return True

    def close_under(self, folder: Path | str) -> None:
        root = Path(folder).resolve()
        for key, editor in list(self._editors.items()):
            if Path(key).is_relative_to(root):
                editor.save()
                index = self.indexOf(editor)
                if index != -1:
                    self.removeTab(index)
                del self._editors[key]

    # ---- internal -----------------------------------------------------

    def _modification_changed(self, editor: PageEditor, modified: bool) -> None:
        index = self.indexOf(editor)
        if index != -1:
            self.setTabText(index, ("*" if modified else "") + editor.page.name)
        if editor is self.currentWidget():
            self._emit_status(editor)

    def _current_changed(self, index: int) -> None:
        widget = self.widget(index)
        if isinstance(widget, PageEditor):
            self._emit_status(widget)
            self.currentPageChanged.emit(widget.page.path)
        else:
            self.statusMessage.emit("")
            self.currentPageChanged.emit(None)

    def _emit_status(self, editor: PageEditor) -> None:
        state = "modified" if editor.document().isModified() else "saved"
        self.statusMessage.emit(f"{editor.page.name} — {state}")

    def _close_tab(self, index: int) -> None:
        widget = self.widget(index)
        if isinstance(widget, PageEditor):
            widget.save()
            self._editors.pop(self._key(widget.page), None)
        self.removeTab(index)

    def removeTab(self, index: int) -> None:
        # Stop any playing media before the editor goes away — otherwise the
        # player keeps running headless and a reopened tab overlays a second one.
        widget = self.widget(index)
        if isinstance(widget, PageEditor):
            widget._hide_all_media()
        super().removeTab(index)
