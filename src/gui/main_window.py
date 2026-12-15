"""Operator workspace. Talks to the engine only through a `Backend` (signals in, commands out).

Layout: header (wordmark, measured chips, Open audience) · tab bar · [workspace: transcript + audience preview,
control card, footer] | [settings column for the active tab]. A separate audience window shows the captions.

GUI-thread rules: events arrive via queued Qt signals, are batched and applied at most ~30 Hz, and a
heartbeat watchdog measures event-loop stalls.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetricsF, QGuiApplication, QKeySequence, QPainter,
                           QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout,
                               QWidget)

import config
from src import languages
from src.core.events import PROVISIONAL, StatusEvent, TranscriptEvent
from src.gui.backend import (CALIBRATING, ERROR, LOADING, READY, RECORDING, STOPPING, TESTING, Backend, Metrics,
                             Readiness)
from src.gui.theme import icons, tokens
from src.gui.theme.manager import set_dark_title_bar, theme
from src.gui.theme.tokens import HEADER_H, MIN_H, MIN_W, PANEL_W, TABS_H, TYPE
from src.gui.views.audience import AudienceModel, AudienceView, AudienceWindow, PreviewFrame
from src.gui.views.states import EmptyState, LoadingView
from src.gui.views.tabs import AppearancePanel, AudiencePanel, SessionPanel, SpeakersPanel
from src.gui.widgets.controls import Chip, VUMeter
from src.gui.widgets.panel import Segmented, label
from src.gui.widgets.toast import ToastHost
from src.gui.widgets.transcript import TranscriptCanvas

log = logging.getLogger(__name__)
FLUSH_MS = 33          # ~30 Hz UI updates
HEARTBEAT_MS = 20

TABS = [("speakers", "Speakers", "user"), ("audience", "Audience", "captions"),
        ("appearance", "Appearance", "settings"), ("session", "Session", "activity")]


class TabButton(QAbstractButton):
    def __init__(self, text, icon):
        super().__init__()
        self.setText(text)
        self.icon_name = icon
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(TABS_H)
        theme().changed.connect(self.update)

    def sizeHint(self):
        fm = QFontMetricsF(theme().font(14, QFont.Weight.DemiBold))
        return QSize(int(fm.horizontalAdvance(self.text()) + 18 + 8 + 28), TABS_H)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        col = t.c("text") if (on or self.underMouse()) else t.c("text-2")
        icons.paint(p, self.icon_name, col.name(), QRectF(14, (self.height() - 18) / 2, 18, 18))
        p.setFont(t.font(14, QFont.Weight.DemiBold if on else QFont.Weight.Normal))
        p.setPen(col)
        p.drawText(QRectF(14 + 18 + 8, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignVCenter, self.text())
        if on:
            p.fillRect(QRectF(0, self.height() - 2, self.width(), 2), t.c("accent"))
        if self.hasFocus():
            p.setPen(t.c("accent-fg"))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 6, -2, -6), 6, 6)


class StartButton(QPushButton):
    def __init__(self):
        super().__init__("Start listening")
        self.setProperty("kind", "primary")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(168)
        self.recording = False
        theme().changed.connect(self._icon)
        self._icon()

    def set_recording(self, on: bool, label_: str | None = None):
        self.recording = on
        self.setText(label_ or ("Stop listening" if on else "Start listening"))
        self.setToolTip(("Stop" if on else "Start") + " listening  (F8)")
        self._icon()

    def _icon(self):
        self.setIcon(icons.icon("stop" if self.recording else "play", theme().hex("accent-text"), 16))


class StatusDot(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(12, 12)
        self.tone = "muted"
        theme().changed.connect(self.update)

    def set_tone(self, tone):
        self.tone = tone
        self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush({"rec": t.c("accent-fg"), "ok": t.c("success"), "warn": t.c("warning")}.get(self.tone, t.c("text-muted")))
        p.drawEllipse(QPointF(6, 6), 4, 4)


class MainWindow(QMainWindow):
    def __init__(self, backend: Backend, settings: config.Settings, settings_path: Path | None = None):
        super().__init__()
        self.backend = backend
        self.settings = settings
        self.settings_path = settings_path
        backend.attach(settings)
        self.state = LOADING
        self.metrics = Metrics()
        self.readiness = Readiness()
        self.rec_started: float | None = None
        self._pending: list = []
        self._levels: dict = {}
        self.max_stall_ms = 0.0
        self._hb_last = time.perf_counter()
        self.devices: list[dict] = []
        self.programs: list[dict] = []
        self.audience_model = AudienceModel()
        self.audience_window: AudienceWindow | None = None
        self.fullscreen_captions = True
        self.setMinimumSize(MIN_W, MIN_H)
        self._sync_speaker_colors()
        self._apply_crosstalk()
        self._apply_amplify(initial=True)
        self._apply_appearance()
        self._build()
        self._wire()
        self._shortcuts()
        self._restore_geometry()
        self._set_state(LOADING)

    # ================================================================== build
    def _build(self):
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # header
        head = QWidget()
        head.setObjectName("Header")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        head.setFixedHeight(HEADER_H)
        h = QHBoxLayout(head)
        h.setContentsMargins(24, 0, 20, 0)
        h.setSpacing(14)
        self.brand = label(self.settings.appearance.brand, "brand")
        self.app_title = label(self.settings.appearance.title, "app-title")
        h.addWidget(self.brand)
        h.addWidget(self.app_title)
        h.addStretch(1)
        self.cpu_badge = Chip("alert", "CPU mode, slow")
        self.cpu_badge.set("CPU mode, slow", "danger", "The GPU is not in use. Recognition is much slower.")
        self.cpu_badge.hide()
        self.gpu_chip = Chip("gpu", "—")
        self.gpu_chip.setToolTip("GPU and memory in use (measured)")
        self.lat_chip = Chip("timer", "Live — · Final —", mono=True)
        self.lat_chip.setToolTip("Measured latency (median): live preview · final text")
        self.local_chip = Chip("laptop", "Local")
        self.local_chip.setToolTip("Processing runs on this computer. Nothing is sent anywhere.")
        for w in (self.cpu_badge, self.gpu_chip, self.lat_chip, self.local_chip):
            h.addWidget(w)
        h.addSpacing(6)
        self.audience_btn = QPushButton("Open audience  ↗")
        self.audience_btn.setProperty("kind", "outline")
        self.audience_btn.setToolTip("Open the audience window  (F11 for fullscreen)")
        h.addWidget(self.audience_btn)
        v.addWidget(head)

        # tabs
        tabs = QWidget()
        tabs.setObjectName("Tabs")
        tabs.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        th = QHBoxLayout(tabs)
        th.setContentsMargins(12, 0, 20, 0)
        th.setSpacing(4)
        self.tab_buttons: list[TabButton] = []
        for i, (key, text, icon) in enumerate(TABS):
            b = TabButton(text, icon)
            b.setToolTip(f"{text}  (Ctrl+{i + 1})")
            b.clicked.connect(lambda _=False, i=i: self.select_tab(i))
            self.tab_buttons.append(b)
            th.addWidget(b)
        th.addStretch(1)
        self.rec_label = label("", "rec-timer")
        th.addWidget(self.rec_label)
        v.addWidget(tabs)

        # body: workspace | panel
        body = QWidget()
        bh = QHBoxLayout(body)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(0)
        ws = QWidget()
        ws.setObjectName("Workspace")
        wv = QVBoxLayout(ws)
        wv.setContentsMargins(24, 16, 24, 14)
        wv.setSpacing(12)
        row = QHBoxLayout()
        self.ws_title = label("Transcript", "heading")
        row.addWidget(self.ws_title)
        row.addStretch(1)
        self.view_mode = Segmented([("both", "Both"), ("transcript", "Transcript"), ("preview", "Audience preview")],
                                   self.settings.ui.get("view", "both"), name="Workspace view")
        self.view_mode.setFixedWidth(330)
        row.addWidget(self.view_mode)
        wv.addLayout(row)
        content = QHBoxLayout()
        content.setSpacing(20)
        self.canvas_host = QWidget()
        g = QVBoxLayout(self.canvas_host)
        g.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        self.canvas = TranscriptCanvas()
        self.loading = LoadingView()
        self.empty = EmptyState()
        grid.addWidget(self.canvas, 0, 0)
        grid.addWidget(self.loading, 0, 0)
        grid.addWidget(self.empty, 0, 0)
        g.addLayout(grid)
        self.preview_view = AudienceView(self.audience_model, self.settings.display, self.settings.appearance,
                                         preview=True)
        self.preview_view.app_title = self.settings.appearance.title
        self.preview = PreviewFrame(self.preview_view)
        self.preview.setMinimumWidth(240)
        content.addWidget(self.canvas_host, 3)
        content.addWidget(self.preview, 2)
        wv.addLayout(content, 1)

        # control card
        card = QWidget()
        card.setObjectName("ControlCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        ch = QHBoxLayout(card)
        ch.setContentsMargins(16, 10, 10, 10)
        ch.setSpacing(12)
        info = QVBoxLayout()
        info.setSpacing(4)
        srow = QHBoxLayout()
        srow.setSpacing(10)
        self.status_dot = StatusDot()
        self.status_lbl = label("Starting…")
        srow.addWidget(self.status_dot)
        srow.addWidget(self.status_lbl)
        srow.addStretch(1)
        info.addLayout(srow)
        self.meters_box = QHBoxLayout()            # one labelled meter per speaker, own row (up to 8)
        self.meters_box.setSpacing(18)
        self.meters_box.setContentsMargins(22, 0, 0, 0)
        info.addLayout(self.meters_box)
        ch.addLayout(info, 1)
        self.clear_btn = QPushButton("Clear display")
        self.clear_btn.setProperty("kind", "ghost")
        self.clear_btn.setToolTip("Clear the audience captions (the transcript and saved files are kept)")
        self.start_btn = StartButton()
        ch.addWidget(self.clear_btn)
        ch.addWidget(self.start_btn)
        wv.addWidget(card)
        # footer
        foot = QHBoxLayout()
        foot.setSpacing(14)
        self.privacy_lbl = label("", "help")
        foot.addWidget(self.privacy_lbl)
        foot.addStretch(1)
        self.saved_btn = QPushButton("Not saved yet")
        self.saved_btn.setProperty("kind", "quiet")
        self.saved_btn.setToolTip("Autosave status. Click to open the session folder.")
        self.words_lbl = label("0 words", "help")
        self.save_btn = QPushButton("Save TXT")
        self.save_btn.setProperty("kind", "outline")
        self.save_btn.setToolTip("Save the transcript as…  (Ctrl+S)")
        self.sessions_btn = QPushButton("Saved sessions")
        self.sessions_btn.setProperty("kind", "outline")
        for w in (self.saved_btn, self.words_lbl, self.save_btn, self.sessions_btn):
            foot.addWidget(w)
        wv.addLayout(foot)
        bh.addWidget(ws, 1)

        # settings column
        self.panel_host = QWidget()
        self.panel_host.setObjectName("Panel")
        self.panel_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.panel_host.setFixedWidth(PANEL_W)
        pv = QVBoxLayout(self.panel_host)
        pv.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        pv.addWidget(self.stack)
        bh.addWidget(self.panel_host)
        v.addWidget(body, 1)

        self.devices = self.backend.input_devices()
        self.programs = self.backend.programs()
        self.panels = [SpeakersPanel(self), AudiencePanel(self), AppearancePanel(self), SessionPanel(self)]
        for p in self.panels:
            self.stack.addWidget(p)
        self.input_panel, self.audience_panel, self.appearance_panel, self.session_panel = self.panels
        self.toasts = ToastHost(self, 120)
        self.select_tab(self.settings.ui.get("tab", 0))
        self._refresh_languages()
        self._rebuild_meters()
        self._apply_view_mode()
        self._update_privacy()

    def _rebuild_meters(self):
        while self.meters_box.count():
            it = self.meters_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.meters = []
        n = len(self.settings.speakers)
        bar = 110 if n <= 2 else (80 if n <= 4 else 56)
        for i, sp in enumerate(self.settings.speakers):
            name = sp.name if len(sp.name) <= 14 else sp.name[:13] + "…"
            m = VUMeter(name if n > 1 else "")
            m.setToolTip(f"{sp.name}: input level")
            m.setMinimumWidth(0)
            m.setFixedWidth(m.sizeHint().width() - 140 + bar)
            self.meters.append(m)
            self.meters_box.addWidget(m)
        self.meters_box.addStretch(1)
        self.canvas.live.set_mics(n)

    # ================================================================== wiring
    def _wire(self):
        be = self.backend
        be.transcript.connect(self._queue_event)
        be.status.connect(self._on_status)
        be.state_changed.connect(self._set_state)
        be.loading_step.connect(self.loading.set_step)
        be.levels.connect(self._levels.update)
        be.metrics.connect(self._on_metrics)
        be.readiness.connect(self._on_readiness)
        be.session_started.connect(self._on_session_started)
        be.diagnostic_done.connect(self._show_diagnostic)
        self.start_btn.clicked.connect(self.toggle_recording)
        self.clear_btn.clicked.connect(self.audience_model.clear)
        self.audience_btn.clicked.connect(self.toggle_audience)
        self.saved_btn.clicked.connect(self.open_session_folder)
        self.sessions_btn.clicked.connect(self.open_sessions_root)
        self.save_btn.clicked.connect(lambda: self.save_as())
        self.view_mode.changed.connect(self._set_view_mode)
        self.canvas.view.retry.connect(self.backend.retry_translation)
        self._flush_t = QTimer(self, interval=FLUSH_MS)
        self._flush_t.timeout.connect(self._flush)
        self._flush_t.start()
        self._clock_t = QTimer(self, interval=250)
        self._clock_t.timeout.connect(self._tick_clock)
        self._clock_t.start()
        self._hb = QTimer(self, interval=HEARTBEAT_MS)
        self._hb.timeout.connect(self._heartbeat)
        self._hb.start()
        self._save_t = QTimer(self, singleShot=True, interval=400)
        self._save_t.timeout.connect(self._save_settings)
        # remote control (phone / tablet)
        from src.remote.server import RemoteBridge
        self.remote_server = None
        self.remote_bridge = RemoteBridge(self)
        self.remote_bridge.command.connect(self.remote_command)
        self._remote_t = QTimer(self, interval=300)
        self._remote_t.timeout.connect(self._publish_remote_state)
        if self.settings.remote_enabled:
            self._set_remote(True)

    def _shortcuts(self):
        self.shortcuts: dict[str, QShortcut] = {}

        def sc(name, keys, fn):
            for k in keys:
                s = QShortcut(QKeySequence(k), self)
                s.setContext(Qt.ShortcutContext.WindowShortcut)
                s.activated.connect(fn)
                self.shortcuts[f"{name}:{k}"] = s
        sc("record", ["F8"], self.toggle_recording)
        sc("mics", ["Ctrl+M", "F2"], lambda: self.select_tab(0, focus_source=True))
        sc("settings", ["Ctrl+,"], self.toggle_panel)
        sc("save_as", ["Ctrl+S"], lambda: self.save_as())
        sc("copy_all", ["Ctrl+Shift+C"], self.copy_transcript)
        sc("caption", ["F11"], self.audience_fullscreen)
        sc("swap", ["Ctrl+Shift+L"], self.swap_languages)
        sc("escape", ["Esc"], self.escape)
        for i in range(len(TABS)):
            sc(f"tab{i + 1}", [f"Ctrl+{i + 1}"], lambda i=i: self.select_tab(i))

    # ================================================================== tabs / view
    def select_tab(self, i: int, focus_source: bool = False):
        i = max(0, min(len(TABS) - 1, int(i)))
        for j, b in enumerate(self.tab_buttons):
            b.setChecked(j == i)
        self.stack.setCurrentIndex(i)
        self.panel_host.show()
        self.settings.ui["tab"] = i
        if focus_source and self.input_panel.cards:
            self.input_panel.cards[0].source.setFocus()

    def toggle_panel(self):
        self.panel_host.setVisible(not self.panel_host.isVisible())

    def _set_view_mode(self, mode):
        self.settings.ui["view"] = mode
        self._apply_view_mode()
        self._save_t.start()

    def _apply_view_mode(self):
        mode = self.settings.ui.get("view", "both")
        self.canvas_host.setVisible(mode in ("both", "transcript"))
        self.preview.setVisible(mode in ("both", "preview"))
        self.ws_title.setText({"preview": "Audience preview"}.get(mode, "Transcript"))
        self.preview.relayout()

    # ================================================================== state
    def _set_state(self, state: str):
        self.state = state
        rec = state in (RECORDING, CALIBRATING)
        self.loading.setVisible(state == LOADING)
        if rec and self.rec_started is None:
            self.rec_started = time.time()
        if not rec:
            self.rec_started = None
        self.start_btn.setEnabled(state in (READY, RECORDING, CALIBRATING, TESTING))
        self.session_panel.new_btn.setEnabled(state in (READY, ERROR, TESTING))
        self.start_btn.set_recording(rec or state == TESTING,
                                     {STOPPING: "Finishing…", TESTING: "Stop test"}.get(state))
        self.canvas.live.set_recording(rec, calibrating=state == CALIBRATING)
        self.input_panel.set_editable(state in (READY, ERROR))
        msg, tone = {
            LOADING: ("Loading models…", "muted"),
            READY: ("Choose your sources, then start listening.", "ok"),
            CALIBRATING: ("Measuring room noise… stay quiet for two seconds", "warn"),
            RECORDING: (self._listening_msg(), "rec"),
            STOPPING: ("Finishing: translating and saving the last sentences…", "warn"),
            TESTING: ("Input test: levels only, nothing is transcribed or saved.", "warn"),
            ERROR: ("The engine could not start. See the message and run the diagnostic.", "warn"),
        }.get(state, ("", "muted"))
        self.status_lbl.setText(msg)
        self.status_dot.set_tone(tone)
        if state != TESTING and self.input_panel.test_btn.isChecked():
            self.input_panel.test_btn.blockSignals(True)
            self.input_panel.test_btn.setChecked(False)
            self.input_panel.test_btn.blockSignals(False)
        self._update_empty()
        self._tick_clock()

    def _listening_msg(self) -> str:
        n = len(self.settings.speakers)
        return f"Listening · {n} speaker{'s' if n > 1 else ''}"

    def _update_empty(self):
        has_rows = self.canvas.view.model().rowCount() > 0
        if self.state in (READY, TESTING, ERROR) and not has_rows:
            self.empty.mode = "ready"
            self.empty.show()
        elif self.state in (CALIBRATING, RECORDING) and not has_rows and not self.canvas.live.lines:
            self.empty.mode = "calibrating" if self.state == CALIBRATING else "listening"
            self.empty.show()
            self.empty.update()
        else:
            self.empty.hide()
        self.canvas.live.setVisible(not self.empty.isVisible() or self.state not in (CALIBRATING, RECORDING))

    def _tick_clock(self):
        if self.rec_started is None:
            self.rec_label.setText("")
        else:
            s = int(time.time() - self.rec_started)
            self.rec_label.setText(f"●  {s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")
        if self.metrics.saved_at:
            self.saved_btn.setText("Saved " + time.strftime("%H:%M:%S", time.localtime(self.metrics.saved_at)))

    def _heartbeat(self):
        now = time.perf_counter()
        stall = (now - self._hb_last) * 1000 - HEARTBEAT_MS
        if stall > self.max_stall_ms:
            self.max_stall_ms = stall
        self._hb_last = now

    # ================================================================== events
    def _queue_event(self, ev):
        self._pending.append(ev)

    def _flush(self):
        if self._levels:
            for mic, (rms, peak) in dict(self._levels).items():
                if mic < len(self.meters):
                    self.meters[mic].set_level(rms, peak)
                if mic < len(self.input_panel.cards):
                    self.input_panel.cards[mic].meter.set_level(rms, peak)
            for card, sup in zip(self.input_panel.cards, self._suppressed_now()):
                text = "Quieted: another speaker is talking (mic separation)" if sup else ""
                if card.quieted.text() != text:
                    card.quieted.setText(text)
        if not self._pending:
            return
        batch, self._pending = self._pending, []
        latest_prov: dict[int, TranscriptEvent] = {}
        for ev in batch:
            if ev.stage == PROVISIONAL:
                latest_prov[ev.mic_id] = ev          # coalesce: only the newest provisional per mic
            else:
                self.canvas.on_event(ev)
                self.audience_model.on_event(ev)
        for ev in latest_prov.values():
            self.canvas.on_event(ev)
            self.audience_model.on_event(ev)
        self._update_empty()

    def _on_status(self, st: StatusEvent):
        if st.level == "fatal":
            QMessageBox.critical(self, self.settings.appearance.title, st.message)
            return
        action, fn = None, None
        if st.kind == "mic_lost":
            action, fn = "Speakers", lambda: self.select_tab(0)
        elif st.kind == "low_disk":
            action, fn = "Open folder", lambda: self._open_folder(str(self.settings.sessions_path))
        elif st.kind in ("overflow", "processor_crash", "engine_error"):
            action, fn = "Details", lambda: self.command("show_rejected")
        elif st.kind == "cpu_fallback":
            self.cpu_badge.show()
        if st.kind in ("calibrated", "source_language"):
            return
        self.toasts.show(st.message, st.level, action, fn, timeout_ms=0 if st.level == "error" else 6000)

    def _on_metrics(self, m: Metrics):
        self.metrics = m
        if m.gpu_name:
            short = m.gpu_name.replace("NVIDIA GeForce ", "").replace(" Laptop GPU", " Laptop")
            vram = f"{m.vram_used_gb:.1f} GB" if m.vram_used_gb is not None else "—"
            self.gpu_chip.set(f"{short} · {vram}" if self.width() >= 1500 else vram,
                              tip=f"{m.gpu_name}\nVRAM in use: {vram}")
        else:
            self.gpu_chip.set("—")
        live = f"{m.live_latency_s:.1f} s" if m.live_latency_s is not None else "—"
        fin = f"{m.final_latency_s:.1f} s" if m.final_latency_s is not None else "—"
        self.lat_chip.set(f"Live {live} · Final {fin}", tip=f"Measured latency (median)\nLive preview: {live}\nFinal text: {fin}")
        self.cpu_badge.setVisible(m.device == "cpu")
        self.words_lbl.setText(f"{m.words:,} words".replace(",", " "))
        if m.saved_at:
            self.saved_btn.setText("Saved " + time.strftime("%H:%M:%S", time.localtime(m.saved_at)))
        c = m.counters or {}
        over = sum(v for k, v in c.items() if "overflow" in k)
        rej = sum(v for k, v in c.items() if k.startswith("rejected."))
        self.session_panel.counters.setText(f"Overflows {over} · Rejected {rej}")

    def _on_readiness(self, r: Readiness):
        self.readiness = r
        d = r.detail
        self.empty.set_readiness([("Inputs", r.microphone, d.get("microphone", "")),
                                  ("GPU", r.gpu, d.get("gpu", "")),
                                  ("Models", r.models, d.get("models", ""))])

    def _on_session_started(self, wall: float):
        self.canvas.view.model().session_start_wall = wall

    # ================================================================== commands
    def toggle_recording(self):
        if self.state in (LOADING, STOPPING, ERROR):
            return
        if self.state == TESTING:
            self.backend.test_inputs(False)
            return
        if self.state in (RECORDING, CALIBRATING):
            self.backend.stop()
        else:
            self._save_settings()
            self.backend.start()

    def command(self, name: str):
        if name == "swap":
            self.swap_languages()
        elif name == "open_folder":
            self.open_session_folder()
        elif name == "recalibrate":
            self.backend.recalibrate()
        elif name == "run_diagnostic":
            self.toasts.show("Running the diagnostic…", "info", timeout_ms=3000)
            self.backend.run_diagnostic()
        elif name == "show_rejected":
            self._show_rejected()
        elif name == "add_speaker":
            n = len(self.settings.speakers)
            prev = self.settings.speakers[-1]
            self.settings.speakers.append(config.SpeakerSettings(
                name=f"Speaker {n + 1}", source=prev.source, device=prev.device,
                channel=(prev.channel + 1) if prev.channel is not None else None))
            self._speakers_changed()
        elif name.startswith("remove_speaker:"):
            i = int(name.split(":")[1])
            if len(self.settings.speakers) > 1:
                del self.settings.speakers[i]
                self._speakers_changed()
        elif name == "refresh_inputs":
            self.devices = self.backend.input_devices()
            self.programs = self.backend.programs()
            for c in self.input_panel.cards:
                c.populate()
            self.input_panel._fill_outputs()
            self.toasts.show(f"{len(self.devices)} microphone(s), {len(self.programs)} program(s) found", "info",
                             timeout_ms=3000)
        elif name == "test_on":
            self.backend.test_inputs(True)
        elif name == "test_off":
            self.backend.test_inputs(False)
        elif name == "audience_toggle":
            self.toggle_audience()
        elif name == "audience_fullscreen":
            self.audience_fullscreen()
        elif name == "remote_new_key":
            import secrets
            self.settings.remote_key = secrets.token_urlsafe(12)
            self._save_t.start()
            if self.remote_server:
                self._set_remote(False)
                self._set_remote(True)
            self.toasts.show("New remote key: old phone links no longer work", "info", timeout_ms=3000)

    # ================================================================== remote control
    def _set_remote(self, on: bool):
        if self.remote_server:
            self.remote_server.stop()
            self.remote_server = None
            self._remote_t.stop()
        if not on:
            self.session_panel.show_remote([], None)
            return
        import secrets
        from src.remote.server import RemoteServer
        if not self.settings.remote_key:
            self.settings.remote_key = secrets.token_urlsafe(12)
            self._save_t.start()
        try:
            self.remote_server = RemoteServer(self.remote_bridge, self.settings.remote_port, self.settings.remote_key)
            self.remote_server.start()
        except OSError as e:
            log.error("remote control failed: %s", e)
            self.remote_server = None
            self.session_panel.show_remote([], f"port {self.settings.remote_port} unavailable ({e.strerror or e})")
            return
        self._publish_remote_state()
        self._remote_t.start()
        self.session_panel.show_remote(self.remote_server.urls(), None)

    def _publish_remote_state(self):
        """GUI thread: build a plain snapshot for the phone page (handlers only read it)."""
        if not self.remote_server:
            return
        s = self.settings
        rows = self.canvas.view.model().rows[-4:]
        live = [ev for ev in self.canvas.live.lines.values() if ev.words]
        label = self.status_lbl.text()
        self.remote_server.state = {
            "state": self.state, "state_label": label,
            "elapsed_s": int(time.time() - self.rec_started) if self.rec_started else None,
            "brand": s.appearance.brand, "title": s.appearance.title,
            "source": s.language.source_language, "target": s.language.target_language,
            "langs": [{"code": l.code, "name": l.native_name} for l in languages.all_languages()],
            "targets": [{"code": None, "name": "Off"}] + [{"code": c, "name": languages.get(c).native_name}
                                                       for c in languages.target_options(s.language.source_language)],
            "speakers": [{"name": sp.name, "color": theme().speaker(i).name(),
                          "level": round(self.meters[i]._db, 1) if i < len(self.meters) else -120}
                         for i, sp in enumerate(s.speakers)],
            "lines": [{"speaker": r.ev.speaker, "color": theme().speaker(r.ev.mic_id).name(),
                       "text": r.ev.source_text, "translation": r.ev.translated_text} for r in rows],
            "live": [{"speaker": ev.speaker, "color": theme().speaker(ev.mic_id).name(),
                      "text": "".join(w.text for w in ev.words).strip()[-160:]} for ev in live],
            "words": self.metrics.words, "caption_px": s.appearance.caption_px,
            "audience_open": bool(self.audience_window and self.audience_window.isVisible()),
            # the phone page takes the app's look and offers the same audience / theme choices
            "palette": {k: theme().hex(k) for k in self.REMOTE_PALETTE},
            "dark": theme().resolved == "dark",
            "themes": [{"key": k, "name": k.capitalize() if k != "forum12" else "Forum12",
                        "bg": tokens.palette(k, s.appearance.accent, s.appearance.custom_base)["bg"],
                        "accent": tokens.palette(k, s.appearance.accent, s.appearance.custom_base)["accent"],
                        "glow": tokens.palette(k, s.appearance.accent, s.appearance.custom_base)["glow-b"]}
                       for k in config.THEMES],
            "settings": {"theme": s.appearance.theme, "orientation": s.display.orientation,
                         "shows": s.display.shows, "layout": s.display.layout, "names": s.display.speaker_names,
                         "style": s.display.style, "crosstalk": s.audio.crosstalk,
                         "crosstalk_strength": s.audio.crosstalk_strength,
                         "amplify": s.audio.amplify, "amplify_volume": s.audio.amplify_volume},
            # per speaker: is the crosstalk gate holding this mic down right now (phone + tuning)
            "suppressed": self._suppressed_now(),
            # session preparation from the phone: title, new session, speakers (inputs only while not listening)
            "session_title": s.session_title,
            "can_edit_inputs": self.state in (READY, ERROR),
            "listening": self.state in (RECORDING, CALIBRATING, STOPPING),
            "max_speakers": config.MAX_SPEAKERS,
            "speaker_setup": [{"name": sp.name, "color": sp.color, "language": sp.language, "target": sp.target,
                               "input": self._input_key(sp), "channel": sp.channel,
                               "resolved": self._speaker_resolved(i)} for i, sp in enumerate(s.speakers)],
            "inputs": self._remote_inputs(),
            "speaker_langs": [{"code": "", "name": "Default"}, {"code": config.LANG_AUTO, "name": "Auto-detect"}] +
                             [{"code": l.code, "name": l.native_name} for l in languages.all_languages()],
            "speaker_targets": [{"code": config.TARGET_AUTO, "name": "Auto"}, {"code": None, "name": "Off"}] +
                               [{"code": l.code, "name": l.native_name} for l in languages.all_languages()],
            "colors": [{"key": k, "hex": tokens.speaker_hex(k, 0, theme().resolved)}
                       for k in tokens.DEFAULT_SPEAKER_ORDER],
        }

    # ------------------------------------------------------------------ remote: session + speakers
    @staticmethod
    def _input_key(sp) -> str:
        if sp.source == "system":
            return "system"
        if sp.source == "app":
            return f"app:{sp.app_exe or ''}"
        return f"mic:{sp.device or ''}"

    def _remote_inputs(self) -> list[dict]:
        """The same choices as the Source dropdown on a speaker card."""
        out = [{"key": f"mic:{d['name']}", "name": f"{d['name']} ({d['channels']} ch)", "channels": d["channels"]}
               for d in self.devices]
        default_ch = next((d["channels"] for d in self.devices if d.get("default")), 2)
        out.append({"key": "mic:", "name": "System default microphone", "channels": default_ch})
        out.append({"key": "system", "name": "System audio (everything except this app)", "channels": 0})
        out += [{"key": f"app:{p['exe']}", "name": f"{p['exe']} · {p['title'][:40]}", "channels": 0}
                for p in self.programs]
        for sp in self.settings.speakers:              # keep a configured but missing input selectable
            k = self._input_key(sp)
            if not any(o["key"] == k for o in out):
                out.append({"key": k, "name": k.split(":", 1)[-1] + " (not available)", "channels": 0})
        return out

    def _speaker_resolved(self, i: int) -> str:
        from src.gui.backend import language_note
        return language_note(self.settings, i)

    def new_session(self, title: str | None = None) -> bool:
        """Prepare the next session: optional new title, empty transcript and audience screen. The session
        folder itself is created at Start (as always). Not possible while listening."""
        if self.state in (RECORDING, CALIBRATING, STOPPING):
            self.toasts.show("Stop listening before starting a new session", "warning", timeout_ms=3000)
            return False
        if title is not None:
            self.set_session_title(title)
        self.canvas.view.model().clear()
        self.canvas.live.lines.clear()
        self.audience_model.clear()
        self.words_lbl.setText("0 words")
        self.saved_btn.setText("Not saved yet")
        self._update_empty()
        name = self.settings.session_title or "untitled"
        self.toasts.show(f"New session ready: {name}. It is saved from the moment you start listening.",
                         "success", timeout_ms=4000)
        return True

    def set_session_title(self, title: str):
        title = " ".join(str(title).split())[:80]
        self.apply_setting("session_title", title)
        self.session_panel.title_edit.setText(title)

    def _remote_speaker(self, cmd: dict):
        """Edit one speaker from the phone with the same rules as the card on the PC."""
        s = self.settings
        try:
            i = int(cmd.get("index"))
        except (TypeError, ValueError):
            return
        if not 0 <= i < len(s.speakers):
            return
        f, v = cmd.get("field"), cmd.get("value")
        codes = {l.code for l in languages.all_languages()}
        editable = self.state in (READY, ERROR)
        if f == "name" and isinstance(v, str) and v.strip():
            self.apply_setting(f"speakers.{i}.name", " ".join(v.split())[:40])
        elif f == "language" and v in codes | {"", config.LANG_AUTO}:
            self.apply_setting(f"speakers.{i}.language", v)
        elif f == "target" and (v in codes or v in (None, config.TARGET_AUTO)):
            self.apply_setting(f"speakers.{i}.target", v)
        elif f == "color" and (v == "" or v in config.SPEAKER_COLOR_PRESETS or config.is_hex(v)):
            self.apply_setting(f"speakers.{i}.color", v)
        elif f == "input" and editable and isinstance(v, str) and any(o["key"] == v for o in self._remote_inputs()):
            kind, _, ident = v.partition(":")
            self.apply_setting(f"speakers.{i}.source", kind)
            if kind == "mic":
                self.apply_setting(f"speakers.{i}.device", ident or None)
            elif kind == "app":
                self.apply_setting(f"speakers.{i}.app_exe", ident)
                pr = next((p for p in self.programs if p["exe"] == ident), None)
                if pr:
                    s.speakers[i].app_title = pr["title"]
        elif f == "channel" and editable and (v is None or (isinstance(v, int) and 0 <= v < 64)):
            self.apply_setting(f"speakers.{i}.channel", v)
        else:
            return
        self.input_panel.rebuild()                     # the PC cards show the change at once
        self.input_panel.set_editable(editable)

    REMOTE_PALETTE = ("bg", "surface", "elevated", "border", "border-strong", "text", "text-2", "text-muted",
                      "accent", "accent-fg", "accent-text", "glow-a", "glow-b", "success", "warning")
    # what the phone may change, with every allowed value (anything else is ignored)
    REMOTE_SETTINGS = {
        "theme": ("appearance.theme", config.THEMES),
        "orientation": ("display.orientation", ("portrait", "landscape")),
        "shows": ("display.shows", ("translation_original", "translation", "original")),
        "layout": ("display.layout", ("flow", "shared", "side_by_side")),
        "names": ("display.speaker_names", (True, False)),
        "style": ("display.style", config.AUDIENCE_STYLES),
        "crosstalk": ("audio.crosstalk", (True, False)),
        "crosstalk_strength": ("audio.crosstalk_strength", tuple(range(1, 11))),
        "amplify": ("audio.amplify", (True, False)),
        "amplify_volume": ("audio.amplify_volume", tuple(range(0, 401, 10))),
    }

    def remote_command(self, cmd: dict):
        """Commands from the phone page, delivered on the GUI thread."""
        c = cmd.get("cmd")
        if c == "start" and self.state == READY:
            self.toggle_recording()
        elif c == "stop" and self.state in (RECORDING, CALIBRATING):
            self.toggle_recording()
        elif c == "swap":
            self.swap_languages()
        elif c == "set_source" and cmd.get("value") in {l.code for l in languages.all_languages()}:
            self.apply_setting("language.source_language", cmd["value"])
        elif c == "set_target":
            v = cmd.get("value") or None
            if v is None or v in languages.target_options(self.settings.language.source_language):
                self.apply_setting("language.target_language", v)
        elif c == "clear":
            self.audience_model.clear()
        elif c == "audience_toggle":
            self.toggle_audience()
        elif c == "audience_fullscreen":
            self.audience_fullscreen()
        elif c == "text_size":
            try:
                delta = int(cmd.get("delta", 0))
            except (TypeError, ValueError):
                return
            lo, hi = config.CAPTION_PX_RANGE
            px = max(lo, min(hi, self.settings.appearance.caption_px + delta))
            self.apply_setting("appearance.caption_px", px)
            self.audience_panel.sync()
        elif c == "session_title" and isinstance(cmd.get("value"), str):
            self.set_session_title(cmd["value"])
        elif c == "new_session":
            t = cmd.get("title")
            self.new_session(t if isinstance(t, str) else None)
        elif c == "speaker":
            self._remote_speaker(cmd)
        elif c == "speaker_add" and self.state in (READY, ERROR) and len(self.settings.speakers) < config.MAX_SPEAKERS:
            self.command("add_speaker")
        elif c == "speaker_remove" and self.state in (READY, ERROR):
            try:
                i = int(cmd.get("index"))
            except (TypeError, ValueError):
                return
            if 0 <= i < len(self.settings.speakers):
                self.command(f"remove_speaker:{i}")
        elif c == "set":
            spec = self.REMOTE_SETTINGS.get(cmd.get("key"))
            v = cmd.get("value")
            if spec is not None and any(v == a and type(v) is type(a) for a in spec[1]):
                self.apply_setting(spec[0], v)
                self.audience_panel.sync()
                self.appearance_panel.sync()
                self.input_panel.sync_crosstalk()
                self.input_panel.sync_amplify()
        self._publish_remote_state()

    def _sync_speaker_colors(self):
        theme().speaker_colors = {i: sp.color for i, sp in enumerate(self.settings.speakers)}

    def _speakers_changed(self):
        self._sync_speaker_colors()
        theme().changed.emit()
        self.input_panel.rebuild()
        self._rebuild_meters()
        self.backend.apply_languages()
        self._save_t.start()

    def swap_languages(self):
        lang = self.settings.language
        if lang.target_language is None:
            self.toasts.show("Choose a translation language first", "info")
            return
        src, tgt = lang.source_language, lang.target_language
        lang.source_language, lang.target_language = tgt, src
        self._languages_changed()
        self.toasts.show(f"Now listening for {languages.get(tgt).native_name}, translating to "
                         f"{languages.get(src).native_name}", "info")

    def _languages_changed(self):
        self.backend.apply_languages()
        self._refresh_languages()
        self._save_t.start()

    def _refresh_languages(self):
        s = self.settings
        bil = any(s.speaker_target(i) for i in range(len(s.speakers)))
        self.canvas.set_bilingual(bil)
        self.preview_view.translating = bil
        if self.audience_window:
            self.audience_window.view.translating = bil
        self.input_panel.sync()             # languages + every card's "speaks → translated to" line

    def toggle_audience(self):
        if self.audience_window and self.audience_window.isVisible():
            self.audience_window.close()
            return
        if self.audience_window is None:
            self.audience_window = AudienceWindow(self.audience_model, self.settings.display, self.settings.appearance,
                                                  self.settings.ui)
            self.audience_window.closed.connect(self._audience_closed)
        self.audience_window.view.app_title = self.settings.appearance.title
        self.audience_window.view.translating = self.preview_view.translating
        self.audience_window.show()
        self.audience_btn.setText("Close audience")
        self.audience_panel.open_btn.setText("Close audience window")

    def _audience_closed(self):
        self.audience_btn.setText("Open audience  ↗")
        self.audience_panel.open_btn.setText("Open audience window")
        self._save_t.start()

    def audience_fullscreen(self):
        if not (self.audience_window and self.audience_window.isVisible()):
            self.toggle_audience()
        if self.fullscreen_captions:
            self.audience_window.toggle_fullscreen()

    def escape(self):
        if self.audience_window and self.audience_window.isFullScreen():
            self.audience_window.leave_fullscreen()
        elif self.toasts.toasts:
            self.toasts.toasts[-1].dismiss()

    def copy_transcript(self):
        QGuiApplication.clipboard().setText(self.canvas.view.model().all_text())
        self.toasts.show("Transcript copied", "success", timeout_ms=2500)

    def save_as(self, path: str | None = None):
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Save transcript as", "transcript.txt",
                                                  "Text (*.txt);;JSON (*.json)")
        if not path:
            return
        model = self.canvas.view.model()
        if path.lower().endswith(".json"):
            Path(path).write_text(json.dumps([r.ev.to_dict() for r in model.rows], ensure_ascii=False, indent=2),
                                  encoding="utf-8")
        else:
            Path(path).write_text(model.all_text(), encoding="utf-8")
        self.toasts.show(f"Saved {Path(path).name}", "success", timeout_ms=3000)

    def open_session_folder(self):
        folder = self.metrics.session_folder or str(self.settings.sessions_path)
        self._open_folder(folder)

    def open_sessions_root(self):
        from src.gui.views.sessions_dialog import SessionsDialog
        self._sessions_dialog = SessionsDialog(self.settings.sessions_path, self)
        self._sessions_dialog.show()

    def _open_folder(self, folder):
        if os.path.isdir(folder):
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.toasts.show("No session folder yet. It is created when you start listening.", "info")

    def _show_rejected(self):
        rows = self.backend.rejected_entries()
        lines = [f"{r['time']}  [{r['stage']}/{r['reason']}]  {r['audio_s']:.1f} s  {r['text']!r}" for r in rows[-500:]]
        self._text_dialog("Rejected segments", "\n".join(lines) or
                          "Nothing rejected in this session yet. Everything the quality gate filters out is listed "
                          "here and in rejected_segments.jsonl, never in the transcript.")

    def _show_diagnostic(self, text: str):
        self._text_dialog("Diagnostic", text)

    def _text_dialog(self, title, text):
        d = QDialog(self)
        d.setWindowTitle(title)
        d.resize(820, 560)
        v = QVBoxLayout(d)
        t = QPlainTextEdit(text)
        t.setReadOnly(True)
        v.addWidget(t)
        b = QPushButton("Close")
        b.setProperty("kind", "outline")
        b.clicked.connect(d.accept)
        v.addWidget(b, 0, Qt.AlignmentFlag.AlignRight)
        d.show()
        self._dialog = d

    # ================================================================== settings
    def apply_setting(self, path: str, value):
        parts = path.split(".")
        obj = self.settings
        for p in parts[:-1]:
            if isinstance(obj, list):
                obj = obj[int(p)]
            elif isinstance(obj, dict):
                obj = obj[p]
            else:
                obj = getattr(obj, p)
        if isinstance(obj, dict):
            obj[parts[-1]] = value
        else:
            setattr(obj, parts[-1], value)
        lang = self.settings.language
        if path == "language.source_language":
            if lang.target_language == value:
                lang.target_language = None
            self._languages_changed()
            self.toasts.show(f"Now listening for {languages.get(value).native_name}", "info")
        elif path == "language.target_language":
            self._languages_changed()
            self.toasts.show(f"Translating to {languages.get(value).native_name}" if value else "Translation off", "info")
        elif path.startswith("speakers.") and parts[-1] in ("language", "target"):
            sp = self.settings.speakers[int(parts[1])]
            if parts[-1] == "language" and value == config.LANG_AUTO and sp.target not in (config.TARGET_AUTO, None):
                # Auto-detect means "into the other language": a fixed direction left on the card would block
                # one side (German -> English but never English -> German)
                sp.target = config.TARGET_AUTO
                card = self.input_panel.cards[int(parts[1])] if int(parts[1]) < len(self.input_panel.cards) else None
                if card is not None:
                    card.target.blockSignals(True)
                    card.target.setCurrentIndex(max(0, card.target.findData(config.TARGET_AUTO)))
                    card.target.blockSignals(False)
            self._languages_changed()
        elif path.startswith("speakers.") and parts[-1] == "color":
            self._sync_speaker_colors()
            theme().changed.emit()          # transcript, audience, live line and cards repaint at once
        elif path.startswith("speakers.") and parts[-1] == "name":
            self.backend.rename_speaker(int(parts[1]), value)
            self._rebuild_meters()
        elif path.startswith("appearance."):
            self._appearance_changed(parts[-1])
        elif path.startswith("display."):
            if parts[-1] == "orientation":
                self.preview.relayout()
                if self.audience_window:
                    self.audience_window.apply_orientation()
            self._audience_views_update()
        elif path == "remote_enabled":
            self._set_remote(bool(value))
        elif path in ("audio.crosstalk", "audio.crosstalk_strength"):
            self._apply_crosstalk()                 # live: the gate reads it on the next 20 ms block
        elif path.startswith("audio.amplify"):
            self._apply_amplify()
        elif path == "audio.save_raw_audio":
            self._update_privacy()
            self.toasts.show("Audio recording " + ("on: one WAV per speaker in audio/" if value else "off"), "info",
                             timeout_ms=3000)
        self._save_t.start()

    def _suppressed_now(self) -> list[bool]:
        """Per speaker: True while the crosstalk gate lowers that mic (another speaker is talking)."""
        out = []
        streams = getattr(self.backend, "source_factory", None)
        for i, sp in enumerate(self.settings.speakers):
            hit = False
            for st in (getattr(streams, "streams", {}) or {}).values():
                g = getattr(st, "gate", None)
                if g is not None and sp.source == "mic" and st.device_name == sp.device and sp.channel in g.suppressed:
                    hit = g.suppressed[sp.channel]
            out.append(hit)
        return out

    def _apply_amplify(self, initial: bool = False):
        """Mic amplification: (re)open the output when switched on or when the output device changes."""
        from src.audio.monitor import MONITOR
        a = self.settings.audio
        MONITOR.configure(a.amplify, a.amplify_device, a.amplify_volume, a.amplify_only_active)
        if a.amplify and MONITOR.error and not initial:
            self.toasts.show(f"Mic amplification: the output could not be opened ({MONITOR.error})", "error")
        elif a.amplify and not initial and MONITOR.running:
            self.toasts.show(f"Mics are amplified through {a.amplify_device or 'the default output'} "
                             "while listening or testing inputs", "info", timeout_ms=3500)
        if hasattr(self, "input_panel"):
            self.input_panel.sync_amplify()

    def _apply_crosstalk(self):
        from src.audio.sources import set_crosstalk
        a = self.settings.audio
        set_crosstalk(a.crosstalk, a.crosstalk_strength)

    def _update_privacy(self):
        self.privacy_lbl.setText("Local speech recognition and translation · " +
                                 ("raw audio is saved" if self.settings.audio.save_raw_audio else "audio is not saved"))

    # appearance keys that need the full theme rebuild (style sheet regenerated); everything else - sizes,
    # light, motion, names - is applied directly to the views that use it, so sliders stay smooth
    THEME_KEYS = ("theme", "accent", "custom_base", "ui_font", "caption_font")

    def _audience_views_update(self):
        self.preview_view.update()
        if self.audience_window:
            self.audience_window.view.update()

    def _appearance_changed(self, key: str):
        a, t = self.settings.appearance, theme()
        if key in self.THEME_KEYS:
            self._apply_appearance()
            return
        if key == "transcript_px":
            t.transcript_px = a.transcript_px
            self.canvas.view.model().invalidate_layout()
            self.canvas.live._relayout()
        elif key == "low_conf_underline":
            t.low_conf_underline = a.low_conf_underline
            self.canvas.view.model().invalidate_layout()
        elif key == "reduce_motion":
            t.reduce_motion = a.reduce_motion
            t.changed.emit()
        elif key in ("brand", "title"):
            self.brand.setText(a.brand)
            self.app_title.setText(a.title)
            self.setWindowTitle(a.title)
            self.preview_view.app_title = a.title
            if self.audience_window:
                self.audience_window.view.app_title = a.title
        else:                                   # caption_px, glow, glow_motion: audience surfaces only
            t.caption_px, t.glow = a.caption_px, a.glow
        self._audience_views_update()

    def _apply_appearance(self):
        a = self.settings.appearance
        t = theme()
        t.reduce_motion = a.reduce_motion
        t.transcript_px = a.transcript_px
        t.caption_px = a.caption_px
        t.low_conf_underline = a.low_conf_underline
        t.glow = a.glow
        t.set_fonts(a.ui_font, a.caption_font)
        t.apply(a.theme, a.accent, a.custom_base)   # regenerates QSS + notifies custom-painted widgets (live)
        self.setWindowTitle(a.title)

    def _save_settings(self):
        if self.settings_path is None:
            return
        try:
            config.save(self.settings, self.settings_path)
        except Exception as e:
            log.error("settings not saved: %s", e)
            self.toasts.show(f"Settings could not be saved: {e}", "error")

    # ================================================================== window
    def _restore_geometry(self):
        geo = self.settings.ui.get("geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromHex(geo.encode()))
        else:
            self.resize(1440, 900)

    def closeEvent(self, e):
        self.settings.ui["geometry"] = bytes(self.saveGeometry().toHex()).decode()
        if self.audience_window:
            self.audience_window.close()
        if self.remote_server:
            self.remote_server.stop()
            self.remote_server = None
        self._save_settings()
        from src.audio.monitor import MONITOR
        MONITOR.configure(False, None, 0)        # release the output device
        self.backend.shutdown()
        super().closeEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        set_dark_title_bar(self, theme().resolved == "dark")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.toasts.layout()
        self._on_metrics(self.metrics)
