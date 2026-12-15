"""Transcript canvas: virtualized list (model/view + custom delegate) of finalized segments, aligned bilingual
rows, speaker grouping, translation states, a fixed-height live (provisional) area and a 'Jump to live' pill."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QKeySequence, QLinearGradient,
                           QPainter, QPen, QTextCharFormat, QTextLayout, QTextOption)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QListView, QPushButton, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from src import languages
from src.core.events import CANONICAL, PROVISIONAL, TR_DISABLED, TR_FAILED, TR_OK, TR_PENDING, TranscriptEvent
from src.gui.theme import icons
from src.gui.theme.manager import theme
from src.gui.theme.tokens import READING_MAX_W, TYPE

BILINGUAL_MAX_W = 1240
GUTTER = 48
SIDE_PAD = 32
HEADER_H = 24
GROUP_GAP = 22
ROW_GAP = 10
LOW_CONF = 0.5
STACK_BELOW_COL_W = 320     # bilingual columns narrower than this -> stacked rows
STACK_GAP = 6


def lang_tag(code: str | None) -> str:
    return code.upper() if code else ""


def native(code: str | None) -> str:
    try:
        return languages.get(code).native_name
    except Exception:
        return code or ""


@dataclass
class Row:
    ev: TranscriptEvent
    header: bool
    first_wall: float
    cache: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
class TranscriptModel(QAbstractListModel):
    EventRole = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[Row] = []
        self._by_id: dict[str, int] = {}
        self.session_start_wall: float | None = None

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return r.ev.source_text
        if role == self.EventRole:
            return r
        if role == Qt.ItemDataRole.AccessibleTextRole:
            tr = f" — {r.ev.translated_text}" if r.ev.translated_text else ""
            return f"{r.ev.speaker}: {r.ev.source_text}{tr}"
        return None

    def clear(self):
        self.beginResetModel()
        self.rows.clear()
        self._by_id.clear()
        self.endResetModel()

    def upsert(self, ev: TranscriptEvent) -> bool:
        """Insert a new canonical segment or update an existing one (translation revision). Returns inserted."""
        if ev.stage != CANONICAL:
            return False
        i = self._by_id.get(ev.id)
        if i is not None:
            row = self.rows[i]
            row.ev = ev
            row.cache.clear()
            idx = self.index(i)
            self.dataChanged.emit(idx, idx)
            return False
        prev = self.rows[-1].ev if self.rows else None
        header = (prev is None or prev.speaker != ev.speaker or prev.mic_id != ev.mic_id
                  or (prev.source_language, prev.target_language) != (ev.source_language, ev.target_language)
                  or ev.start - prev.end > 30.0)
        n = len(self.rows)
        self.beginInsertRows(QModelIndex(), n, n)
        self.rows.append(Row(ev, header, ev.wall_time))
        self._by_id[ev.id] = n
        self.endInsertRows()
        return True

    def invalidate_layout(self):
        for r in self.rows:
            r.cache.clear()
        self.layoutChanged.emit()

    def all_text(self) -> str:
        out = []
        for r in self.rows:
            e = r.ev
            line = f"[{self.clock(r)}] {e.speaker}: {e.source_text}"
            if e.translated_text:
                line += f"\n    ({e.target_language}) {e.translated_text}"
            out.append(line)
        return "\n".join(out)

    def clock(self, r: Row) -> str:
        if self.session_start_wall is not None:
            t = self.session_start_wall + r.ev.start
        else:
            t = r.first_wall - max(0.0, r.ev.end - r.ev.start)
        return time.strftime("%H:%M:%S", time.localtime(t))


# ---------------------------------------------------------------------------
def make_layout(text: str, font: QFont, width: float, line_h: float, formats=None) -> tuple[QTextLayout, float]:
    tl = QTextLayout(text, font)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    tl.setTextOption(opt)
    if formats:
        tl.setFormats(formats)
    tl.beginLayout()
    y = 0.0
    while True:
        line = tl.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(10.0, width))
        line.setPosition(QPointF(0, y + (line_h - line.height()) / 2))
        y += line_h
    tl.endLayout()
    return tl, max(y, line_h)


def low_conf_formats(ev: TranscriptEvent) -> list:
    """Dotted underline ranges for words with low model probability."""
    fmts, pos = [], 0
    text = "".join(w.text for w in ev.words)
    lead = len(text) - len(text.lstrip())
    for w in ev.words:
        start, n = pos - lead, len(w.text)
        pos += n
        if w.prob < LOW_CONF:
            s = start + (len(w.text) - len(w.text.lstrip()))
            f = QTextCharFormat()
            f.setUnderlineStyle(QTextCharFormat.UnderlineStyle.DotLine)
            f.setUnderlineColor(theme().c("text-muted"))
            r = QTextLayout.FormatRange()
            r.start, r.length, r.format = max(0, s), len(w.text.strip()), f
            fmts.append(r)
    return fmts


class Geometry:
    """Column geometry for a given viewport width / mode."""

    def __init__(self, vw: int, bilingual: bool):
        self.bilingual = bilingual
        maxw = BILINGUAL_MAX_W if bilingual else READING_MAX_W
        self.w = min(maxw, max(200, vw - 2 * SIDE_PAD))
        self.x0 = (vw - self.w) / 2
        # narrow canvas (e.g. next to the audience preview): translation under the original instead of beside it
        self.stacked = bilingual and (self.w - GUTTER) / 2 < STACK_BELOW_COL_W
        if bilingual and not self.stacked:
            self.col_w = (self.w - GUTTER) / 2
            self.left_x = self.x0
            self.right_x = self.x0 + self.col_w + GUTTER
        else:
            self.col_w = self.w
            self.left_x = self.right_x = self.x0


class SegmentDelegate(QStyledItemDelegate):
    retry_clicked = Signal(str)

    def __init__(self, view: "TranscriptView"):
        super().__init__(view)
        self.view = view
        self.shimmer_phase = 0.0

    # -------------------------------------------------------------- layout
    def _metrics(self):
        t = theme()
        px = t.transcript_px
        return t.font(px), px * TYPE.body_line

    def _row_layout(self, row: Row, vw: int) -> dict:
        key = (vw, theme().transcript_px, self.view.bilingual, theme().low_conf_underline, theme().resolved)
        if row.cache.get("key") == key:
            return row.cache
        g = Geometry(vw, self.view.bilingual)
        font, lh = self._metrics()
        fmts = low_conf_formats(row.ev) if theme().low_conf_underline else None
        src_l, src_h = make_layout(row.ev.source_text, font, g.col_w, lh, fmts)
        tr_l, tr_h = None, 0.0
        if self.view.bilingual:
            st = row.ev.translation_status
            tr_w = g.col_w - 12 if g.stacked else g.col_w
            if st == TR_OK and row.ev.translated_text:
                tr_l, tr_h = make_layout(row.ev.translated_text, font, tr_w, lh)
            elif st == TR_PENDING:
                tr_h = lh * min(2, max(1, int(src_h // lh)))
            elif st == TR_FAILED:
                tr_h = lh
        top = (GROUP_GAP + HEADER_H + 6) if row.header else ROW_GAP
        if g.stacked:
            h = top + src_h + (STACK_GAP + tr_h if tr_h else 0) + 2
        else:
            h = top + max(src_h, tr_h) + 2
        row.cache.clear()
        row.cache.update(key=key, g=g, src=src_l, src_h=src_h, tr=tr_l, tr_h=tr_h, top=top, h=h, lh=lh)
        return row.cache

    def sizeHint(self, option, index):
        row = index.data(TranscriptModel.EventRole)
        c = self._row_layout(row, self.view.viewport().width())
        return QSize(self.view.viewport().width(), int(c["h"]))

    # -------------------------------------------------------------- paint
    def paint(self, p: QPainter, option, index):
        t = theme()
        row: Row = index.data(TranscriptModel.EventRole)
        c = self._row_layout(row, self.view.viewport().width())
        g: Geometry = c["g"]
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = r.top() + c["top"]
        if option.state & QStyle.StateFlag.State_Selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("selection"))
            p.drawRoundedRect(QRectF(g.x0 - 12, y - 4, g.w + 24, c["h"] - c["top"] + 6), 8, 8)
        if row.header:
            self._paint_header(p, row, g, r.top() + GROUP_GAP)
        # source text (spoken language) - always authoritative
        p.setPen(t.c("text"))
        c["src"].draw(p, QPointF(g.left_x, y))
        if g.bilingual:
            st = row.ev.translation_status
            tx, ty = g.right_x, y
            if g.stacked:
                ty = y + c["src_h"] + STACK_GAP
                if c["tr_h"]:
                    # thin accent-neutral rule marks the translation under its original
                    p.fillRect(QRectF(g.left_x, ty + 4, 2, c["tr_h"] - 8), t.c("border-strong"))
                    tx = g.left_x + 12
            if st == TR_OK and c["tr"] is not None:
                p.setPen(t.c("text-2"))
                c["tr"].draw(p, QPointF(tx, ty))
            elif st == TR_PENDING:
                self._paint_shimmer(p, QRectF(tx, ty, g.col_w - (tx - g.left_x if g.stacked else 0), c["tr_h"]), c["lh"])
            elif st == TR_FAILED:
                c["retry_rect"] = self._paint_failed(p, QRectF(tx, ty, g.col_w, c["lh"]))
            # disabled -> intentionally empty (translation was off for this segment)
        p.restore()

    def _paint_header(self, p: QPainter, row: Row, g: Geometry, y: float):
        t = theme()
        ev = row.ev
        col = t.speaker(ev.mic_id)
        f = t.font(TYPE.label_px, QFont.Weight.DemiBold)
        fm = QFontMetricsF(f)
        name_w = fm.horizontalAdvance(ev.speaker)
        chip = QRectF(g.left_x - 2, y, name_w + 28, HEADER_H)
        bg = QColor(col)
        bg.setAlphaF(0.13)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(chip, HEADER_H / 2, HEADER_H / 2)
        p.setBrush(col)
        p.drawEllipse(QPointF(chip.left() + 12, chip.center().y()), 4, 4)
        p.setFont(f)
        p.setPen(t.c("text"))
        p.drawText(QRectF(chip.left() + 22, y, name_w + 4, HEADER_H), Qt.AlignmentFlag.AlignVCenter, ev.speaker)
        mf = t.font(TYPE.small_px, mono=True)
        p.setFont(mf)
        p.setPen(t.c("text-muted"))
        stamp = self.view.model().clock(row)
        x = chip.right() + 10
        p.drawText(QRectF(x, y, 200, HEADER_H), Qt.AlignmentFlag.AlignVCenter, stamp)
        if g.bilingual:
            # language labels so the columns can never be misread (pair may change after a swap)
            cf = t.font(TYPE.caption_px, QFont.Weight.DemiBold)
            cf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, TYPE.caption_tracking)
            p.setFont(cf)
            src = native(ev.source_language).upper()
            tgt = native(ev.target_language).upper() if ev.target_language else "NOT TRANSLATED"
            lx = x + QFontMetricsF(mf).horizontalAdvance(stamp) + 12
            if g.stacked:
                pair = f"{src} → {tgt}" if ev.target_language else f"{src} · {tgt}"
                p.drawText(QRectF(lx, y, g.w, HEADER_H), Qt.AlignmentFlag.AlignVCenter, pair)
            else:
                p.drawText(QRectF(lx, y, 200, HEADER_H), Qt.AlignmentFlag.AlignVCenter, src)
                p.drawText(QRectF(g.right_x, y, g.col_w, HEADER_H), Qt.AlignmentFlag.AlignVCenter, tgt)

    def _paint_shimmer(self, p: QPainter, rect: QRectF, lh: float):
        t = theme()
        base = QColor(t.c("border"))
        hi = QColor(t.c("border-strong"))
        n = max(1, int(round(rect.height() / lh)))
        for i in range(n):
            w = rect.width() * (0.86 if i < n - 1 else 0.55)
            bar = QRectF(rect.left(), rect.top() + i * lh + lh / 2 - 6, w, 12)
            if theme().reduce_motion:
                p.setBrush(base)
            else:
                grad = QLinearGradient(bar.topLeft(), bar.topRight())
                ph = self.shimmer_phase
                grad.setColorAt(0.0, base)
                grad.setColorAt(max(0.0, ph - 0.15), base)
                grad.setColorAt(ph, hi)
                grad.setColorAt(min(1.0, ph + 0.15), base)
                grad.setColorAt(1.0, base)
                p.setBrush(grad)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(bar, 6, 6)

    def _paint_failed(self, p: QPainter, rect: QRectF) -> QRectF:
        t = theme()
        f = t.font(TYPE.small_px, QFont.Weight.Medium)
        fm = QFontMetricsF(f)
        label, action = "Translation failed", "Retry"
        w = fm.horizontalAdvance(label) + fm.horizontalAdvance(" · ") + fm.horizontalAdvance(action) + 40
        chip = QRectF(rect.left(), rect.center().y() - 13, w, 26)
        col = t.c("danger")
        bg = QColor(col)
        bg.setAlphaF(0.12)
        p.setPen(QPen(col, 1))
        p.setBrush(bg)
        p.drawRoundedRect(chip, 13, 13)
        icons.paint(p, "alert", col.name(), QRectF(chip.left() + 9, chip.center().y() - 7, 14, 14))
        p.setFont(f)
        p.setPen(col)
        x = chip.left() + 29
        p.drawText(QRectF(x, chip.top(), 400, chip.height()), Qt.AlignmentFlag.AlignVCenter, label + " · ")
        x += fm.horizontalAdvance(label + " · ")
        uf = QFont(f)
        uf.setUnderline(True)
        p.setFont(uf)
        p.drawText(QRectF(x, chip.top(), 200, chip.height()), Qt.AlignmentFlag.AlignVCenter, action)
        return chip

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.Type.MouseButtonRelease:
            row: Row = index.data(TranscriptModel.EventRole)
            rr = row.cache.get("retry_rect")
            if rr is not None and row.ev.translation_status == TR_FAILED:
                local = event.position()
                if rr.contains(QPointF(local.x(), local.y())):
                    self.retry_clicked.emit(row.ev.id)
                    return True
        return super().editorEvent(event, model, option, index)


# ---------------------------------------------------------------------------
class TranscriptView(QListView):
    retry = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Transcript")
        self.bilingual = False
        self._model = TranscriptModel(self)
        self.setModel(self._model)
        self.delegate = SegmentDelegate(self)
        self.delegate.retry_clicked.connect(self.retry)
        self.setItemDelegate(self.delegate)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setUniformItemSizes(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMouseTracking(True)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setAccessibleName("Transcript")
        self.setSpacing(0)
        self.follow = True
        self._programmatic = False
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.verticalScrollBar().rangeChanged.connect(self._on_range)
        self._shimmer = QTimer(self)
        self._shimmer.setInterval(40)
        self._shimmer.timeout.connect(self._tick_shimmer)
        self._shimmer.start()
        self._resize_t = QTimer(self, singleShot=True, interval=60)
        self._resize_t.timeout.connect(self._model.invalidate_layout)
        theme().changed.connect(self._model.invalidate_layout)
        self.jump = JumpPill(self)
        self.jump.clicked.connect(self.jump_to_live)
        self.jump.hide()

    def model(self) -> TranscriptModel:
        return self._model

    def set_bilingual(self, on: bool) -> None:
        if on != self.bilingual:
            self.bilingual = on
            self._model.invalidate_layout()

    def add(self, ev: TranscriptEvent) -> None:
        self._model.upsert(ev)

    # -------------------------------------------------------------- follow
    def _on_scroll(self, v):
        if self._programmatic:
            return
        sb = self.verticalScrollBar()
        self.follow = v >= sb.maximum() - 4
        self._update_jump()

    def _on_range(self, lo, hi):
        if self.follow:
            self._programmatic = True
            self.verticalScrollBar().setValue(hi)
            self._programmatic = False
        self._update_jump()

    def jump_to_live(self):
        self.follow = True
        self._programmatic = True
        self.scrollToBottom()
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        self._programmatic = False
        self._update_jump()

    def _update_jump(self):
        sb = self.verticalScrollBar()
        show = (not self.follow) and sb.maximum() > 0
        self.jump.setVisible(show)
        if show:
            self.jump.adjustSize()
            self.jump.move((self.viewport().width() - self.jump.width()) // 2,
                           self.viewport().height() - self.jump.height() - 14)
            self.jump.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._resize_t.start()
        self._update_jump()

    def _tick_shimmer(self):
        if theme().reduce_motion:
            return
        self.delegate.shimmer_phase = (self.delegate.shimmer_phase + 0.025) % 1.15
        # repaint only visible pending rows
        vp = self.viewport().rect()
        first = self.indexAt(vp.topLeft())
        if not first.isValid():
            return
        i = first.row()
        while i < self._model.rowCount():
            idx = self._model.index(i)
            rect = self.visualRect(idx)
            if rect.top() > vp.bottom():
                break
            if self._model.rows[i].ev.translation_status == TR_PENDING:
                self.viewport().update(rect)
            i += 1

    def selected_text(self) -> str:
        rows = sorted(i.row() for i in self.selectedIndexes())
        out = []
        for i in rows:
            e = self._model.rows[i].ev
            out.append(e.source_text + (f"\t{e.translated_text}" if e.translated_text else ""))
        return "\n".join(out)

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.StandardKey.Copy):
            QGuiApplication.clipboard().setText(self.selected_text())
            return
        super().keyPressEvent(e)

    def mouseMoveEvent(self, e):
        idx = self.indexAt(e.position().toPoint())
        cursor = Qt.CursorShape.ArrowCursor
        if idx.isValid():
            row = self._model.rows[idx.row()]
            rr = row.cache.get("retry_rect")
            if rr is not None and row.ev.translation_status == TR_FAILED and rr.contains(e.position()):
                cursor = Qt.CursorShape.PointingHandCursor
        self.viewport().setCursor(cursor)
        super().mouseMoveEvent(e)


class JumpPill(QPushButton):
    def __init__(self, parent):
        super().__init__("Jump to live  ↓", parent)
        self.setProperty("kind", "primary")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Follow the live transcript again")
        self.setStyleSheet("border-radius: 15px; padding: 6px 14px;")


# ---------------------------------------------------------------------------
class LiveArea(QWidget):
    """Fixed-height area under the transcript for provisional text (one line per mic).

    Height is reserved while recording, so finalized lines above never shift when live text
    appears/disappears. Stable words in primary text, unstable tail at 55 % opacity, soft pulsing dot."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bilingual = False
        self.recording = False
        self.calibrating = False
        self.n_mics = 1
        self.lines: dict[int, TranscriptEvent] = {}
        self._fade: dict[int, float] = {}
        self._pulse = 0.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1600)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)
        self.setAccessibleName("Live transcript")
        theme().changed.connect(self._relayout)
        self._relayout()

    def _tick(self, v):
        self._pulse = float(v)
        self.update()

    def _relayout(self):
        lh = theme().transcript_px * TYPE.body_line
        self.setFixedHeight(int(24 + self.n_mics * (2 * lh + 6) + 16) if self.recording else 0)
        self.update()

    def set_recording(self, on: bool, calibrating: bool = False):
        self.recording, self.calibrating = on, calibrating
        if on and not theme().reduce_motion:
            self._anim.start()
        else:
            self._anim.stop()
        if not on:
            self.lines.clear()
        self._relayout()

    def set_mics(self, n: int):
        self.n_mics = max(1, n)
        self._relayout()

    def provisional(self, ev: TranscriptEvent):
        self.lines[ev.mic_id] = ev
        self._fade.pop(ev.mic_id, None)
        self.update()

    def finalized(self, ev: TranscriptEvent):
        """Canonical text arrived for this mic: fade the live line out (<=120 ms), no reflow above."""
        live = self.lines.get(ev.mic_id)
        if live is None or live.end > ev.end + 0.05:
            # live line already shows newer audio than this segment: keep it, trim covered words
            if live is not None:
                words = tuple(w for w in live.words if w.start >= ev.end - 0.05)
                if len(words) != len(live.words):
                    from dataclasses import replace
                    self.lines[ev.mic_id] = replace(live, words=words, stable_words=max(
                        0, live.stable_words - (len(live.words) - len(words))))
                    self.update()
            return
        if theme().reduce_motion:
            self.lines.pop(ev.mic_id, None)
            self.update()
            return
        a = QVariantAnimation(self, startValue=1.0, endValue=0.0, duration=110)
        mic = ev.mic_id

        def step(v, mic=mic):
            self._fade[mic] = float(v)
            self.update()

        def done(mic=mic, live=live):
            if self.lines.get(mic) is live:
                self.lines.pop(mic, None)
            self._fade.pop(mic, None)
            self.update()
        a.valueChanged.connect(step)
        a.finished.connect(done)
        a.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def paintEvent(self, _):
        if not self.recording:
            return
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = Geometry(self.width(), self.bilingual)
        font = t.font(t.transcript_px)
        lh = t.transcript_px * TYPE.body_line
        y = 16.0
        if not self.lines:
            msg = "Measuring room noise…" if self.calibrating else "Listening…"
            self._dot(p, QPointF(g.left_x + 5, y + lh / 2))        # sets NoPen: draw the dot BEFORE text
            p.setFont(t.font(TYPE.label_px))
            p.setPen(t.c("text-muted"))
            p.drawText(QRectF(g.left_x + 18, y, 400, lh), Qt.AlignmentFlag.AlignVCenter, msg)
            return
        for mic in sorted(self.lines):
            ev = self.lines[mic]
            alpha = self._fade.get(mic, 1.0)
            words = [w.text for w in ev.words]
            stable = "".join(words[:ev.stable_words]).strip()
            tail = "".join(words[ev.stable_words:])
            if not stable:
                tail = tail.strip()
            text = stable + tail
            if not text:
                continue
            fmts = []
            if tail:
                f = QTextCharFormat()
                c = QColor(t.c("text"))
                c.setAlphaF(0.55 * alpha)
                f.setForeground(c)
                r = QTextLayout.FormatRange()
                r.start, r.length, r.format = len(stable), len(tail), f
                fmts.append(r)
            # two mics: name the speaker inline (color is never the only cue)
            name_w = 0.0
            if self.n_mics > 1:
                nf = t.font(TYPE.label_px, QFont.Weight.DemiBold)
                name_w = QFontMetricsF(nf).horizontalAdvance(ev.speaker) + 12
            self._dot(p, QPointF(g.left_x + 5, y + lh / 2), alpha, mic)   # sets NoPen: draw the dot BEFORE text
            if name_w:
                p.setFont(nf)
                p.setPen(t.speaker(mic))
                p.drawText(QRectF(g.left_x + 18, y, name_w, lh), Qt.AlignmentFlag.AlignVCenter, ev.speaker)
            # show the latest 2 lines: elide from the left
            width = g.col_w - 22 - name_w
            tl, h = make_layout(text, font, width, lh, fmts)
            while tl.lineCount() > 2:
                cut = tl.lineAt(tl.lineCount() - 2).textStart()
                text = "… " + text[cut:]
                shift = cut - 2
                for r in fmts:
                    r.start = max(2, r.start - shift)
                tl, h = make_layout(text, font, width, lh, fmts)
            base = QColor(t.c("text"))
            base.setAlphaF(alpha)
            p.setPen(base)
            tl.draw(p, QPointF(g.left_x + 22 + name_w, y))
            y += 2 * lh + 6

    def _dot(self, p: QPainter, c: QPointF, alpha: float = 1.0, mic: int | None = None):
        t = theme()
        col = QColor(t.speaker(mic) if (mic is not None and self.n_mics > 1) else t.c("accent-fg"))
        a = 0.55 + 0.45 * (1 - abs(1 - 2 * self._pulse)) if not t.reduce_motion else 1.0
        col.setAlphaF(a * alpha)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, 4, 4)


class TranscriptCanvas(QWidget):
    """List + live area + empty/overlay host."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Canvas")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.view = TranscriptView(self)
        self.live = LiveArea(self)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.live, 0)

    def set_bilingual(self, on: bool):
        self.view.set_bilingual(on)
        self.live.bilingual = on
        self.live.update()

    def on_event(self, ev: TranscriptEvent):
        if ev.stage == PROVISIONAL:
            self.live.provisional(ev)
        else:
            if ev.revision == 0:
                self.live.finalized(ev)
            self.view.add(ev)
