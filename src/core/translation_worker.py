"""Translation worker: canonical, finalized segments only (never rolling fragments).

Each canonical event is published first with translation_status=pending; this worker re-publishes
the same event id with status ok (text) or failed. A silently empty translation is impossible.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time

from src import languages
from src.core.events import CANONICAL, TR_FAILED, TR_OK, TR_PENDING, TranscriptEvent
from src.translation.base import TranslationEngine, TranslationError

log = logging.getLogger(__name__)
_STOP = object()
_CLAUSE = re.compile(r"(?<=[,;:])\s+")

# Default engine preference, decided by tools/mt_bench.py (docs/eval/*_mt_bench.json, 2026-11-12):
# Opus-MT had higher chrF in both directions (de>en 77.6 vs 76.1, en>de 77.9 vs 74.9), ~3.5x lower latency
# and 4-8x less VRAM than NLLB-200-600M. NLLB stays selectable per pair in settings.
DEFAULT_ENGINE_ORDER = ("opus-mt", "nllb")


def choose_spec(src: str, tgt: str, preferred: str | None = None):
    specs = languages.engines_for_pair(src, tgt)
    if not specs:
        return None
    if preferred:
        for s in specs:
            if s.engine == preferred or s.dir_name == preferred:
                return s
    for eng in DEFAULT_ENGINE_ORDER:
        for s in specs:
            if s.engine == eng:
                return s
    return specs[0]


CONTINUATION = "… "


def is_fragment(text: str) -> bool:
    """The tail of a sentence that a pause cut off: it starts in lowercase. Translated as a continuation
    ("… gegeben.") and the marker removed afterwards. Short capitalised replies ("Yes.") are NOT treated as
    fragments (measured: "… Yes." became "Doch."); a markup result triggers the continuation retry anyway."""
    t = text.strip()
    first = next((ch for ch in t if ch.isalpha()), "")
    return bool(first) and first.islower()


def split_long(text: str, max_words: int = 50) -> list[str]:
    if len(text.split()) <= max_words:
        return [text]
    parts, cur = [], ""
    for clause in _CLAUSE.split(text):
        if cur and len((cur + " " + clause).split()) > max_words:
            parts.append(cur)
            cur = clause
        else:
            cur = f"{cur} {clause}".strip()
    if cur:
        parts.append(cur)
    return parts


class TranslationWorker:
    def __init__(self, bus, stats, gate, engine_prefs: dict[str, str] | None = None, max_queue: int = 256,
                 engine_factory=None, engine_cache: dict | None = None):
        self.bus = bus
        self.stats = stats
        self.gate = gate
        self.engine_prefs = engine_prefs or {}
        self.q: queue.Queue = queue.Queue(maxsize=max_queue)
        # dir_name -> engine; may be shared between pipelines so models load once per process
        self._engines: dict[str, TranslationEngine] = engine_cache if engine_cache is not None else {}
        self._factory = engine_factory
        self._t: threading.Thread | None = None
        self._unsub = bus.subscribe(self._on_event, TranscriptEvent)
        self.engine_errors: list[str] = []

    def _make(self, spec) -> TranslationEngine:
        if self._factory:
            return self._factory(spec)
        from src.translation.ctranslate_engine import CTranslateEngine
        return CTranslateEngine(spec)

    def engine_for(self, src: str, tgt: str) -> TranslationEngine:
        spec = choose_spec(src, tgt, self.engine_prefs.get(f"{src}>{tgt}"))
        if spec is None:
            raise TranslationError(f"No translation model installed for {src}->{tgt}")
        if spec.dir_name not in self._engines:
            t0 = time.perf_counter()
            self._engines[spec.dir_name] = self._make(spec)
            log.info("translation engine %s loaded in %.1f s", spec.dir_name, time.perf_counter() - t0)
        return self._engines[spec.dir_name]

    def preload(self, src: str, tgt: str | None) -> None:
        if tgt:
            self.engine_for(src, tgt)

    def _on_event(self, ev: TranscriptEvent) -> None:
        if ev.stage != CANONICAL or ev.translation_status != TR_PENDING:
            return
        try:
            self.q.put_nowait((ev, time.time()))
        except queue.Full:
            self.stats.inc("translation.queue_overflow")
            log.error("translation queue full; marking %s failed", ev.id)
            self.bus.publish(ev.evolve(translation_status=TR_FAILED))

    def retry(self, ev: TranscriptEvent) -> None:
        self.bus.publish(ev.evolve(translation_status=TR_PENDING, translated_text=None))

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name="translate", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._unsub()
        self.q.put((_STOP, 0))
        if self._t:
            self._t.join(timeout=30)

    def _run(self) -> None:
        while True:
            ev, queued = self.q.get()
            try:
                if ev is _STOP:
                    return
                self._translate(ev, queued)
            finally:
                self.q.task_done()

    @staticmethod
    def _run_engine(eng, text: str, src: str, tgt: str, as_continuation: bool) -> str:
        parts = split_long(text)
        if as_continuation:
            parts[0] = CONTINUATION + parts[0]
        out = " ".join(r.text for r in eng.translate(parts, src, tgt)).strip()
        if as_continuation:
            out = out.lstrip("…. ").strip()
        return out

    def _translate(self, ev: TranscriptEvent, queued: float) -> None:
        src, tgt = ev.source_language, ev.target_language
        try:
            eng = self.engine_for(src, tgt)
            t0 = time.perf_counter()
            text = ev.source_text
            out = self._run_engine(eng, text, src, tgt, as_continuation=is_fragment(text))
            self.stats.sample(f"translation_compute_s.{src}>{tgt}", time.perf_counter() - t0)
            reason = self.gate.check_translation(text, out, src, tgt, ev.mic_id, ev.start)
            if reason == "translation_markup" and not is_fragment(text):
                # measured: Opus-MT turns lone sentence tails into "==References=="; as a continuation it works
                self.stats.inc(f"translation.retry_continuation.{src}>{tgt}")
                out = self._run_engine(eng, text, src, tgt, as_continuation=True)
                reason = self.gate.check_translation(text, out, src, tgt, ev.mic_id, ev.start)
            if reason:
                raise TranslationError(f"quality gate: {reason}")
            self.bus.publish(ev.evolve(translated_text=out, translation_status=TR_OK))
            self.stats.inc(f"translation.ok.{src}>{tgt}")
            self.stats.sample(f"translation_latency_s.{src}>{tgt}", time.time() - ev.wall_time)
        except Exception as e:
            log.error("translation %s->%s failed for %s: %s", src, tgt, ev.id, e)
            self.stats.inc(f"translation.failed.{src}>{tgt}")
            self.engine_errors.append(str(e))
            self.bus.publish(ev.evolve(translation_status=TR_FAILED))
