"""Pipeline assembly:

Mic(s)/File -> [proc thread: resample -> noise gate -> VAD -> segmenter]
            -> Tier 1 (provisional, own thread)  -> EventBus
            -> Tier 2 queue -> [tier2 thread: decode -> quality gate -> reconcile -> finalizer] -> EventBus
EventBus -> translation worker (own thread) -> EventBus
EventBus -> session writer (own thread)
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from src import languages, paths
from src.engine import langdetect
from src.audio.capture import FileSource, MicCapture
from src.audio.noise_gate import NoiseGate, frame_db
from src.audio.processor import AudioProcessor
from src.core.context import EngineContext, MicState
from src.core.events import EventBus, StatusEvent
from src.core.session import Session
from src.core.stats import Stats
from src.core.translation_worker import TranslationWorker
from src.core.writer import SessionWriter
from src.diagnostics.rejected_log import RejectedLog
from src.engine.quality_gate import GateConfig, QualityGate
from src.engine.segmenter import FRAME, Segmenter, SegmenterConfig
from src.engine.tier1 import Tier1Worker
from src.engine.tier2 import Tier2Worker
from src.engine.whisper import load_whisper

log = logging.getLogger(__name__)


class Models:
    """Both Whisper tiers, loaded once per process (switching language needs no reload)."""

    def __init__(self, live=None, canonical=None):
        self.live = live
        self.canonical = canonical
        self.translation_cache: dict = {}

    @classmethod
    def load(cls, tier1: bool = True, progress=None) -> "Models":
        def say(msg):
            log.info(msg)
            if progress:
                progress(msg)
        live = None
        if tier1:
            say("Loading live model…")
            live = load_whisper(paths.WHISPER_LIVE)
        say("Loading accurate model…")
        canonical = load_whisper(paths.WHISPER_CANONICAL)
        return cls(live, canonical)


@dataclass
class MicSpec:
    mic_id: int
    source: object                      # MicCapture | FileSource
    speaker: str
    language: str
    target: str | None = None
    calibrate_s: float = 0.0            # live: measure room noise for N s at start
    floor_db: float | None = None       # file: precomputed noise floor
    pair: tuple | None = None           # session (spoken, target): used when language/target is 'auto'


def file_noise_floor(audio: np.ndarray, seconds: float = 60.0, percentile: float = 10.0) -> float:
    a = audio[: int(seconds * 16000)]
    n = len(a) // FRAME
    if n == 0:
        return -70.0
    dbs = [frame_db(a[i * FRAME:(i + 1) * FRAME]) for i in range(n)]
    return float(np.percentile(dbs, percentile))


class Pipeline:
    def __init__(self, models: Models, mics: list[MicSpec], *, session_root: Path | None = None,
                 save: bool = True, save_raw_audio: bool = False, enable_tier1: bool = True,
                 seg_cfg: SegmenterConfig | None = None, gate_cfg: GateConfig | None = None,
                 gate_margin_db: float = 6.0, engine_prefs: dict | None = None, bus: EventBus | None = None,
                 translation_engine_factory=None, session_title: str = "", session_info: dict | None = None):
        for m in mics:
            if m.language != langdetect.AUTO:   # 'auto' is detected per utterance among the registry languages
                languages.get(m.language)        # validate against registry
            if m.target and m.target != langdetect.AUTO:
                languages.get(m.target)
        self.models = models
        self.bus = bus or EventBus()
        self.stats = Stats()
        info = dict(session_info or {})
        info.setdefault("speakers", [{"mic_id": m.mic_id, "name": m.speaker, "language": m.language,
                                      "target": m.target} for m in mics])
        info.setdefault("models", {"live": paths.WHISPER_LIVE if models.live else None,
                                   "canonical": paths.WHISPER_CANONICAL})
        self.session = Session(session_root or paths.SESSIONS, self.stats, save_raw_audio, session_title,
                               info) if save else None
        self.rejected = self.session.rejected if self.session else RejectedLog(None, self.stats)
        self.gate = QualityGate(gate_cfg, self.rejected)
        session_id = self.session.id if self.session else time.strftime("mem-%H%M%S")
        self.mic_states = {m.mic_id: MicState(m.mic_id, m.speaker, m.language, m.target) for m in mics}
        for m in mics:
            self._setup_auto(self.mic_states[m.mic_id], m.pair)
        self.ctx = EngineContext(session_id, self.mic_states, self.stats, self.bus, self.gate)
        self.writer = SessionWriter(self.session.folder, self.bus, self.stats) if self.session else None
        self.translator = TranslationWorker(self.bus, self.stats, self.gate, engine_prefs,
                                            engine_factory=translation_engine_factory,
                                            engine_cache=models.translation_cache)
        self.tier1 = Tier1Worker(models.live, self.ctx) if (enable_tier1 and models.live is not None) else None
        self.tier2 = Tier2Worker(models.canonical, self.ctx, self.rejected)
        self.mics = mics
        self.processors: list[AudioProcessor] = []
        seg_cfg = seg_cfg or SegmenterConfig()
        for m in mics:
            ms = self.mic_states[m.mic_id]
            seg = Segmenter(seg_cfg, m.mic_id, on_chunk=self._on_chunk,
                            on_snapshot=self.tier1.on_snapshot if self.tier1 else None,
                            on_discard=lambda s, d, sp, mid=m.mic_id: self._on_discard(mid, s, d, sp),
                            language_provider=lambda ms=ms: (ms.source_language, ms.target_language))
            gate = NoiseGate(gate_margin_db, m.floor_db)
            raw = self.session.raw_writer(m.mic_id, m.speaker) if self.session else None
            proc = AudioProcessor(m.source, seg, gate, self.stats, self.bus, m.calibrate_s, raw)
            # latency is only meaningful when audio arrives in real time (live mic or paced file)
            if not (isinstance(m.source, FileSource) and not m.source.realtime):
                ms.arrival_wall = proc.arrival_wall
            self.processors.append(proc)
        self._started = False
        self._stopped = False

    # ------------------------------------------------------------------
    def _on_chunk(self, chunk) -> None:
        if self.tier1:
            self.tier1.on_chunk_final(chunk)
        self.stats.inc("segmenter.chunks")
        self.tier2.submit(chunk)

    def _on_discard(self, mic_id: int, start: float, dur: float, speech_ms: float) -> None:
        self.rejected.log("too_short", stage="vad", text="", audio_s=dur, mic_id=mic_id,
                          language=self.mic_states[mic_id].source_language, stream_start=round(start, 3),
                          speech_ms=speech_ms)

    def _setup_auto(self, ms, pair) -> None:
        """Language 'auto': candidates = installed languages; translation within the session pair."""
        ms.auto_candidates = tuple(l.code for l in languages.all_languages())
        ms.auto_pair = tuple(pair) if pair else None
        if ms.source_language == langdetect.AUTO and ms.detected_language is None:
            ms.detected_language = (pair[0] if pair else ms.auto_candidates[0])

    def _preload(self, language, target) -> None:
        """Load translators ahead of time; for auto every direction that can occur."""
        codes = [l.code for l in languages.all_languages()]
        srcs = codes if language == langdetect.AUTO else [language]
        for src in srcs:
            if target == langdetect.AUTO:
                pair = next((m.pair for m in self.mics if m.pair), None)
                tgt = langdetect.resolve_target(src, target, pair, codes)
            else:
                tgt = None if target == src else target
            if tgt:
                self.translator.preload(src, tgt)

    def start(self) -> None:
        for m in self.mics:
            if m.target:
                self._preload(m.language, m.target)
        self.translator.start()
        self.tier2.start()
        if self.tier1:
            self.tier1.start()
        for p in self.processors:
            p.start()
        for m in self.mics:
            m.source.start()
        self._started = True

    def set_source_language(self, mic_id: int, code: str) -> None:
        """Applies at the next utterance boundary (no model reload)."""
        ms = self.mic_states[mic_id]
        if code == langdetect.AUTO:
            ms.source_language = code
            if ms.detected_language is None:
                ms.detected_language = ms.auto_candidates[0] if ms.auto_candidates else None
            names = " / ".join(languages.get(c).native_name for c in ms.auto_candidates)
            self.bus.publish(StatusEvent("source_language", f"Detecting the language automatically ({names})",
                                         "info", {"mic_id": mic_id, "language": code}))
            return
        languages.get(code)
        ms.source_language = code
        if ms.target_language == code:
            ms.target_language = None
        self.bus.publish(StatusEvent("source_language", f"Now listening for {languages.get(code).native_name}",
                                     "info", {"mic_id": mic_id, "language": code}))

    def set_target_language(self, mic_id: int, code: str | None) -> None:
        """Applies to newly finalized segments."""
        if code is not None:
            if code != langdetect.AUTO:
                languages.get(code)
            self._preload(self.mic_states[mic_id].source_language, code)
        self.mic_states[mic_id].target_language = code

    def set_pair(self, mic_id: int, pair) -> None:
        """The session pair changed (auto speakers translate within it)."""
        self.mic_states[mic_id].auto_pair = tuple(pair) if pair else None

    def wait_sources_done(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.time() + timeout
        for p in self.processors:
            left = None if deadline is None else max(0.0, deadline - time.time())
            if not p.done.wait(left):
                return False
        return True

    def drain(self) -> None:
        """Wait until every queued chunk / translation / write is processed."""
        self.tier2.q.join()
        self.translator.q.join()
        if self.writer:
            self.writer.q.join()

    def stop(self) -> dict:
        if self._stopped:
            return self.summary()
        self._stopped = True
        for m in self.mics:
            m.source.stop()
        self.wait_sources_done(timeout=10)
        if self.tier1:
            self.tier1.stop()
        self.drain()
        self.tier2.stop()
        self.translator.stop()
        if self.writer:
            self.writer.close()
        if self.session:
            c = self.stats.snapshot()["counters"]
            self.session.close({"segments": c.get("final.segments", 0),
                                "words": self.writer.word_count if self.writer else None,
                                "translations_ok": sum(v for k, v in c.items() if k.startswith("translation.ok")),
                                "translations_failed": sum(v for k, v in c.items()
                                                           if k.startswith("translation.failed")),
                                "rejected": sum(v for k, v in c.items() if k.startswith("rejected.")),
                                "overflows": sum(v for k, v in c.items() if "overflow" in k)})
        return self.summary()

    def summary(self) -> dict:
        s = self.stats.snapshot()
        s["session_folder"] = str(self.session.folder) if self.session else None
        s["bus_subscriber_errors"] = self.bus.subscriber_errors
        s["noise_floor_db"] = {p.mic_id: p.gate.floor_db for p in self.processors}
        return s


def run_file(models: Models, wav: Path | str, language: str, target: str | None = None, *,
             realtime: bool = False, enable_tier1: bool = False, save: bool = True, speaker: str = "Speaker 1",
             audio: np.ndarray | None = None, **kw) -> tuple[Pipeline, dict]:
    """Convenience: run one file through the full pipeline and wait until everything is written."""
    src = FileSource(0, wav, realtime=realtime, audio=audio)
    floor = file_noise_floor(src.audio)
    p = Pipeline(models, [MicSpec(0, src, speaker, language, target, floor_db=floor)], save=save,
                 enable_tier1=enable_tier1, **kw)
    p.start()
    p.wait_sources_done()
    p.drain()
    summary = p.stop()
    return p, summary
