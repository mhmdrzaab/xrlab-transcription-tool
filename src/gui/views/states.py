"""Full-canvas states: startup loading (named steps), empty/ready with readiness checklist, recording-start hints."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QWidget

from src.gui.theme import icons
from src.gui.theme.manager import theme
from src.gui.theme.tokens import TYPE


class _Centered(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        theme().changed.connect(self.update)
        self._pulse = 0.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1400)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v):
        self._pulse = float(v)
        self.update()

    def showEvent(self, e):
        if not theme().reduce_motion:
            self._anim.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._anim.stop()
        super().hideEvent(e)

    def _text(self, p, rect, s, px, color, weight=QFont.Weight.Normal, align=Qt.AlignmentFlag.AlignLeft, mono=False):
        p.setFont(theme().font(px, weight, mono=mono))
        p.setPen(theme().c(color))
        p.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, s)

    def _status_icon(self, p, x, cy, state):
        t = theme()
        if state is True:
            p.setPen(Qt.PenStyle.NoPen)
            bg = QColor(t.c("success")); bg.setAlphaF(0.16)
            p.setBrush(bg)
            p.drawEllipse(QRectF(x, cy - 10, 20, 20))
            icons.paint(p, "check", t.hex("success"), QRectF(x + 4, cy - 6, 12, 12), 2.2)
        elif state is False:
            p.setPen(Qt.PenStyle.NoPen)
            bg = QColor(t.c("danger")); bg.setAlphaF(0.16)
            p.setBrush(bg)
            p.drawEllipse(QRectF(x, cy - 10, 20, 20))
            icons.paint(p, "x", t.hex("danger"), QRectF(x + 4, cy - 6, 12, 12), 2.2)
        elif state == "active":
            col = QColor(t.c("accent"))
            p.setPen(QPen(t.c("border-strong"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(x + 2, cy - 8, 16, 16))
            if not t.reduce_motion:
                p.setPen(QPen(col, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(x + 2, cy - 8, 16, 16), int(-self._pulse * 360 * 16), 90 * 16)
            else:
                p.setBrush(col)
                p.drawEllipse(QRectF(x + 7, cy - 3, 6, 6))
        else:
            p.setPen(QPen(t.c("border-strong"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(x + 3, cy - 7, 14, 14))


class LoadingView(_Centered):
    """Startup: named steps with progress, never a bare spinner."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps: list[str] = ["Checking GPU…", "Loading live model…", "Loading accurate model…",
                                 "Loading translator…", "Opening microphone…"]
        self.current = 0

    def set_step(self, label: str, index: int, total: int):
        while len(self.steps) < total:
            self.steps.append("")
        self.steps[index] = label
        self.current = index
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = 360
        n = len(self.steps)
        h = 64 + n * 34 + 40
        x = (self.width() - w) / 2
        y = (self.height() - h) / 2
        self._text(p, QRectF(x, y, w, 28), "Starting up", TYPE.title_px + 3, "text", QFont.Weight.DemiBold)
        self._text(p, QRectF(x, y + 28, w, 22), "Models load once; everything runs on this computer.",
                   TYPE.label_px, "text-2")
        y += 68
        for i, s in enumerate(self.steps):
            state = True if i < self.current else ("active" if i == self.current else None)
            self._status_icon(p, x, y + 13, state)
            col = "text" if i <= self.current else "text-muted"
            self._text(p, QRectF(x + 32, y, w - 32, 26), s, TYPE.label_px + 1, col,
                       QFont.Weight.Medium if i == self.current else QFont.Weight.Normal)
            y += 34
        # thin progress bar
        y += 10
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("border"))
        p.drawRoundedRect(QRectF(x, y, w, 4), 2, 2)
        p.setBrush(t.c("accent"))
        frac = (self.current + 0.5) / max(1, n)
        p.drawRoundedRect(QRectF(x, y, w * frac, 4), 2, 2)


class EmptyState(_Centered):
    """Ready: calm centered readiness checklist + 'Press F8 to start'. Also hints while recording w/o text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[tuple[str, object, str]] = [("Microphone", None, ""), ("GPU", None, ""), ("Models", None, "")]
        self.mode = "ready"          # ready | calibrating | listening
        self.calib_progress = 0.0

    def set_readiness(self, items):
        self.items = items
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = self.width() / 2
        if self.mode in ("calibrating", "listening"):
            title = "Measuring room noise…" if self.mode == "calibrating" else "Listening…"
            sub = ("Please stay quiet for two seconds." if self.mode == "calibrating"
                   else "Speak normally. Text appears here as you talk.")
            cy = self.height() * 0.42
            self._text(p, QRectF(0, cy - 30, self.width(), 30), title, TYPE.title_px + 3, "text",
                       QFont.Weight.DemiBold, Qt.AlignmentFlag.AlignHCenter)
            self._text(p, QRectF(0, cy + 2, self.width(), 24), sub, TYPE.label_px, "text-2",
                       align=Qt.AlignmentFlag.AlignHCenter)
            if self.mode == "calibrating":
                w = 220
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("border"))
                p.drawRoundedRect(QRectF(cx - w / 2, cy + 40, w, 4), 2, 2)
                p.setBrush(t.c("accent"))
                p.drawRoundedRect(QRectF(cx - w / 2, cy + 40, w * max(0.04, self.calib_progress), 4), 2, 2)
            return
        w = 380
        h = 60 + len(self.items) * 40 + 70
        x, y = cx - w / 2, (self.height() - h) / 2 - 10
        self._text(p, QRectF(x, y, w, 30), "Ready when you are", 22, "text", QFont.Weight.DemiBold,
                   Qt.AlignmentFlag.AlignHCenter)
        self._text(p, QRectF(x, y + 30, w, 22), "Everything runs locally. Nothing leaves this computer.",
                   TYPE.label_px, "text-2", align=Qt.AlignmentFlag.AlignHCenter)
        y += 74
        card = QRectF(x, y - 8, w, len(self.items) * 40 + 16)
        p.setPen(QPen(t.c("border"), 1))
        p.setBrush(t.c("surface"))
        p.drawRoundedRect(card, 12, 12)
        for name, ok, detail in self.items:
            self._status_icon(p, x + 16, y + 20, ok)
            self._text(p, QRectF(x + 48, y, 120, 40), name, TYPE.label_px + 1, "text", QFont.Weight.Medium)
            f = t.font(TYPE.small_px)
            fm = QFontMetricsF(f)
            d = fm.elidedText(detail, Qt.TextElideMode.ElideRight, w - 150 - 16)
            self._text(p, QRectF(x + 150, y, w - 150 - 16, 40), d, TYPE.small_px,
                       "text-2" if ok is not False else "danger", align=Qt.AlignmentFlag.AlignRight)
            y += 40
        y += 34
        # "Press F8 to start" with a keycap
        f = t.font(TYPE.label_px)
        fm = QFontMetricsF(f)
        pre, key, post = "Press ", "F8", " to start"
        kf = t.font(TYPE.small_px, QFont.Weight.DemiBold, mono=True)
        kw = QFontMetricsF(kf).horizontalAdvance(key) + 14
        total = fm.horizontalAdvance(pre) + kw + fm.horizontalAdvance(post)
        x0 = cx - total / 2
        self._text(p, QRectF(x0, y, 200, 26), pre, TYPE.label_px, "text-2")
        x0 += fm.horizontalAdvance(pre)
        p.setPen(QPen(t.c("border-strong"), 1))
        p.setBrush(t.c("elevated"))
        p.drawRoundedRect(QRectF(x0, y + 1, kw, 24), 6, 6)
        p.setFont(kf)
        p.setPen(t.c("text"))
        p.drawText(QRectF(x0, y + 1, kw, 24), Qt.AlignmentFlag.AlignCenter, key)
        x0 += kw
        self._text(p, QRectF(x0, y, 200, 26), post, TYPE.label_px, "text-2")
