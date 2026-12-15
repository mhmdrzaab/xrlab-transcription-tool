"""Caption view (F11): distraction-free, very large type, last 2-3 canonical sentences (+ translation),
older lines fading out. Esc exits."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from src.core.events import CANONICAL, TR_OK, TranscriptEvent
from src.gui.theme.manager import theme
from src.gui.widgets.transcript import make_layout

KEEP = 3


class CaptionView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Captions")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.items: list[TranscriptEvent] = []
        self.show_translation = False
        theme().changed.connect(self.update)

    def add(self, ev: TranscriptEvent):
        if ev.stage != CANONICAL:
            return
        for i, e in enumerate(self.items):
            if e.id == ev.id:
                self.items[i] = ev
                self.update()
                return
        self.items.append(ev)
        self.items = self.items[-KEEP:]
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), t.c("bg"))
        px = t.caption_px
        lh = px * 1.3
        side = max(48, self.width() * 0.08)
        width = self.width() - 2 * side
        blocks = []
        for e in self.items:
            src, sh = make_layout(e.source_text, t.font(px, QFont.Weight.Medium), width, lh)
            tr, th = None, 0.0
            if self.show_translation and e.translation_status == TR_OK and e.translated_text:
                tpx = int(px * 0.62)
                tr, th = make_layout(e.translated_text, t.font(tpx), width, tpx * 1.35)
            blocks.append((src, sh, tr, th))
        gap = px * 0.7
        height = lambda b: b[1] + (b[3] + px * 0.25 if b[2] else 0)
        avail = self.height() - px * 2.2
        # the newest sentence must always be fully visible: drop older blocks until everything fits
        while len(blocks) > 1 and sum(height(b) for b in blocks) + gap * (len(blocks) - 1) > avail:
            blocks.pop(0)
        total = sum(height(b) for b in blocks) + gap * max(0, len(blocks) - 1)
        y = max(px, self.height() - total - px * 1.2)       # anchored to the bottom like subtitles
        n = len(blocks)
        for i, (src, sh, tr, th) in enumerate(blocks):
            age = n - 1 - i                                   # 0 = newest
            alpha = {0: 1.0, 1: 0.55}.get(age, 0.28)
            c = QColor(t.c("text"))
            c.setAlphaF(alpha)
            p.setPen(c)
            src.draw(p, QPointF(side, y))
            y += sh
            if tr is not None:
                y += px * 0.25
                c2 = QColor(t.c("text-2"))
                c2.setAlphaF(alpha)
                p.setPen(c2)
                tr.draw(p, QPointF(side, y))
                y += th
            y += gap
        p.setFont(t.font(12))
        p.setPen(t.c("text-muted"))
        p.drawText(QRectF(0, 12, self.width() - 20, 20), Qt.AlignmentFlag.AlignRight, "Esc to exit captions")
