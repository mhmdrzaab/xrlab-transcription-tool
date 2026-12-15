"""Tier 2 (large-v3): decodes completed chunks -> quality gate -> reconcile -> finalizer -> CANONICAL events.

The canonical text in the spoken language is the source of truth for files and translation.
Queue policy: bounded; producer waits up to `put_timeout_s`, then the chunk is dropped, counted
and logged as rejected reason `overflow` (never silent).
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from src.core.context import EngineContext
from src.core.events import CANONICAL, TR_DISABLED, TR_PENDING, TranscriptEvent, Word, new_event_id
from src.engine import langdetect
from src.engine.finalizer import Finalizer
from src.engine.reconcile import keep_before, reconcile
from src.engine.segmenter import Chunk
from src.engine.text import normalize
from src.engine.whisper import TIER2_DECODE, DecodeConfig, decode

log = logging.getLogger(__name__)
_STOP = object()


class Tier2Worker:
    def __init__(self, model, ctx: EngineContext, rejected_log=None, cfg: DecodeConfig = TIER2_DECODE,
                 max_queue: int = 64, put_timeout_s: float = 5.0, on_chunk_done=None):
        self.model = model
        self.ctx = ctx
        self.cfg = cfg
        self.rejected = rejected_log
        self.q: queue.Queue = queue.Queue(maxsize=max_queue)
        self.put_timeout_s = put_timeout_s
        self.on_chunk_done = on_chunk_done
        self._finalizers: dict[int, Finalizer] = {}
        self._pair_target: dict[int, str | None] = {}   # target captured at utterance start, per mic
        self._utt_lang: dict[int, tuple[int, str]] = {}   # auto language: (utterance id, detected code) per mic
        self._t: threading.Thread | None = None

    def submit(self, chunk: Chunk) -> None:
        try:
            self.q.put(chunk, timeout=self.put_timeout_s)
        except queue.Full:
            self.ctx.stats.inc("tier2.queue_overflow")
            log.error("tier2 queue full: dropping %.2f s chunk at %.2f", chunk.duration, chunk.start)
            if self.rejected is not None:
                self.rejected.log("overflow", stage="tier2", text="", audio_s=chunk.duration,
                                  mic_id=chunk.mic_id, language=chunk.language, stream_start=round(chunk.start, 3))

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name="tier2", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self.q.put(_STOP)
        if self._t:
            self._t.join(timeout=30)

    def _finalizer(self, mic_id: int) -> Finalizer:
        if mic_id not in self._finalizers:
            self._finalizers[mic_id] = Finalizer(lambda words, lang, m=mic_id: self._emit(m, words, lang))
        return self._finalizers[mic_id]

    def _run(self) -> None:
        while True:
            try:
                chunk = self.q.get(timeout=0.25)
            except queue.Empty:
                for f in self._finalizers.values():      # unfinished sentences nobody continued
                    f.expire()
                continue
            try:
                if chunk is _STOP:
                    for f in self._finalizers.values():  # session end: never lose held words
                        f.flush_all()
                    return
                self._process(chunk)
            except Exception:
                log.exception("tier2 failed on chunk at %.2f", getattr(chunk, "start", -1))
                self.ctx.stats.inc("tier2.errors")
            finally:
                self.q.task_done()

    def _language(self, chunk: Chunk, ms) -> str:
        """The chunk's spoken language; for 'auto' detected once per utterance (later chunks keep it)."""
        if chunk.language != langdetect.AUTO:
            return chunk.language
        known = self._utt_lang.get(chunk.mic_id)
        if known and known[0] == chunk.utterance_id and chunk.chunk_index > 0:
            return known[1]
        from src import languages
        cands = list(ms.auto_candidates) or [l.code for l in languages.all_languages()]
        codes = {c: languages.get(c).whisper_code for c in cands}
        lang, p = langdetect.detect(self.model, chunk.audio, cands, codes, previous=ms.detected_language)
        self._utt_lang[chunk.mic_id] = (chunk.utterance_id, lang)
        if lang != ms.detected_language:
            log.info("mic%d language: %s (p=%.2f)", chunk.mic_id, lang, p)
        ms.detected_language = lang
        self.ctx.stats.inc(f"langdetect.{lang}")
        return lang

    def _process(self, chunk: Chunk) -> None:
        ms = self.ctx.mics[chunk.mic_id]
        t0 = time.perf_counter()
        lang = self._language(chunk, ms)
        segs = decode(self.model, chunk.audio, chunk.start, lang, self.cfg, self.ctx.gate,
                      "tier2", chunk.mic_id, chunk)
        dt = time.perf_counter() - t0
        self.ctx.stats.sample("tier2_decode_s", dt)
        self.ctx.stats.sample("tier2_rtf", dt / max(chunk.duration, 1e-3))
        self.ctx.stats.inc("tier2.chunks")
        words: list[Word] = [w for s in segs if s.accepted for w in s.words]
        with ms.lock:
            continuing = chunk.chunk_index > 0 and ms.chain_utt == chunk.utterance_id
            if continuing:
                before = len(words)
                words = reconcile(ms.committed_end, ms.committed_tail, words, boundary=ms.chain_boundary)
                self.ctx.stats.inc("reconcile.dropped_words", before - len(words))
                # fragment repair: A ended with "mess", B starts with "Messung" -> keep B's full word
                fin = self._finalizer(chunk.mic_id)
                if words and fin.pending and ms.committed_end is not None:
                    last, first = normalize(fin.pending[-1].text), normalize(words[0].text)
                    if (len(last) >= 2 and first != last and first.startswith(last)
                            and words[0].start <= ms.committed_end + 0.3):
                        fin.drop_last()
                        self.ctx.stats.inc("reconcile.fragment_replaced")
            else:
                ms.chain_utt, ms.committed_end, ms.committed_tail = chunk.utterance_id, None, []
            words = keep_before(words, chunk.keep_until)
            ms.chain_boundary = chunk.keep_until
            if words:
                ms.committed_end = words[-1].end
                ms.committed_tail = (ms.committed_tail + [normalize(w.text) for w in words])[-8:]
        self._pair_target[chunk.mic_id] = chunk.target
        self._finalizer(chunk.mic_id).add(words, lang, utterance_end=chunk.is_last)
        if self.on_chunk_done:
            self.on_chunk_done(chunk)

    def _emit(self, mic_id: int, words: list[Word], language: str) -> None:
        text = "".join(w.text for w in words).strip()
        if not text:
            return
        ms = self.ctx.mics[mic_id]
        # Target changes apply to newly finalized segments (incl. "Off"); but after a SWAP the current target
        # equals this segment's spoken language -> keep the pair that was active when the utterance started.
        tgt = ms.target_language
        if ms.source_language == langdetect.AUTO or tgt == langdetect.AUTO:
            # auto: German -> English, English -> German (the session pair); a fixed target unless spoken
            tgt = langdetect.resolve_target(language, tgt, ms.auto_pair, ms.auto_candidates)
        else:
            if tgt == language:
                tgt = self._pair_target.get(mic_id)
            if tgt == language:
                tgt = None
        ev = TranscriptEvent(
            id=new_event_id(self.ctx.session_id), session_id=self.ctx.session_id,
            start=words[0].start, end=words[-1].end, wall_time=time.time(), speaker=ms.speaker, mic_id=mic_id,
            source_language=language, source_text=text, target_language=tgt, translated_text=None,
            translation_status=TR_PENDING if tgt else TR_DISABLED, stage=CANONICAL, is_final=True,
            confidence=round(float(np.mean([w.prob for w in words])), 4), words=tuple(words))
        self.ctx.stats.inc("final.segments")
        self.ctx.bus.publish(ev)
        arr = ms.arrival_wall(ev.end)
        if arr is not None:
            self.ctx.stats.sample("final_latency_s", time.time() - arr)
