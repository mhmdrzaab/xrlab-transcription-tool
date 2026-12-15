"""Tier 1 (large-v3-turbo): re-decodes the in-progress utterance every ~600 ms -> PROVISIONAL events.

Single-slot per mic (latest snapshot wins; older snapshots are superseded by design, counted).
A word is "stable" once it is identical in two consecutive decodes (LocalAgreement-2).
Provisional output is never saved and never translated.
"""
from __future__ import annotations

import logging
import threading
import time

from src.core.context import EngineContext
from src.core.events import CANONICAL, PROVISIONAL, TR_DISABLED, TranscriptEvent, Word
from src.engine.segmenter import Chunk
from src.engine.text import normalize
from src.engine.whisper import TIER1_DECODE, DecodeConfig, decode

log = logging.getLogger(__name__)


class Tier1Worker:
    def __init__(self, model, ctx: EngineContext, interval_s: float = 0.6, cfg: DecodeConfig = TIER1_DECODE):
        self.model = model
        self.ctx = ctx
        self.interval_s = interval_s
        self.cfg = cfg
        self._slots: dict[int, Chunk | None] = {}
        self._decoded_len: dict[int, tuple[int, int, int]] = {}   # mic -> (utt, chunk, n_samples) last decoded
        self._prev_tokens: dict[int, tuple[tuple[int, int], list[str]]] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._t: threading.Thread | None = None

    # called from the audio processor thread
    def on_snapshot(self, snap: Chunk) -> None:
        with self._lock:
            if self._slots.get(snap.mic_id) is not None:
                self.ctx.stats.inc("tier1.snapshots_superseded")
            self._slots[snap.mic_id] = snap

    def on_chunk_final(self, chunk: Chunk) -> None:
        """The segmenter closed this chunk; stop previewing it."""
        with self._lock:
            s = self._slots.get(chunk.mic_id)
            if s is not None and (s.utterance_id, s.chunk_index) == (chunk.utterance_id, chunk.chunk_index):
                self._slots[chunk.mic_id] = None
            if chunk.is_last:
                self._prev_tokens.pop(chunk.mic_id, None)

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name="tier1", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            for mic_id in list(self._slots):
                with self._lock:
                    snap = self._slots.get(mic_id)
                    self._slots[mic_id] = None
                if snap is None:
                    continue
                key = (snap.utterance_id, snap.chunk_index, len(snap.audio))
                if self._decoded_len.get(mic_id) == key:
                    continue
                self._decoded_len[mic_id] = key
                try:
                    self._decode(snap)
                except Exception:
                    log.exception("tier1 decode failed")
                    self.ctx.stats.inc("tier1.errors")

    def _decode(self, snap: Chunk) -> None:
        ms = self.ctx.mics[snap.mic_id]
        t0 = time.perf_counter()
        lang = snap.language
        if lang == "auto":       # the live line uses the speaker's last detected language (Tier 2 decides)
            lang = ms.detected_language or (ms.auto_candidates[0] if ms.auto_candidates else "de")
        segs = decode(self.model, snap.audio, snap.start, lang, self.cfg, self.ctx.gate,
                      "tier1", snap.mic_id, snap)
        self.ctx.stats.sample("tier1_decode_s", time.perf_counter() - t0)
        words: list[Word] = [w for s in segs if s.accepted for w in s.words]
        with ms.lock:
            if ms.chain_utt == snap.utterance_id and ms.committed_end is not None:
                words = [w for w in words if w.start >= ms.committed_end - 0.08]
        toks = [normalize(w.text) for w in words]
        prev_key, prev = self._prev_tokens.get(snap.mic_id, (None, []))
        stable = 0
        if prev_key == (snap.utterance_id, snap.chunk_index):
            while stable < min(len(prev), len(toks)) and prev[stable] == toks[stable]:
                stable += 1
        self._prev_tokens[snap.mic_id] = ((snap.utterance_id, snap.chunk_index), toks)
        text = "".join(w.text for w in words).strip()
        ev = TranscriptEvent(
            id=f"{self.ctx.session_id}-live-{snap.mic_id}", session_id=self.ctx.session_id,
            start=words[0].start if words else snap.start, end=snap.end, wall_time=time.time(),
            speaker=ms.speaker, mic_id=snap.mic_id, source_language=lang, source_text=text,
            target_language=None, translated_text=None, translation_status=TR_DISABLED,
            stage=PROVISIONAL, is_final=False, confidence=None, words=tuple(words), stable_words=stable)
        self.ctx.bus.publish(ev)
        arr = ms.arrival_wall(snap.end)
        if arr is not None:
            self.ctx.stats.sample("preview_latency_s", time.time() - arr)
