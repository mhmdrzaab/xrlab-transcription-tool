"""Audience surface: one model, two views (separate audience window + live preview in the workspace).

Soft accent light on a dark canvas (optionally drifting very slowly), small title with a thin accent rule,
completed passages anchored to the bottom. Older text dims step by step and fades out at the top; new text
fades in and the older lines glide up, so a reader always sees what is new. Only CANONICAL text is shown to
the audience; the preview additionally shows the live provisional line, labelled "operator only".

Performance: the text is rendered once into a cached layer and only re-rendered when something changed or
while a text animation runs. The background light is rendered at low resolution and scaled up, so the slow
drift (10 frames/s) costs about a millisecond and never re-lays out text.
"""
from __future__ import annotations

import math
import time
from dataclasses import astuple

from PySide6.QtCore import (QByteArray, QEasingCurve, QObject, QPointF, QRect, QRectF, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QKeySequence, QLinearGradient, QPainter,
                           QRadialGradient, QShortcut, QTextCharFormat, QTextLayout)
from PySide6.QtWidgets import QWidget

from src.core.events import CANONICAL, PROVISIONAL, TR_OK, TR_PENDING, TranscriptEvent
from src.gui.theme.manager import set_dark_title_bar, theme
from src.gui.widgets.transcript import make_layout

REF_H = {"portrait": 900.0, "landscape": 720.0}
SENTENCE_END = (".", "!", "?", "…", ".\"", "!\"", "?\"")
GLIDE_MS = 900              # older lines glide up when new text arrives (ease in AND out: no jolt)
FADE_S = 0.9                # new text fades in; the previous newest dims to its new step over the same time
RISE_LINES = 0.55           # the new sentence rises this many lines into its place while it fades in
FLOW_SETTLE_S = 4.0         # show the original if a translation takes longer than this
# paragraph-aware dimming: newest sentence 100 %, the rest of its paragraph ~75 %, older paragraphs step back
PARA_SAME, PARA_FLOOR, PARA_PREV, PARA_OLDEST = 0.75, 0.45, 0.48, 0.30
# reading-pace stream: words per second (~190 wpm reading), faster while text is waiting, never far behind
STREAM_WPS, STREAM_MAX_WPS, STREAM_MAX_BACKLOG, STREAM_TAU = 3.2, 9.0, 70, 0.12
# teleprompter: scroll speed in lines per second, proportional to what is waiting
TELE_MIN_LINES, TELE_MAX_LINES = 0.5, 3.0


class _ColState:
    """Motion state of one text column (the whole flow, or one speaker in side by side)."""

    def __init__(self):
        self.lag = 0.0          # px the text still has to travel up (stream / teleprompter)
        self.lag0 = 0.0         # rolling: glide start distance
        self.t0 = 0.0           # rolling: glide start time
        self.last_id = None     # newest passage the last time this column was drawn
        self.last_t = None
        self.style = None
        self.rev: dict[str, float] = {}         # stream: words revealed per passage
        self.rev_start: dict[str, float] = {}   # stream: when the first word of a passage appeared
        self.moving_line = False                # stream: the line of the next word is still sliding in
        self.key = None         # cached layout / image
        self.geo = None
        self.img = None
        self.rise_img = None
        self.img_top = 0.0
# opacity by age: the newest sentence stands out clearly, older ones stay readable but step back
RECENCY = (1.0, 0.55, 0.45, 0.38, 0.32)
GLOW_TICK_MS = 100          # background drift: 10 frames per second is plenty for a 50 s cycle
GLOW_PERIOD_S = 50.0


def recency(rank: int) -> float:
    return RECENCY[min(max(0, rank), len(RECENCY) - 1)]


def _smooth(k: float) -> float:
    k = max(0.0, min(1.0, k))
    return k * k * (3 - 2 * k)


class AudienceModel(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.passages: list[TranscriptEvent] = []
        self.live: dict[int, TranscriptEvent] = {}
        self.max_keep = 80
        self.seen: dict[str, float] = {}         # id -> monotonic time first received
        self.settled_at: dict[str, float] = {}   # id -> monotonic time its translation resolved

    def on_event(self, ev: TranscriptEvent):
        if ev.stage == PROVISIONAL:
            self.live[ev.mic_id] = ev
        elif ev.stage == CANONICAL:
            now = time.monotonic()
            if ev.translation_status != TR_PENDING:
                self.settled_at.setdefault(ev.id, now)
            for i, e in enumerate(self.passages):
                if e.id == ev.id:
                    self.passages[i] = ev
                    break
            else:
                self.seen[ev.id] = now
                self.passages.append(ev)
                self.passages = self.passages[-self.max_keep:]
                lv = self.live.get(ev.mic_id)
                if lv is not None and lv.end <= ev.end + 0.05:
                    self.live.pop(ev.mic_id, None)
        self.changed.emit()

    def clear(self):
        self.passages.clear()
        self.live.clear()
        self.seen.clear()
        self.settled_at.clear()
        self.changed.emit()


class AudienceView(QWidget):
    def __init__(self, model: AudienceModel, display, appearance, preview: bool = False, parent=None):
        super().__init__(parent)
        self.model = model
        self.display = display              # config.DisplaySettings (shared, live)
        self.appearance = appearance        # config.AppearanceSettings
        self.preview = preview
        self.app_title = ""
        self.translating = True
        self.setAccessibleName("Audience preview" if preview else "Audience captions")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        model.changed.connect(self.invalidate)
        theme().changed.connect(self.invalidate)
        # text motion: distance (px) the text still has to travel up to its resting place
        self._d = 0.0
        self._cols: dict = {}                    # text engine state per column ("all" or a speaker's mic id)
        self._col_newest: str | None = None      # passages
        self._anim = QVariantAnimation(self, duration=GLIDE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutSine)       # starts and ends softly: reads as one move
        self._brk: dict[str, bool] = {}          # flow: paragraph break before passage id, decided ONCE (stable)
        self._brk_key = None
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self.invalidate)                 # final resting frame
        self._frame = QTimer(self, singleShot=True, interval=33)     # next text-animation frame (30 fps is
        # plenty for a 0.8 s fade / glide and halves the cost while the operator works the controls)
        self._frame.timeout.connect(self.invalidate)
        self._later = QTimer(self, singleShot=True, interval=200)    # re-check sentences waiting to settle
        self._later.timeout.connect(self.invalidate)
        # content cache
        self._gen = 0
        self._animating = False
        self._cache: QImage | None = None
        self._cache_key = None
        # background light
        self._t0 = time.monotonic()
        self._glow_timer = QTimer(self, interval=GLOW_TICK_MS)
        self._glow_timer.timeout.connect(self._glow_tick)
        self._glow_img: QImage | None = None
        self._glow_key = None

    # ------------------------------------------------------------------ invalidation / timers
    def invalidate(self):
        self._gen += 1
        self.update()

    def _on_anim(self, v):
        self._d = float(v)          # repainted by the 30 fps frame timer (paint sees the glide is running)
        if not self._frame.isActive():
            self._frame.start()

    def _motion(self) -> bool:
        # The audience screen has its own motion choices (Audience tab: "Style", "Gentle movement").
        # "Reduce motion" in Appearance is for the operator window only:
        # it used to silence the audience too, which made new text pop in without anyone knowing why.
        return True

    def glow_moving(self) -> bool:
        a = self.appearance
        return a.glow_motion and a.glow > 0 and self._motion()

    def _glow_tick(self):
        if self.glow_moving():
            self.update()          # background only: the text layer comes from the cache

    def showEvent(self, e):
        super().showEvent(e)
        self._glow_timer.start()

    def hideEvent(self, e):
        self._glow_timer.stop()
        super().hideEvent(e)

    def _content_key(self):
        t = theme()
        return (self._gen, self.width(), self.height(), self.devicePixelRatioF(), astuple(self.display),
                self.appearance.caption_px, self.app_title, self.translating, t.caption_family, t.mode,
                t.accent, tuple(sorted(t.speaker_colors.items())))

    # ------------------------------------------------------------------
    def _scale(self) -> float:
        return max(0.25, self.height() / REF_H.get(self.display.orientation, 900.0))

    def _main_text(self, e: TranscriptEvent) -> tuple[str, str | None]:
        """(main, secondary). Never blank: falls back to the original if no translation (yet)."""
        tr = e.translated_text if e.translation_status == TR_OK and e.translated_text else None
        shows = self.display.shows
        if shows == "original" or tr is None:
            return e.source_text, None
        if shows == "translation":
            return tr, None
        return tr, e.source_text

    def paintEvent(self, _):
        p = QPainter(self)
        self._paint_background(p)
        key = self._content_key()
        if self._cache is None or key != self._cache_key:
            self._animating = False
            dpr = self.devicePixelRatioF()
            img = QImage(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)),
                         QImage.Format.Format_ARGB32_Premultiplied)
            img.setDevicePixelRatio(dpr)
            img.fill(Qt.GlobalColor.transparent)
            lp = QPainter(img)
            lp.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_content(lp)
            lp.end()
            self._cache = img
            self._cache_key = None if self._animating else key
            if self._animating:
                self._frame.start()
        p.drawImage(QPointF(0, 0), self._cache)

    def _paint_content(self, p: QPainter):
        t = theme()
        w, h = self.width(), self.height()
        s = self._scale()
        margin = 26 * s
        title = self.display.title or self.app_title
        p.setFont(t.font(max(9, int(13 * s))))
        p.setPen(t.c("text-2"))
        p.drawText(QRectF(margin, margin * 0.8, w - 2 * margin, 22 * s), Qt.AlignmentFlag.AlignVCenter, title)
        rule_y = margin * 0.8 + 30 * s
        p.fillRect(QRectF(margin, rule_y, w - 2 * margin, max(1.0, 2 * s)), t.c("accent"))
        top = rule_y + 24 * s
        bottom = h - margin
        if self.preview:
            bottom = self._paint_live(p, margin, bottom, w, s)
        passages = self.model.passages
        if not passages:
            msg = ("Completed translations will appear here." if self.translating
                   else "Completed captions will appear here.")
            p.setFont(t.font(max(10, int(17 * s))))
            p.setPen(t.c("text-2"))
            p.drawText(QRectF(margin, bottom - 40 * s, w - 2 * margin, 40 * s), Qt.AlignmentFlag.AlignVCenter, msg)
            return
        now = time.monotonic()
        shown = [e for e in passages if self._settled(e, now)]
        if len(shown) < len(passages) and not self._later.isActive():
            self._later.start()
        if not shown:
            return
        if self.display.layout == "flow":
            self._paint_text(p, shown, margin, w - 2 * margin, top, bottom, s, now, "all",
                             inline_names=self._names())
        elif self.display.layout == "side_by_side":
            # one column per speaker, each with the same text engine (style, paragraphs, dimming)
            mics = sorted({e.mic_id for e in passages})
            gutter = 28 * s
            col_w = (w - 2 * margin - (len(mics) - 1) * gutter) / max(1, len(mics))
            head = 0.0
            fs = max(11, int(self.appearance.caption_px * s * 0.42))     # name above each column
            if self.display.speaker_names:
                head = fs * 2.0
            for i, mic in enumerate(mics):
                col = [e for e in shown if e.mic_id == mic]
                x = margin + i * (col_w + gutter)
                if head:
                    who = next(e for e in passages if e.mic_id == mic)
                    c = self._text_color(mic)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(QPointF(x + fs * 0.3, top + head * 0.4), fs * 0.28, fs * 0.28)
                    p.setFont(self._caption_font(fs, QFont.Weight.DemiBold))
                    p.setPen(c)
                    p.drawText(QRectF(x + fs * 0.9, top, col_w, head * 0.8), Qt.AlignmentFlag.AlignVCenter,
                               who.speaker)
                if col:
                    self._paint_text(p, col, x, col_w, top + head, bottom, s, now, mic, inline_names=False)
        else:
            self._paint_column(p, shown, margin, w - 2 * margin, top, bottom, s, now, glide=True)

    # ------------------------------------------------------------------ timing helpers
    def _caption_font(self, px: int, weight=QFont.Weight.Medium) -> QFont:
        t = theme()
        f = t.font(px, weight)
        if t.caption_family:
            f.setFamily(t.caption_family)
        return f

    def _settled(self, e: TranscriptEvent, now: float) -> bool:
        """A sentence is shown once its translation is in (or failed / off / timed out): no visible reflow."""
        if (e.translation_status != TR_PENDING or self.display.shows == "original"
                or self.display.timing == "immediate"):
            return True
        if now - self.model.seen.get(e.id, now) > FLOW_SETTLE_S:
            self.model.settled_at.setdefault(e.id, now)      # fade in from now, do not pop in
            return True
        return False

    def _arrival(self, e: TranscriptEvent) -> float:
        """When the passage became visible (first received, or translation arrival / settle timeout)."""
        seen = self.model.seen.get(e.id, 0.0)
        if self.display.shows == "original" or self.display.timing == "immediate":
            return seen
        return max(seen, self.model.settled_at.get(e.id, seen))

    def _progress(self, e: TranscriptEvent, now: float) -> float:
        """0..1 arrival progress (eased); 1 when the audience style is 'still'."""
        if not self._motion() or self.display.style == "still":
            return 1.0
        k = _smooth((now - self._arrival(e)) / FADE_S)
        if k < 1.0:
            self._animating = True
        return k

    @staticmethod
    def _dim(rank: int, k_newest: float) -> float:
        """Recency opacity; steps down smoothly while the newest passage arrives."""
        if rank <= 0:
            return 1.0
        return recency(rank - 1) + (recency(rank) - recency(rank - 1)) * k_newest

    def _start_glide(self, delta: float):
        if delta <= 0:
            return
        self._anim.stop()
        self._d += delta
        self._anim.setStartValue(self._d)
        self._anim.setEndValue(0.0)
        self._anim.start()

    @staticmethod
    def _begin_area(p: QPainter, x: float, top: float, width: float, area_h: float):
        """Draw the text area straight into the (transparent) content layer, clipped to its rectangle."""
        p.save()
        p.translate(x, top)
        p.setClipRect(QRectF(-4, 0, width + 8, area_h))

    @staticmethod
    def _end_area(p: QPainter, width: float, fade_h: float):
        """Soft top edge: older text fades out instead of being cut (only this strip of the layer is touched)."""
        if fade_h > 0:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            g = QLinearGradient(0, 0, 0, fade_h)
            g.setColorAt(0.0, QColor(0, 0, 0, 0))
            g.setColorAt(1.0, QColor(0, 0, 0, 255))
            p.fillRect(QRectF(-4, 0, width + 8, fade_h), g)
        p.restore()

    # ------------------------------------------------------------------ speakers: colour + names
    @staticmethod
    def _n_speakers() -> int:
        return max(1, len(theme().speaker_colors))

    def _colored(self, mic_id: int) -> bool:
        """Speaker colour on the text: whenever several speakers are configured, or this one has a colour
        chosen. Based on the configuration, not on who has spoken yet, so text never recolours mid-talk."""
        return self._n_speakers() > 1 or bool(theme().speaker_colors.get(mic_id))

    def _text_color(self, mic_id: int) -> QColor:
        return QColor(theme().speaker(mic_id) if self._colored(mic_id) else theme().c("text"))

    def _names(self) -> bool:
        return self.display.speaker_names and (self._n_speakers() > 1 or self.display.layout == "side_by_side")

    # ------------------------------------------------------------------ paragraphs
    def _flow_paragraphs(self, passages, hard_chars: int = 1_000_000, col="all"):
        """Group passages into paragraphs: break after a real pause, at a speaker change (if chosen) or when a
        paragraph gets long (then only at a sentence end). Each decision is made ONCE per passage and remembered,
        so old sentences scrolling out never regroup (= re-wrap) the visible text."""
        d = self.display
        key = (d.paragraphs, d.paragraph_pause_s, d.paragraph_max_chars, d.shows)
        if key != self._brk_key or len(self._brk) > 4000:
            self._brk, self._brk_key = {}, key
        paras, cur, chars, prev, prev_text = [], [], 0, None, ""
        for e in passages:
            text = self._main_text(e)[0].strip()
            if not text:
                continue
            if prev is not None:
                brk = self._brk.get((col, e.id))
                if brk is None:
                    pause = e.start - prev.end          # one session clock for all speakers
                    long_ = chars >= d.paragraph_max_chars and prev_text.endswith(SENTENCE_END)
                    spk = e.mic_id != prev.mic_id
                    brk = {"pause_or_speaker": pause >= d.paragraph_pause_s or spk or long_,
                           "pause_or_length": pause >= d.paragraph_pause_s or long_,
                           "pause": pause >= d.paragraph_pause_s,
                           "speaker": spk,
                           "never": False}.get(d.paragraphs, False)
                    brk = brk or chars >= hard_chars    # invisible safety break far above the screen
                    self._brk[(col, e.id)] = brk
                if brk:
                    paras.append(cur)
                    cur, chars = [], 0
            cur.append((e, text))
            chars += len(text) + 1
            prev, prev_text = e, text
        if cur:
            paras.append(cur)
        return paras

    @staticmethod
    def _para_alphas(pis: list[int], n: int) -> list[float]:
        """Paragraph-aware dimming. pis: paragraph index of every passage (in order); n: index of the newest.
        The newest sentence is brightest, the rest of its paragraph stays readable as one thought, older
        paragraphs step back as whole blocks."""
        out = []
        P = pis[n] if 0 <= n < len(pis) else 0
        for j, pi in enumerate(pis):
            if j >= n:
                out.append(1.0)
            elif pi == P:
                out.append(max(PARA_FLOOR, PARA_SAME - 0.08 * max(0, n - j - 2)))
            else:
                out.append(max(PARA_OLDEST, PARA_PREV - 0.06 * (P - pi - 1)))
        return out

    # ------------------------------------------------------------------ the text engine (flow + side by side)
    def _paint_text(self, p: QPainter, shown, x: float, width: float, top: float, bottom: float, s: float,
                    now: float, col, inline_names: bool):
        """One column of continuous text in the chosen style. `col` keys the column's own motion state
        (the whole flow, or one speaker in side by side)."""
        t = theme()
        style = self.display.style
        cs = self._cols.setdefault(col, _ColState())
        px = max(10, int(self.appearance.caption_px * s))
        lh = px * 1.32
        npx = max(8, int(px * 0.42))
        font = self._caption_font(px)
        name_font = self._caption_font(npx, QFont.Weight.DemiBold)
        area_h = bottom - top
        if area_h < lh:
            return
        screen_chars = int(area_h / lh * max(1.0, width / (px * 0.55)))
        paras = self._flow_paragraphs(shown, hard_chars=screen_chars * 2, col=col)
        keep, n_chars = [], 0                   # whole paragraphs only: trimming never re-wraps visible text
        for para in reversed(paras):
            keep.append(para)
            n_chars += sum(len(tx) + 1 for _, tx in para)
            if n_chars > screen_chars * 2.5:
                break
        paras = keep[::-1]
        flat = [(pi, e, seg) for pi, para in enumerate(paras) for e, seg in para]
        if not flat:
            return
        pis = [pi for pi, _, _ in flat]
        last = len(flat) - 1
        dt = 0.0 if cs.last_t is None else max(0.0, min(0.25, now - cs.last_t))
        cs.last_t = now
        # ---- stream: reading-pace reveal (words per passage)
        words = [max(1, len(seg.split())) for _, _, seg in flat]
        if style == "stream":
            if cs.style != "stream":            # entering the style: what is already there is not replayed
                for (_, e, _), w in zip(flat, words):
                    if now - self._arrival(e) > 1.5:
                        cs.rev[e.id] = float(w)
            backlog = sum(max(0.0, w - cs.rev.get(e.id, 0.0)) for (_, e, _), w in zip(flat, words))
            if backlog > STREAM_MAX_BACKLOG:    # never fall far behind the speaker: catch up silently
                for (_, e, _), w in zip(flat, words):
                    if backlog <= STREAM_MAX_BACKLOG * 0.5:
                        break
                    left = w - cs.rev.get(e.id, 0.0)
                    if left > 0:
                        cs.rev[e.id] = float(w)
                        cs.rev_start.setdefault(e.id, now - FADE_S)
                        backlog -= left
            budget = dt * min(STREAM_MAX_WPS, STREAM_WPS + 0.12 * backlog)
            if cs.moving_line:                  # the next line is still moving into place: words wait for it
                budget = 0.0
            for (_, e, _), w in zip(flat, words):
                r = cs.rev.get(e.id, 0.0)
                if r >= w:
                    continue
                if budget <= 0:
                    break
                take = min(w - r, budget)
                if r == 0:
                    cs.rev_start[e.id] = now
                cs.rev[e.id] = r + take
                budget -= take
            if backlog > 0:
                self._animating = True
            newest = max((j for j, (_, e, _) in enumerate(flat) if cs.rev.get(e.id, 0) > 0), default=0)
            k = _smooth((now - cs.rev_start.get(flat[newest][1].id, 0.0)) / FADE_S)
            if k < 1:
                self._animating = True
        else:
            newest = last
            k = 1.0 if style == "still" else self._progress(flat[last][1], now)
        cs.style = style
        # ---- paragraph-aware dimming, blended while the newest sentence arrives
        a_now = self._para_alphas(pis, newest)
        a_prev = self._para_alphas(pis, newest - 1) if newest > 0 else a_now
        alphas = [ap + (an - ap) * k for ap, an in zip(a_prev, a_now)]
        rising = style == "rolling" and k < 1.0
        if style == "rolling":
            alphas[newest] = k                  # fades in (and rises, below)
        # ---- layout + column image (cached: only rebuilt when text or brightness changes)
        dpr = self.devicePixelRatioF()
        key = (tuple((e.id, seg, self._text_color(e.mic_id).rgba()) for _, e, seg in flat),
               tuple(round(a * 40) for a in alphas), rising, width, px, font.family(), inline_names,
               self.display.speaker_style, dpr)
        if cs.key != key:
            cs.geo = self._build_text(paras, flat, alphas, font, name_font, width, lh, px, inline_names, rising)
            cs.key = key
            cs.img = None
        geo = cs.geo
        H = geo["H"]
        # ---- how far the text still has to travel (lag = px between its resting place and now)
        last_id = flat[last][1].id
        if cs.last_id is not None and cs.last_id != last_id and cs.last_id in geo["ranges"]:
            added = max(0.0, H - geo["end_y"][cs.last_id])
            if style == "rolling" and added > 0:
                cs.lag0, cs.t0 = self._lag(cs, now) + added, now
            elif style in ("stream", "teleprompter"):
                cs.lag += added
        cs.last_id = last_id
        if style == "rolling":
            lag = self._lag(cs, now)
        elif style == "teleprompter":
            if cs.lag > 0.5:
                v = min(TELE_MAX_LINES * lh, max(TELE_MIN_LINES * lh, 0.9 * cs.lag))
                cs.lag = max(0.0, cs.lag - v * dt)
            else:
                cs.lag = 0.0
            lag = cs.lag
        elif style == "stream":
            target = max(0.0, H - self._revealed_bottom(geo, flat, cs))
            cs.lag += (target - cs.lag) * (1.0 - math.exp(-dt / STREAM_TAU)) if dt > 0 else 0.0
            if abs(target - cs.lag) < 0.5:
                cs.lag = target
            cs.moving_line = cs.lag - target > 0.3 * lh
            lag = cs.lag
        else:
            cs.lag = cs.lag0 = 0.0
            lag = 0.0
        if lag > 0.5:
            self._animating = True
        y0 = area_h - H + lag                   # content y=0 drawn at this area y (bottom-anchored)
        # ---- draw: only the visible slice of the cached column image
        need_top = max(0.0, -y0 - 2 * lh)
        if cs.img is None or need_top < cs.img_top - 0.5:
            cs.img_top = max(0.0, min(need_top, H - area_h - 4 * lh))
            cs.img = self._render_layer(geo["layouts"], geo["tops"], cs.img_top, H, width, dpr)
            cs.rise_img = (self._render_layer(geo["rise"], geo["tops"], cs.img_top, H, width, dpr)
                           if geo["rise"] else None)
        self._begin_area(p, x, top, width, area_h)
        self._blit(p, cs.img, cs.img_top, y0, H, area_h, width, dpr)
        if cs.rise_img is not None and rising:
            self._blit(p, cs.rise_img, cs.img_top, y0 + lh * RISE_LINES * (1.0 - k), H, area_h, width, dpr)
        if style == "stream":
            self._mask_unrevealed(p, geo, flat, cs, y0)
        self._end_area(p, width, min(area_h * 0.38, lh * 3.2))

    @staticmethod
    def _lag(cs, now: float) -> float:
        e = (now - cs.t0) / (GLIDE_MS / 1000.0)
        if e >= 1.0 or cs.lag0 <= 0:
            return 0.0
        return cs.lag0 * (1.0 - (0.5 - 0.5 * math.cos(math.pi * e)))   # ease in AND out: one calm move

    def _build_text(self, paras, flat, alphas, font, name_font, width, lh, px, inline_names, rising):
        """QTextLayouts for the paragraphs + where every passage sits (for glides, reveal masks)."""
        multi = self._n_speakers() > 1
        clear = QColor(0, 0, 0, 0)
        newest_flat = len(flat) - 1

        def fmt(start, length, f, color):
            cf = QTextCharFormat(); cf.setFont(f); cf.setForeground(color)
            r = QTextLayout.FormatRange(); r.start, r.length, r.format = start, length, cf
            return r

        layouts, rise, tops, ranges, j = [], [], [], {}, 0
        y = 0.0
        gap = px * 0.9
        for pi, para in enumerate(paras):
            text, spans, prev_mic = "", [], None
            for e, seg in para:
                alpha = alphas[j]
                col = self._text_color(e.mic_id)
                changed = e.mic_id != prev_mic
                if multi and self.display.speaker_style == "color_newline" and changed and text:
                    text += " "
                lab_start = None
                if inline_names and changed:
                    label = e.speaker.upper().replace(" ", " ") + "  "
                    lead = " " if text and not text.endswith((" ", " ")) else ""
                    lab_start = len(text) + len(lead)
                    nc = QColor(col); nc.setAlphaF(alpha * 0.9)
                    spans.append((lab_start, len(label), name_font, nc, j == newest_flat))
                    text += lead + label
                elif text and not text.endswith((" ", " ")):
                    text += " "
                start = len(text)
                text += seg
                c = QColor(col); c.setAlphaF(alpha)
                spans.append((start, len(seg), font, c, j == newest_flat))
                ranges[e.id] = (pi, start if lab_start is None else lab_start, start, len(text))
                prev_mic = e.mic_id
                j += 1
            last_para = pi == len(paras) - 1
            if rising and last_para:
                tl, h = make_layout(text, font, width, lh, [fmt(a, b, f, clear if nw else c) for a, b, f, c, nw in spans])
                rl, _ = make_layout(text, font, width, lh, [fmt(a, b, f, c if nw else clear) for a, b, f, c, nw in spans])
                rise.append(rl)
            else:
                tl, h = make_layout(text, font, width, lh, [fmt(a, b, f, c) for a, b, f, c, _ in spans])
                rise.append(None)
            layouts.append(tl)
            tops.append(y)
            y += h + gap
        H = y - gap
        end_y = {}
        for eid, (pi, _, _, end) in ranges.items():
            line = layouts[pi].lineForTextPosition(max(0, end - 1))
            end_y[eid] = tops[pi] + (line.y() + line.height() if line.isValid() else 0.0)
        return {"layouts": layouts, "rise": rise if any(r is not None for r in rise) else None,
                "tops": tops, "H": H, "ranges": ranges, "end_y": end_y}

    @staticmethod
    def _render_layer(layouts, tops, y_from: float, H: float, width: float, dpr: float) -> QImage:
        hh = max(1.0, H - y_from)
        img = QImage(int((width + 8) * dpr), int((hh + 8) * dpr), QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        lp = QPainter(img)
        lp.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QRectF(-4, -4, width + 8, hh + 8)
        for tl, ty in zip(layouts, tops):
            if tl is None:
                continue
            yy = ty - y_from
            tl.draw(lp, QPointF(4, yy), [], clip)          # lines outside the slice are skipped
        lp.end()
        return img

    @staticmethod
    def _blit(p, img, img_top, y0, H, area_h, width, dpr):
        """Draw the part of a column image that is inside the text area."""
        if img is None:
            return
        y_img = y0 + img_top                    # where the image's top lands in the area
        a = max(0.0, -y_img)
        b = min(img.height() / dpr, area_h - y_img)
        if b <= a:
            return
        p.drawImage(QRectF(-4, y_img + a, width + 8, b - a), img,
                    QRectF(0, a * dpr, img.width(), (b - a) * dpr))

    @staticmethod
    def _word_bounds(seg: str) -> list[int]:
        """Start offsets of the words of a passage + its end."""
        out, inside = [], False
        for i, ch in enumerate(seg):
            if not ch.isspace() and not inside:
                out.append(i)
            inside = not ch.isspace()
        return out + [len(seg)]

    @staticmethod
    def _line_rects(tl, a: int, b: int):
        for i in range(tl.lineCount()):
            ln = tl.lineAt(i)
            ls, le = ln.textStart(), ln.textStart() + ln.textLength()
            s0, s1 = max(a, ls), min(b, le)
            if s0 >= s1:
                continue
            x0, x1 = ln.cursorToX(s0), ln.cursorToX(s1)
            x0 = x0[0] if isinstance(x0, tuple) else x0
            x1 = x1[0] if isinstance(x1, tuple) else x1
            yield QRectF(x0, ln.y(), max(1.0, x1 - x0) + 2, ln.height())

    def _hidden_ranges(self, flat, cs, geo):
        """(paragraph, from, to, opacity of what stays) for every not yet revealed part (stream style)."""
        out = []
        for _, e, seg in flat:
            pi, lab, start, end = geo["ranges"][e.id]
            bounds = self._word_bounds(seg)
            n = len(bounds) - 1
            r = cs.rev.get(e.id, 0.0)
            if r >= n:
                continue
            full = int(r)
            frac = r - full
            cut = lab if full == 0 else start + bounds[full]
            if frac > 0 and full < n:
                nxt = start + bounds[full + 1]
                out.append((pi, cut, nxt, frac))   # the word being revealed fades in
                cut = nxt
            out.append((pi, cut, end, 0.0))
        return out

    def _revealed_bottom(self, geo, flat, cs) -> float:
        """Content y of the bottom of the line where the NEXT word appears: the stream keeps that line at the
        bottom edge, so a new line is already in place while its first word fades in (never half cut off)."""
        hidden = self._hidden_ranges(flat, cs, geo)
        if not hidden:
            return geo["H"]
        pi, a, _, _ = hidden[0]
        tl = geo["layouts"][pi]
        line = tl.lineForTextPosition(a)
        if not line.isValid():
            return geo["H"]
        return geo["tops"][pi] + line.y() + line.height()

    def _mask_unrevealed(self, p, geo, flat, cs, y0):
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        p.setPen(Qt.PenStyle.NoPen)
        for pi, a, b, keep in self._hidden_ranges(flat, cs, geo):
            tl = geo["layouts"][pi]
            p.setBrush(QColor(0, 0, 0, int(255 * (1.0 - keep))))
            for r in self._line_rects(tl, a, b):
                p.drawRect(r.translated(4 - 4, y0 + geo["tops"][pi]).adjusted(-1, 0, 1, 1))
        p.restore()

    def settle_motion(self):
        """Jump every animation to its resting state (screenshots, tests)."""
        for cs in self._cols.values():
            cs.lag = cs.lag0 = 0.0
            cs.rev = {k: 1e9 for k in cs.rev}
        self._anim.stop()
        self._d = 0.0
        self.invalidate()

    # ------------------------------------------------------------------ passages (blocks)
    def _paint_column(self, p: QPainter, shown, x: float, width: float, top: float, bottom: float, s: float,
                      now: float, glide: bool):
        t = theme()
        px = max(10, int(self.appearance.caption_px * s))
        lh = px * 1.28
        spx = max(9, int(px * 0.46))
        show_names = self._names()
        hist = self.display.history
        blocks = []
        for e in shown[-(hist + 1):]:           # + the passage that is just leaving (fades out at the top)
            main, sec = self._main_text(e)
            ml, mh = make_layout(main, self._caption_font(px), width, lh)
            sl, sh = (make_layout(sec, self._caption_font(spx, QFont.Weight.Normal), width, spx * 1.4)
                      if sec else (None, 0.0))
            name_h = spx * 1.6 if show_names else 0.0
            blocks.append((e, ml, mh, sl, sh, name_h))
        gap = px * 0.75
        height = lambda b: b[5] + b[2] + (b[4] + px * 0.2 if b[3] is not None else 0)
        area_h = bottom - top
        # older passages that do not fit completely are not dropped: they run up under the soft top edge
        vis = blocks[-hist:]
        while len(vis) > 1 and sum(height(b) for b in vis[1:]) + gap * (len(vis) - 1) > area_h:
            vis.pop(0)
        leaving = blocks[len(blocks) - len(vis) - 1] if len(blocks) > len(vis) else None
        newest = blocks[-1][0]
        k_new = self._progress(newest, now)
        if glide:
            if newest.id != self._col_newest:
                if self._col_newest is not None and self._motion() and self.display.style != "still":
                    self._start_glide(height(blocks[-1]) + gap)
                self._col_newest = newest.id
            if self._anim.state() == QVariantAnimation.State.Running:
                self._animating = True
        d = self._d if glide else 0.0
        total = sum(height(b) for b in vis) + gap * max(0, len(vis) - 1)
        self._begin_area(p, x, top, width, area_h)
        y = area_h - total + d
        n = len(vis)
        items = [(b, self._dim(n - 1 - i, k_new) * (k_new if i == n - 1 else 1.0)) for i, b in enumerate(vis)]
        if leaving is not None and k_new < 1.0:
            items.insert(0, (leaving, recency(n - 1) * (1.0 - k_new)))
            y -= height(leaving) + gap
        rise = lh * RISE_LINES * (1.0 - k_new) if (self._motion() and not glide) else 0.0
        for i, ((e, ml, mh, sl, sh, name_h), alpha) in enumerate(items):
            bh = name_h + mh + (sh + px * 0.2 if sl is not None else 0)
            yy = y + (rise if i == len(items) - 1 else 0.0)
            if alpha > 0.01 and yy < area_h and yy + bh > 0:
                self._draw_block(p, t, e, ml, mh, sl, sh, name_h, yy, width, spx, px, alpha,
                                 self._text_color(e.mic_id))
            y += bh + gap
        self._end_area(p, width, min(area_h * 0.3, px * 2.4))

    @staticmethod
    def _draw_block(p, t, e, ml, mh, sl, sh, name_h, y, width, spx, px, alpha, text_col):
        if name_h:
            col = QColor(t.speaker(e.mic_id)); col.setAlphaF(alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(spx * 0.35, y + name_h * 0.45), spx * 0.3, spx * 0.3)
            p.setFont(t.font(spx, QFont.Weight.DemiBold))
            p.setPen(col)
            p.drawText(QRectF(spx, y, width, name_h * 0.9), Qt.AlignmentFlag.AlignVCenter, e.speaker)
            y += name_h
        c = QColor(text_col); c.setAlphaF(alpha)
        p.setPen(c)
        ml.draw(p, QPointF(0, y))
        y += mh
        if sl is not None:
            y += px * 0.2
            c2 = QColor(t.c("text-2")); c2.setAlphaF(alpha)
            p.setPen(c2)
            sl.draw(p, QPointF(0, y))

    # ------------------------------------------------------------------ background light
    def _paint_background(self, p: QPainter):
        t = theme()
        w, h = self.width(), self.height()
        k = max(0.0, min(1.0, self.appearance.glow / 100.0))
        if k <= 0:
            p.fillRect(self.rect(), t.c("bg"))
            return
        phase = (time.monotonic() - self._t0) if self.glow_moving() else 0.0
        sw, sh = max(48, w // 8), max(48, h // 8)
        key = (sw, sh, k, phase, t.hex("bg"), t.hex("glow-a"), t.hex("glow-b"))
        if self._glow_img is None or key != self._glow_key:
            img = QImage(sw, sh, QImage.Format.Format_RGB32)
            img.fill(t.c("bg"))
            gp = QPainter(img)
            gp.setRenderHint(QPainter.RenderHint.Antialiasing)
            for i, (token, cx, cy, rad) in enumerate((("glow-a", 0.05, 0.0, 1.05), ("glow-b", 0.95, 0.85, 0.9))):
                a = 2 * math.pi * phase / GLOW_PERIOD_S + i * 2.1
                dx, dy = 0.08 * math.sin(a), 0.06 * math.sin(a * 0.73 + 1.3 * i)
                breathe = 1.0 + 0.07 * math.sin(a * 1.37 + i)
                c = QColor(t.c(token))
                g = QRadialGradient(QPointF(sw * (cx + dx), sh * (cy + dy)), max(sw, sh) * rad * breathe)
                c0 = QColor(c); c0.setAlphaF(0.85 * k)
                c1 = QColor(c); c1.setAlphaF(0.0)
                g.setColorAt(0.0, c0)
                g.setColorAt(1.0, c1)
                gp.fillRect(QRectF(0, 0, sw, sh), g)
            gp.end()
            self._glow_img, self._glow_key = img, key
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(0, 0, w, h), self._glow_img)

    # ------------------------------------------------------------------ preview: live line
    def _paint_live(self, p: QPainter, margin: float, bottom: float, w: float, s: float) -> float:
        """Preview only: 'Live monitor · operator only' with the provisional text per speaker."""
        t = theme()
        fpx = max(9, int(12 * s * 1.6))
        lh = fpx * 1.5
        live = [ev for ev in self.model.live.values() if ev.words]
        rows = max(1, len(live))
        block_h = fpx * 1.4 + rows * lh + 8 * s
        y0 = bottom - block_h
        p.setFont(t.font(max(8, int(11 * s * 1.5)), QFont.Weight.DemiBold))
        p.setPen(t.c("text-muted"))
        p.drawText(QRectF(margin, y0, w, fpx * 1.3), Qt.AlignmentFlag.AlignVCenter, "Live monitor · operator only")
        y = y0 + fpx * 1.4
        f = t.font(fpx)
        fm = QFontMetricsF(f)
        p.setFont(f)
        if not live:
            p.setPen(t.c("text-2"))
            p.drawText(QRectF(margin, y, w - 2 * margin, lh), Qt.AlignmentFlag.AlignVCenter, "Waiting for speech…")
        for ev in sorted(live, key=lambda e: e.mic_id):
            text = "".join(wd.text for wd in ev.words).strip()
            prefix = f"{ev.speaker}: " if len(self.model.live) > 1 or self.display.speaker_names else ""
            avail = w - 2 * margin - fm.horizontalAdvance(prefix)
            el = fm.elidedText(text, Qt.TextElideMode.ElideLeft, int(avail))
            if prefix:
                p.setPen(t.speaker(ev.mic_id))
                p.drawText(QRectF(margin, y, fm.horizontalAdvance(prefix) + 2, lh), Qt.AlignmentFlag.AlignVCenter, prefix)
            p.setPen(t.c("text-2"))
            p.drawText(QRectF(margin + fm.horizontalAdvance(prefix), y, avail + 4, lh), Qt.AlignmentFlag.AlignVCenter, el)
            y += lh
        p.fillRect(QRectF(margin, y0 - 10 * s, w - 2 * margin, 1), t.c("border"))
        return y0 - 20 * s


class PreviewFrame(QWidget):
    """Keeps the audience aspect ratio, centered, with an accent top edge (like the audience window)."""

    def __init__(self, view: AudienceView, parent=None):
        super().__init__(parent)
        self.view = view
        view.setParent(self)
        theme().changed.connect(self.update)

    def _rect(self) -> QRect:
        portrait = self.view.display.orientation == "portrait"
        ratio = 660 / 900 if portrait else 16 / 9
        w, h = self.width(), self.height()
        if w / max(1, h) > ratio:
            fh, fw = h, int(h * ratio)
        else:
            fw, fh = w, int(w / ratio)
        return QRect((w - fw) // 2, (h - fh) // 2, fw, fh)

    def resizeEvent(self, e):
        self.view.setGeometry(self._rect().adjusted(1, 2, -1, -1))
        super().resizeEvent(e)

    def relayout(self):
        self.view.setGeometry(self._rect().adjusted(1, 2, -1, -1))
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self._rect())
        p.setPen(t.c("border"))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.fillRect(QRectF(r.left() + 6, r.top(), r.width() - 12, 2), t.c("accent"))


class AudienceWindow(QWidget):
    """Separate window for the audience (second screen / projector). F or F11: fullscreen, Esc: leave fullscreen.
    Follows the orientation setting: portrait and landscape each remember their own window position and size."""
    closed = Signal()
    SIZES = {"portrait": (660, 900), "landscape": (1280, 720)}

    def __init__(self, model: AudienceModel, display, appearance, settings_ui: dict):
        super().__init__(None, Qt.WindowType.Window)
        self.settings_ui = settings_ui
        self.display = display
        self.setWindowTitle("Audience · F for fullscreen")
        self.view = AudienceView(model, display, appearance, preview=False, parent=self)
        self._orientation = display.orientation
        settings_ui.pop("audience_geometry", None)      # pre-orientation key: size did not follow the setting
        if not self._restore(self._orientation):
            self._default_geometry(self._orientation, None)
        for k in ("F", "F11"):
            QShortcut(QKeySequence(k), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("Esc"), self, activated=self.leave_fullscreen)

    @staticmethod
    def _key(o: str) -> str:
        return f"audience_geometry_{o}"

    def _restore(self, o: str) -> bool:
        geo = self.settings_ui.get(self._key(o))
        return bool(geo) and bool(self.restoreGeometry(QByteArray.fromHex(geo.encode())))

    def _save(self):
        self.settings_ui[self._key(self._orientation)] = bytes(self.saveGeometry().toHex()).decode()

    def _default_geometry(self, o: str, center):
        w, h = self.SIZES[o]
        scr = (self.screen() or self.window().screen()).availableGeometry()
        f = min(1.0, scr.width() * 0.92 / w, scr.height() * 0.92 / h)
        r = QRect(0, 0, int(w * f), int(h * f))
        r.moveCenter(center if center is not None else scr.center())
        r.moveLeft(max(scr.left(), min(r.left(), scr.right() - r.width())))
        r.moveTop(max(scr.top(), min(r.top(), scr.bottom() - r.height())))
        self.setGeometry(r)

    def apply_orientation(self):
        """Called when the orientation setting changes: the window takes the new shape (keeping its centre).
        Fullscreen / maximized windows keep filling the screen; the text simply re-flows."""
        o = self.display.orientation
        if o == self._orientation:
            return
        self._save()
        self._orientation = o
        if self.isFullScreen() or self.isMaximized():
            self.view.invalidate()
            return
        center = self.geometry().center()
        if not self._restore(o):
            self._default_geometry(o, center)

    def resizeEvent(self, e):
        self.view.setGeometry(self.rect())
        super().resizeEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_title_bar(self, theme().resolved == "dark")

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()

    def closeEvent(self, e):
        self._save()
        self.closed.emit()
        super().closeEvent(e)
