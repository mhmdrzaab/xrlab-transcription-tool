"""Custom-painted controls: record button, language pills, chips, mic chip, VU meter."""
from __future__ import annotations

import time

from PySide6.QtCore import (Property, QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QMenu, QSizePolicy, QWidget

from src.gui.theme import icons
from src.gui.theme.manager import theme
from src.gui.theme.tokens import MOTION, TYPE


def _focus_ring(p: QPainter, rect: QRectF, radius: float) -> None:
    pen = QPen(theme().c("accent"), 2)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)


class _Themed:
    def _connect_theme(self):
        theme().changed.connect(self.update)


# ---------------------------------------------------------------------------
class RecordButton(QAbstractButton, _Themed):
    """Round 40 px. Idle: accent + mic glyph. Recording: red + stop glyph + soft 1.6 s pulsing ring."""
    D = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(56, 56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Record")
        self._phase = 0.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=MOTION["pulse_ms"])
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)
        self.toggled.connect(self._on_toggle)
        self._connect_theme()
        self._update_tip()

    def _tick(self, v):
        self._phase = float(v)
        self.update()

    def _on_toggle(self, on: bool):
        if on and not theme().reduce_motion:
            self._anim.start()
        else:
            self._anim.stop()
            self._phase = 0.0
        self._update_tip()
        self.update()

    def _update_tip(self):
        self.setToolTip("Stop recording  (F8)" if self.isChecked() else "Start recording  (F8)")
        self.setAccessibleDescription("Recording" if self.isChecked() else "Idle")

    def set_phase(self, v: float) -> None:     # screenshots: freeze the pulse at a defined phase
        self._phase = v
        self.update()

    def sizeHint(self):
        return QSize(56, 56)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        r = self.D / 2
        rec = self.isChecked()
        if rec and not t.reduce_motion:
            ring = QColor(t.c("rec"))
            ring.setAlphaF(0.35 * (1 - self._phase))
            p.setPen(QPen(ring, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            rr = r + 2 + 6 * self._phase
            p.drawEllipse(c, rr, rr)
        fill = t.c("rec") if rec else t.c("accent")
        if not self.isEnabled():
            p.setOpacity(0.38)              # e.g. while models are loading
        if self.underMouse():
            fill = fill.lighter(108)
        if self.isDown():
            fill = fill.darker(110)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawEllipse(c, r, r)
        glyph = QRectF(c.x() - 10, c.y() - 10, 20, 20)
        icons.paint(p, "stop" if rec else "mic", "#FFFFFF" if rec else t.hex("accent-text"), glyph, 2.0)
        if self.hasFocus():
            p.setPen(QPen(t.c("text"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, r + 3, r + 3)


# ---------------------------------------------------------------------------
class Pill(QAbstractButton, _Themed):
    """Rounded pill with optional caption, value text, leading icon and trailing chevron."""

    def __init__(self, caption: str = "", text: str = "", icon: str | None = None, chevron: bool = True,
                 parent=None, tone: str = "default", min_w: int = 0):
        super().__init__(parent)
        self.caption = caption
        self._text = text
        self.icon_name = icon
        self.chevron = chevron
        self.tone = tone            # default | accent | warning | danger | quiet
        self.min_w = min_w
        self.right_reserve = 0      # extra space on the right that text must not enter (e.g. level bars)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._connect_theme()
        theme().changed.connect(self.updateGeometry)

    def setText(self, s: str) -> None:
        self._text = s
        self.setAccessibleName(f"{self.caption} {s}".strip())
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def _fonts(self):
        t = theme()
        return t.font(TYPE.small_px), t.font(TYPE.label_px, QFont.Weight.DemiBold)

    def sizeHint(self) -> QSize:
        fc, fv = self._fonts()
        w = 14
        if self.icon_name:
            w += 16 + 8
        if self.caption:
            w += QFontMetrics(fc).horizontalAdvance(self.caption) + 6
        w += QFontMetrics(fv).horizontalAdvance(self._text)
        if self.chevron:
            w += 6 + 14
        w += 12
        return QSize(max(w, self.min_w), 32)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = rect.height() / 2
        bg = t.c("surface")
        border = t.c("border")
        fg = t.c("text")
        if self.tone == "warning":
            bg = QColor(t.c("warning")); bg.setAlphaF(0.14); border = t.c("warning"); fg = t.c("warning")
        elif self.tone == "danger":
            bg = QColor(t.c("danger")); bg.setAlphaF(0.14); border = t.c("danger"); fg = t.c("danger")
        elif self.tone == "quiet":
            bg = QColor(0, 0, 0, 0)
        if self.underMouse() and self.isEnabled():
            bg = t.c("elevated") if self.tone in ("default", "quiet") else bg
            border = t.c("border-strong") if self.tone in ("default", "quiet") else border
        p.setPen(QPen(border, 1))
        p.setBrush(bg)
        p.drawRoundedRect(rect, rad, rad)
        x = 14.0
        if self.icon_name:
            icons.paint(p, self.icon_name, fg.name() if self.tone != "default" else t.hex("text-2"),
                        QRectF(x - 2, (self.height() - 16) / 2, 16, 16))
            x += 16 + 6
        fc, fv = self._fonts()
        if self.caption:
            p.setFont(fc)
            p.setPen(t.c("text-muted"))
            w = QFontMetrics(fc).horizontalAdvance(self.caption)
            p.drawText(QRectF(x, 0, w + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, self.caption)
            x += w + 6
        p.setFont(fv)
        p.setPen(fg)
        avail = self.width() - x - (26 if self.chevron else 12) - self.right_reserve
        txt = QFontMetrics(fv).elidedText(self._text, Qt.TextElideMode.ElideRight, int(avail))
        p.drawText(QRectF(x, 0, avail + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, txt)
        if self.chevron:
            icons.paint(p, "chevron-down", t.hex("text-muted"),
                        QRectF(self.width() - 24, (self.height() - 14) / 2, 14, 14))
        if self.hasFocus():
            _focus_ring(p, rect, rad)


class LanguagePill(Pill):
    """Dropdown pill. options: list[(code | None, label)]. Emits chosen(code | None)."""
    chosen = Signal(object)

    def __init__(self, caption: str, parent=None):
        super().__init__(caption, "", None, True, parent, min_w=120)
        self.options: list[tuple[str | None, str]] = []
        self.value: str | None = None
        self.clicked.connect(self._open)

    def set_options(self, options, value) -> None:
        self.options = list(options)
        self.set_value(value)

    def set_value(self, value) -> None:
        self.value = value
        label = next((l for c, l in self.options if c == value), "—")
        self.setText(label)

    def _open(self):
        m = QMenu(self)
        for code, label in self.options:
            a = m.addAction(("✓  " if code == self.value else "     ") + label)
            a.setData(code)
        act = m.exec(self.mapToGlobal(self.rect().bottomLeft() + QPointF(0, 4).toPoint()))
        if act is not None and act.data() != self.value:
            self.chosen.emit(act.data())


class IconButton(QAbstractButton, _Themed):
    """Square ghost button with a single icon."""

    def __init__(self, icon: str, tip: str, parent=None, size: int = 32, checkable: bool = False):
        super().__init__(parent)
        self.icon_name = icon
        self.setToolTip(tip)
        self.setAccessibleName(tip.split("  (")[0])
        self.setFixedSize(size, size)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._connect_theme()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.underMouse() or self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent-soft") if self.isChecked() else t.c("elevated"))
            p.drawRoundedRect(rect, 8, 8)
        s = 18
        col = t.hex("accent") if self.isChecked() else t.hex("text-2")
        icons.paint(p, self.icon_name, col, QRectF((self.width() - s) / 2, (self.height() - s) / 2, s, s))
        if self.hasFocus():
            _focus_ring(p, rect, 8)


class Chip(QWidget, _Themed):
    """Small read-only status chip: icon + mono text (measured values only; '—' while unknown)."""

    PAD_L, ICON, GAP, PAD_R = 10, 14, 6, 12

    def __init__(self, icon: str | None, text: str = "—", parent=None, mono: bool = False):
        super().__init__(parent)
        self.icon_name = icon
        self._text = text
        self.mono = mono
        self.tone = "default"
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)   # never squeezed (no clipping)
        self._connect_theme()

    def set(self, text: str, tone: str = "default", tip: str | None = None) -> None:
        self._text, self.tone = text, tone
        if tip:
            self.setToolTip(tip)
        self.setAccessibleName(text)
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:
        f = theme().font(TYPE.small_px, mono=self.mono)
        lead = self.PAD_L + (self.ICON + self.GAP if self.icon_name else 0)
        return QSize(lead + QFontMetrics(f).horizontalAdvance(self._text) + self.PAD_R, 28)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        fg = {"warning": t.c("warning"), "danger": t.c("danger"), "accent": t.c("accent")}.get(self.tone, t.c("text-2"))
        if self.tone in ("warning", "danger"):
            bg = QColor(fg); bg.setAlphaF(0.13)
            p.setPen(QPen(fg, 1))
            p.setBrush(bg)
        else:
            p.setPen(QPen(t.c("border"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        x = float(self.PAD_L)
        if self.icon_name:
            icons.paint(p, self.icon_name, fg.name(), QRectF(x, (self.height() - self.ICON) / 2, self.ICON, self.ICON))
            x += self.ICON + self.GAP
        p.setFont(t.font(TYPE.small_px, mono=self.mono))
        p.setPen(fg if self.tone != "default" else t.c("text-2"))
        p.drawText(QRectF(x, 0, self.width() - x, self.height()), Qt.AlignmentFlag.AlignVCenter, self._text)


class MicChip(Pill):
    """Device name (elided, tooltip shows full name) + tiny live level bars. Click -> device menu."""

    def __init__(self, parent=None):
        super().__init__("", "—", "mic", True, parent, min_w=150)
        self._level = 0.0
        self.right_reserve = 4 * 5 + 6        # level bars sit between the name and the chevron
        self.setFixedWidth(220)

    def set_device(self, name: str) -> None:
        self.setText(name)
        self.setToolTip(f"{name}\nChoose microphones  (Ctrl+M / F2)")

    def set_level(self, peak_db: float | None) -> None:
        lvl = 0.0 if peak_db is None else max(0.0, min(1.0, (peak_db + 60) / 60))
        if abs(lvl - self._level) > 0.02:
            self._level = lvl
            self.update()

    def sizeHint(self):
        return QSize(220, 32)

    def paintEvent(self, e):
        # leave room on the right for the level bars
        super().paintEvent(e)
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n, bw, gap = 4, 3, 2
        x0 = self.width() - 26 - (n * (bw + gap))
        base = self.height() / 2 + 6
        for i in range(n):
            h = 3 + i * 2.5
            on = self._level >= (i + 1) / (n + 1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("success") if on else t.c("border-strong"))
            p.drawRoundedRect(QRectF(x0 + i * (bw + gap), base - h, bw, h), 1, 1)

    def _fonts(self):
        return super()._fonts()


# ---------------------------------------------------------------------------
class VUMeter(QWidget, _Themed):
    """Thin horizontal meter, -60..0 dBFS. Green -> amber only near -9 dB, red near clipping. Peak hold 1.5 s."""

    def __init__(self, label: str = "", parent=None):
        super().__init__(parent)
        self.label = label
        self._db = -120.0
        self._peak = -120.0
        self._peak_t = 0.0
        self.setFixedHeight(28)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._connect_theme()

    def sizeHint(self):
        lw = QFontMetrics(theme().font(TYPE.small_px)).horizontalAdvance(self.label) + 8 if self.label else 0
        return QSize(140 + lw, 28)

    def set_level(self, rms_db: float, peak_db: float) -> None:
        now = time.monotonic()
        self._db = rms_db
        if peak_db >= self._peak or now - self._peak_t > 1.5:
            self._peak, self._peak_t = peak_db, now
        self.setAccessibleDescription(f"{self.label} level {rms_db:.0f} dBFS")
        self.update()

    @staticmethod
    def _x(db: float) -> float:
        return max(0.0, min(1.0, (db + 60.0) / 60.0))

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x0 = 0.0
        if self.label:
            f = t.font(TYPE.small_px)
            p.setFont(f)
            p.setPen(t.c("text-2"))
            lw = QFontMetrics(f).horizontalAdvance(self.label)
            p.drawText(QRectF(0, 0, lw + 2, self.height()), Qt.AlignmentFlag.AlignVCenter, self.label)
            x0 = lw + 8
        w = self.width() - x0
        y = self.height() / 2 - 2
        track = QRectF(x0, y, w, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("border"))
        p.drawRoundedRect(track, 2, 2)
        lvl = self._x(self._db)
        if lvl > 0:
            col = t.c("success")
            if self._db > -3:
                col = t.c("danger")
            elif self._db > -9:
                col = t.c("warning")
            p.setBrush(col)
            p.drawRoundedRect(QRectF(x0, y, max(4.0, w * lvl), 4), 2, 2)
        pk = self._x(self._peak)
        if pk > 0:
            p.setBrush(t.c("danger") if self._peak > -1 else t.c("text-2"))
            p.drawRect(QRectF(x0 + w * pk - 1, y - 2, 2, 8))
