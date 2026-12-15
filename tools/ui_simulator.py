"""Scripted simulator backend for `python app.py --ui-demo`: drives the real UI without the engine.

Uses the same Backend interface as the engine (speakers from the shared Settings). Emits loading steps,
calibration, word-by-word provisional text, canonical segments, translation pending -> ok / failed, levels,
warnings. GPU / latency values shown are MEASURED values from the Phase 1 soak on the development laptop.
"""
from __future__ import annotations

import itertools
import math
import random
import time

from PySide6.QtCore import QTimer

from src import languages
from src.core.events import (CANONICAL, PROVISIONAL, TR_DISABLED, TR_FAILED, TR_OK, TR_PENDING, StatusEvent,
                             TranscriptEvent, Word)
from src.gui.backend import CALIBRATING, LOADING, READY, RECORDING, TESTING, Backend, Metrics, Readiness

SIM_GPU = "NVIDIA GeForce RTX 3070 Ti Laptop GPU"
SIM_VRAM_GB = 6.4
SIM_LIVE_S = 0.6
SIM_FINAL_S = 2.5

# mic index, {lang: text}. Translation = the other language's text.
SCRIPT = [
    (0, {"de": "Wir beginnen heute mit der Untersuchung des Raumes.",
         "en": "We are starting the examination of the room today."}),
    (0, {"de": "Die Messung dauert ungefähr zehn Minuten, danach besprechen wir gemeinsam die Ergebnisse.",
         "en": "The measurement takes about ten minutes, and afterwards we will discuss the results together."}),
    (1, {"en": "Sounds good. Can you check the temperature near the windows first?",
         "de": "Klingt gut. Kannst du zuerst die Temperatur an den Fenstern prüfen?"}),
    (0, {"de": "Ja, die Sensoren sind schon angebracht und laufen seit heute Morgen.",
         "en": "Yes, the sensors are already mounted and have been running since this morning."}),
    (1, {"en": "Great. Let's compare it with last week's data before we decide anything.",
         "de": "Super. Lass uns das mit den Daten der letzten Woche vergleichen, bevor wir etwas entscheiden."}),
    (0, {"de": "Obwohl die Sonne am Nachmittag direkt auf die Fenster scheint, bleibt die Temperatur erstaunlich stabil.",
         "en": "Although the afternoon sun shines directly onto the windows, the temperature stays remarkably stable."}),
    (0, {"de": "Wir vermuten, dass die Steinwände die Wärme speichern und nachts langsam wieder abgeben.",
         "en": "We suspect that the stone walls store the heat and slowly release it at night."}),
]

DEVICES = [{"name": "DJI Mic 3 Receiver", "channels": 4, "rate": 48000, "default": False},
           {"name": "Microphone Array (Intel Smart Sound)", "channels": 2, "rate": 48000, "default": True}]
PROGRAMS = [{"pid": 4120, "exe": "chrome.exe", "title": "Keynote livestream - YouTube - Google Chrome"},
            {"pid": 7712, "exe": "Teams.exe", "title": "Weekly sync | Microsoft Teams"},
            {"pid": 9020, "exe": "vlc.exe", "title": "interview_take3.mp4 - VLC media player"}]

_ids = itertools.count(1)


def make_event(mic: int, speaker: str, src: str, text: str, start: float, tgt: str | None,
               stage: str = CANONICAL, stable: int = 0, translated: str | None = None, status: str | None = None,
               eid: str | None = None, rev: int = 0, low_conf: tuple[int, ...] = ()) -> TranscriptEvent:
    toks = text.split()
    words, t = [], start
    for i, w in enumerate(toks):
        d = 0.12 + 0.045 * len(w)
        words.append(Word(" " + w, round(t, 3), round(t + d, 3), 0.42 if i in low_conf else 0.97))
        t += d + 0.06
    if status is None:
        status = (TR_PENDING if tgt else TR_DISABLED) if stage == CANONICAL else TR_DISABLED
    return TranscriptEvent(
        id=eid or (f"sim-live-{mic}" if stage == PROVISIONAL else f"sim-{next(_ids):05d}"), session_id="sim",
        start=round(start, 3), end=round(t, 3), wall_time=time.time(), speaker=speaker, mic_id=mic,
        source_language=src, source_text=text, target_language=tgt if stage == CANONICAL else None,
        translated_text=translated, translation_status=status, stage=stage, is_final=stage == CANONICAL,
        confidence=0.95 if stage == CANONICAL else None, words=tuple(words), stable_words=stable, revision=rev)


class SimBackend(Backend):
    def __init__(self, settings=None, speed: float = 1.0, fail_every: int = 5):
        super().__init__(settings)
        self.speed = speed
        self.fail_every = fail_every
        self._timers: list[QTimer] = []
        self._line = 0
        self._stream_t = 0.0
        self._speaking: int | None = None
        self._recording = False
        self._words = 0
        self._events: dict[str, TranscriptEvent] = {}
        self._lvl = QTimer(self, interval=50)
        self._lvl.timeout.connect(self._levels)

    def _after(self, ms: float, fn):
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(fn)
        t.start(int(ms / self.speed))
        self._timers = [x for x in self._timers if x.isActive()] + [t]

    def _metrics(self, saved=False):
        self.metrics.emit(Metrics(SIM_GPU, SIM_VRAM_GB, "cuda", SIM_LIVE_S if self._recording else None,
                                  SIM_FINAL_S if self._words else None, time.time() if saved else None,
                                  self._words, None, {}))

    def _levels(self):
        out = {}
        for i in range(len(self.settings.speakers)):
            if self._speaking == i:
                rms = -24 + 8 * math.sin(time.time() * 9 + i) + random.uniform(-4, 4)
            else:
                rms = -62 + random.uniform(-3, 3)
            out[i] = (rms, rms + 6)
        self.levels.emit(out)

    def input_devices(self):
        return list(DEVICES)

    def programs(self):
        return list(PROGRAMS)

    def startup(self):
        steps = ["Checking GPU…", "Loading live model…", "Loading accurate model…", "Loading translator…",
                 "Checking inputs…"]
        self.state_changed.emit(LOADING)
        for i, s in enumerate(steps):
            self._after(450 * i + 200, lambda s=s, i=i: self.loading_step.emit(s, i, len(steps)))
        self._after(450 * len(steps) + 300, self._ready)

    def _ready(self):
        self.mics_changed.emit(self.mic_infos())
        self.readiness.emit(Readiness(True, True, True, {
            "microphone": f"{len(self.settings.speakers)} speaker(s) · DJI Mic 3 Receiver",
            "gpu": "RTX 3070 Ti Laptop · CUDA float16", "models": "large-v3-turbo · large-v3 · Opus-MT"}))
        self._metrics()
        self.state_changed.emit(READY)

    def start(self):
        self._recording = True
        self.session_started.emit(time.time())
        self.state_changed.emit(CALIBRATING)
        self._lvl.start()
        self._after(2000, self._go)

    def _go(self):
        if not self._recording:
            return
        self.state_changed.emit(RECORDING)
        self._metrics()
        self._after(1200, self._next_line)

    def stop(self):
        self._recording = False
        self._speaking = None
        for t in self._timers:
            t.stop()
        self._timers.clear()
        self._lvl.stop()
        self.levels.emit({i: (-120.0, -120.0) for i in range(len(self.settings.speakers))})
        self.state_changed.emit(READY)
        self._metrics(saved=True)

    def shutdown(self):
        if self._recording:
            self.stop()

    def apply_languages(self):
        self.mics_changed.emit(self.mic_infos())

    def rename_speaker(self, mic_id, name):
        self.mics_changed.emit(self.mic_infos())

    def retry_translation(self, event_id):
        ev = self._events.get(event_id)
        if ev is None:
            return
        pend = ev.evolve(translation_status=TR_PENDING)
        self._events[event_id] = pend
        self.transcript.emit(pend)
        self._after(900, lambda: self._translated(pend, fail=False))

    def recalibrate(self):
        self.status.emit(StatusEvent("calibrating", "Measuring room noise… stay quiet for two seconds", "info"))

    def test_inputs(self, on):
        if on:
            self._lvl.start()
            self.state_changed.emit(TESTING)
        else:
            self._lvl.stop()
            self.state_changed.emit(READY)

    def run_diagnostic(self):
        self.diagnostic_done.emit("Simulator: no engine is running. Use start.bat --diagnostic or the real app.")

    # ------------------------------------------------------------------ script
    def _next_line(self):
        if not self._recording:
            return
        s = self.settings
        mic_id, texts = SCRIPT[self._line % len(SCRIPT)]
        mic_id = mic_id if mic_id < len(s.speakers) else 0
        self._line += 1
        speaker = s.speakers[mic_id].name
        src = s.speaker_language(mic_id)
        if src not in texts:
            src = next(iter(texts))
        tgt = s.speaker_target(mic_id)
        tgt = tgt if tgt in texts and tgt != src else None
        text = texts[src]
        words = text.split()
        start = self._stream_t
        self._speaking = mic_id
        for n in range(1, len(words) + 1):
            self._after(230 * n, lambda n=n: self._recording and self.transcript.emit(make_event(
                mic_id, speaker, src, " ".join(words[:n]), start, None, PROVISIONAL, stable=max(0, n - 2))))
        end_ms = 230 * len(words)
        self._stream_t += end_ms / 1000 + 1.6
        fail = self.fail_every and self._line % self.fail_every == 0

        def finalize():
            if not self._recording:
                return
            self._speaking = None
            ev = make_event(mic_id, speaker, src, text, start, tgt)
            self._events[ev.id] = ev
            self._words += len(words)
            self.transcript.emit(ev)
            self._metrics(saved=True)
            if tgt:
                self._after(random.uniform(400, 1100), lambda: self._translated(ev, fail, texts.get(tgt)))
        self._after(end_ms + 600, finalize)
        self._after(end_ms + 1600, self._next_line)

    def _translated(self, ev, fail, text=None):
        if text is None:
            for _, texts in SCRIPT:
                if texts.get(ev.source_language) == ev.source_text:
                    text = texts.get(ev.target_language)
        new = ev.evolve(translation_status=TR_FAILED) if fail or not text else \
            ev.evolve(translation_status=TR_OK, translated_text=text)
        self._events[ev.id] = new
        self.transcript.emit(new)
        self._metrics(saved=True)

    def demo_warnings(self):
        self.status.emit(StatusEvent("mic_lost", "Microphone disconnected: DJI Mic 3 Receiver", "warning"))
        self.status.emit(StatusEvent("low_disk", "Low disk space: 1.8 GB left for sessions", "warning"))
