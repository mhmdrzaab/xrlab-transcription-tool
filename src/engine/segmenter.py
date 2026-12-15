"""Utterance segmenter: VAD frame decisions -> utterance chunks (with pre-roll, post-pad,
max-length cuts at the lowest-energy point, and overlap between consecutive chunks)."""
from __future__ import annotations

import itertools
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

SR = 16000
FRAME = 512
FRAME_S = FRAME / SR   # 0.032 s


@dataclass
class SegmenterConfig:
    speech_threshold: float = 0.5
    neg_threshold_delta: float = 0.15   # hysteresis: inside speech, continue while prob >= thr - delta
    min_speech_ms: int = 250
    end_silence_ms: int = 600
    pre_roll_ms: int = 300
    post_pad_ms: int = 150
    max_utterance_s: float = 7.0
    overlap_s: float = 0.45
    cut_search_s: float = 2.0           # look for the cut point in the last N seconds before max
    snapshot_every_frames: int = 5      # provisional snapshot cadence (~160 ms)

    @classmethod
    def from_settings(cls, v) -> "SegmenterConfig":
        return cls(speech_threshold=v.speech_threshold, min_speech_ms=v.min_speech_ms,
                   end_silence_ms=v.end_silence_ms, pre_roll_ms=v.pre_roll_ms, post_pad_ms=v.post_pad_ms,
                   max_utterance_s=v.max_utterance_s, overlap_s=v.overlap_s)


@dataclass
class Chunk:
    utterance_id: int
    chunk_index: int
    mic_id: int
    start: float              # stream seconds
    audio: np.ndarray         # 16 kHz mono float32
    probs: np.ndarray         # VAD prob per frame
    is_last: bool             # True: utterance ended with this chunk
    overlap_s: float = 0.0    # overlap with the NEXT chunk (non-last chunks only)
    language: str = ""        # spoken language at utterance start
    target: str | None = None  # translation target in effect at utterance start (the pair travels with the audio)

    @property
    def end(self) -> float:
        return self.start + len(self.audio) / SR

    @property
    def duration(self) -> float:
        return len(self.audio) / SR

    @property
    def keep_until(self) -> float | None:
        """Words of a cut chunk whose midpoint is beyond this belong to the next chunk."""
        return None if self.is_last else self.end - self.overlap_s / 2

    def speech_ms(self, t0: float | None = None, t1: float | None = None, thr: float = 0.5) -> float:
        a = 0 if t0 is None else max(0, int((t0 - self.start) / FRAME_S))
        b = len(self.probs) if t1 is None else min(len(self.probs), int(math.ceil((t1 - self.start) / FRAME_S)))
        return float((self.probs[a:b] >= thr).sum() * FRAME_S * 1000)

    def peak_prob(self, t0: float, t1: float) -> float:
        a = max(0, int((t0 - self.start) / FRAME_S))
        b = min(len(self.probs), int(math.ceil((t1 - self.start) / FRAME_S)))
        seg = self.probs[a:b]
        return float(seg.max()) if seg.size else 0.0

    def mean_prob(self, t0: float | None = None, t1: float | None = None) -> float:
        a = 0 if t0 is None else max(0, int((t0 - self.start) / FRAME_S))
        b = len(self.probs) if t1 is None else min(len(self.probs), int(math.ceil((t1 - self.start) / FRAME_S)))
        seg = self.probs[a:b]
        return float(seg.mean()) if seg.size else 0.0


_utt_ids = itertools.count(1)


class Segmenter:
    """Feed 512-sample frames with their VAD prob and gate decision. Not thread-safe (one per mic)."""

    def __init__(self, cfg: SegmenterConfig, mic_id: int, on_chunk: Callable[[Chunk], None],
                 on_snapshot: Callable[[Chunk], None] | None = None,
                 on_discard: Callable[[float, float, float], None] | None = None,
                 language_provider: Callable[[], str | tuple[str, str | None]] = lambda: ""):
        self.cfg = cfg
        self.mic_id = mic_id
        self.on_chunk = on_chunk
        self.on_snapshot = on_snapshot
        self.on_discard = on_discard              # (start_s, duration_s, speech_ms)
        self.language_provider = language_provider
        self._pre = deque(maxlen=max(1, round(cfg.pre_roll_ms / 1000 / FRAME_S)))
        self._post_frames = round(cfg.post_pad_ms / 1000 / FRAME_S)
        self._eou_frames = max(1, round(cfg.end_silence_ms / 1000 / FRAME_S))
        self._min_speech_frames = max(1, round(cfg.min_speech_ms / 1000 / FRAME_S))
        self._max_frames = round(cfg.max_utterance_s / FRAME_S)
        self._ov_frames = round(cfg.overlap_s / FRAME_S)
        self._search_frames = round(cfg.cut_search_s / FRAME_S)
        self.frames_seen = 0
        self._reset()

    # ------------------------------------------------------------------
    def _reset(self) -> None:
        self._in_utt = False
        self._frames: list[np.ndarray] = []
        self._probs: list[float] = []
        self._dbs: list[float] = []
        self._speech: list[bool] = []
        self._start_frame = 0
        self._silence_run = 0
        self._last_speech = -1
        self._utt_id = 0
        self._chunk_idx = 0
        self._lang = ""
        self._tgt = None

    def _read_languages(self) -> None:
        v = self.language_provider()
        self._lang, self._tgt = (v if isinstance(v, tuple) else (v, None))

    @property
    def in_utterance(self) -> bool:
        return self._in_utt

    def _speech_frames(self) -> int:
        return sum(self._speech)

    def push(self, frame: np.ndarray, prob: float, gate_open: bool, db: float) -> None:
        idx = self.frames_seen
        self.frames_seen += 1
        c = self.cfg
        if not self._in_utt:
            if gate_open and prob >= c.speech_threshold:
                pre = list(self._pre)
                self._pre.clear()
                self._in_utt = True
                self._utt_id = next(_utt_ids)
                self._chunk_idx = 0
                self._read_languages()
                self._start_frame = idx - len(pre)
                for f, p, d in pre:
                    self._append(f, p, d, False)
                self._append(frame, prob, db, True)
            else:
                self._pre.append((frame, prob, db))
            return

        is_speech = prob >= c.speech_threshold - c.neg_threshold_delta
        self._append(frame, prob, db, is_speech)
        if self._silence_run >= self._eou_frames:
            self._finish()
        elif len(self._frames) >= self._max_frames:
            self._cut()
        elif (self.on_snapshot and self._speech_frames() >= self._min_speech_frames
              and len(self._frames) % c.snapshot_every_frames == 0):
            # a snapshot is an in-progress chunk (is_last=False, no overlap) for Tier 1
            self.on_snapshot(Chunk(self._utt_id, self._chunk_idx, self.mic_id, self._start_frame * FRAME_S,
                                   np.concatenate(self._frames), np.asarray(self._probs, dtype=np.float32),
                                   False, 0.0, self._lang, self._tgt))

    def _append(self, frame, prob, db, is_speech) -> None:
        self._frames.append(frame)
        self._probs.append(prob)
        self._dbs.append(db)
        self._speech.append(is_speech)
        if is_speech:
            self._silence_run = 0
            self._last_speech = len(self._frames) - 1
        else:
            self._silence_run += 1

    def _emit(self, n_frames: int, is_last: bool, overlap_s: float) -> None:
        audio = np.concatenate(self._frames[:n_frames]).astype(np.float32)
        probs = np.asarray(self._probs[:n_frames], dtype=np.float32)
        self.on_chunk(Chunk(self._utt_id, self._chunk_idx, self.mic_id, self._start_frame * FRAME_S,
                            audio, probs, is_last, overlap_s, self._lang, self._tgt))

    def _finish(self) -> None:
        end = min(len(self._frames), self._last_speech + 1 + self._post_frames)
        speech = sum(self._speech[:end])
        if self._chunk_idx == 0 and speech < self._min_speech_frames:
            if self.on_discard:
                self.on_discard(self._start_frame * FRAME_S, end * FRAME_S, speech * FRAME_S * 1000)
        else:
            self._emit(end, True, 0.0)
        tail = list(zip(self._frames[end:], self._probs[end:], self._dbs[end:]))
        self._reset()
        for t in tail:
            self._pre.append(t)

    def _cut(self) -> None:
        n = len(self._frames)
        lo = max(self._ov_frames + 1, n - self._search_frames)
        hi = n - 2
        # best boundary = longest/deepest low-energy region (160 ms smoothing so a plosive closure inside a
        # word does not win), weighted by low VAD probability
        db = np.asarray(self._dbs, dtype=np.float64)
        pr = np.asarray(self._probs, dtype=np.float64)
        k = 5
        score = np.convolve(db, np.ones(k) / k, mode="same") + 20.0 * np.convolve(pr, np.ones(k) / k, mode="same")
        cut = lo + int(np.argmin(score[lo:hi])) if hi > lo else n - 1   # cut AFTER frame `cut`
        n_chunk = cut + 1
        self._emit(n_chunk, False, self._ov_frames * FRAME_S)
        keep_from = n_chunk - self._ov_frames
        self._frames = self._frames[keep_from:]
        self._probs = self._probs[keep_from:]
        self._dbs = self._dbs[keep_from:]
        self._speech = self._speech[keep_from:]
        self._start_frame += keep_from
        self._chunk_idx += 1
        sp = [i for i, s in enumerate(self._speech) if s]
        self._last_speech = sp[-1] if sp else -1
        self._silence_run = len(self._speech) - 1 - self._last_speech if sp else len(self._speech)

    def flush(self) -> None:
        """End of stream: close any open utterance."""
        if self._in_utt:
            self._finish()
