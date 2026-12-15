"""Per-microphone processing worker: blocks -> resample -> 512-sample frames -> gate + VAD -> segmenter.

Also keeps level meters, the stream-time -> arrival-wall-clock map (for latency), the noise-floor
calibration and the optional raw-audio recorder. Runs on its own thread (never the audio callback).
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from src.audio.capture import EOF
from src.audio.noise_gate import NoiseGate, frame_db
from src.audio.resample import StreamResampler
from src.audio.vad import SileroVAD
from src.core.events import StatusEvent
from src.engine.segmenter import FRAME, FRAME_S, Segmenter

log = logging.getLogger(__name__)


def apply_gain(block: np.ndarray, g0: float, g1: float) -> np.ndarray:
    """Crosstalk gate: scale a block, ramping linearly from the previous block's gain (click-free)."""
    if g0 == 1.0 and g1 == 1.0:
        return block
    n = block.shape[0]
    ramp = np.linspace(g0, g1, n, dtype=np.float32) if g0 != g1 else np.float32(g1)
    return (block * (ramp[:, None] if block.ndim == 2 and g0 != g1 else ramp)).astype(np.float32)


class AudioProcessor:
    def __init__(self, source, segmenter: Segmenter, gate: NoiseGate, stats, bus=None,
                 calibrate_s: float = 0.0, raw_writer=None):
        self.source = source
        self.seg = segmenter
        self.gate = gate
        self.stats = stats
        self.bus = bus
        self.vad = SileroVAD()
        self.calibrate_s = calibrate_s
        self.raw_writer = raw_writer
        self.mic_id = source.mic_id
        self._resampler: StreamResampler | None = None
        self._pending = np.zeros(0, dtype=np.float32)
        self._arrivals: deque = deque(maxlen=int(300 / FRAME_S))   # (frame_end_stream_s, wall), 5 min
        self.level_rms_db = -120.0
        self.level_peak = 0.0
        self._gain = 1.0                # crosstalk gate gain of the previous block (ramped, no clicks)
        self.frames = 0
        self.done = threading.Event()
        self._t: threading.Thread | None = None
        self._calib: list[float] = []
        self.calibrating = calibrate_s > 0

    # ------------------------------------------------------------------
    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name=f"proc{self.mic_id}", daemon=True)
        self._t.start()

    def recalibrate(self, seconds: float = 2.0) -> None:
        self._calib = []
        self.calibrate_s = seconds
        self.calibrating = True

    def arrival_wall(self, stream_t: float) -> float | None:
        """Wall-clock time at which audio up to `stream_t` had arrived."""
        arr = self._arrivals
        if not arr:
            return None
        if stream_t > arr[-1][0]:
            return None
        lo, hi = 0, len(arr) - 1
        if stream_t < arr[0][0]:
            return None
        while lo < hi:
            mid = (lo + hi) // 2
            if arr[mid][0] < stream_t:
                lo = mid + 1
            else:
                hi = mid
        return arr[lo][1]

    @property
    def stream_time(self) -> float:
        return self.frames * FRAME_S

    def _run(self) -> None:
        try:
            while True:
                item = self.source.q.get()
                try:
                    if item is EOF:
                        self._flush()
                        return
                    block, wall = item[0], item[1]
                    self._handle(block, wall, item[2] if len(item) > 2 else 1.0)
                finally:
                    self.source.q.task_done()
        except Exception as e:
            log.exception("audio processor mic%d crashed", self.mic_id)
            self.stats.inc(f"mic{self.mic_id}.processor_crash")
            if self.bus:
                self.bus.publish(StatusEvent("processor_crash", f"Audio processing failed: {e}", "error"))
        finally:
            self.done.set()

    def _handle(self, block: np.ndarray, wall: float, gain: float = 1.0) -> None:
        if self.raw_writer is not None:
            # record the ORIGINAL audio (native rate, before resampling); the recorder does the I/O on its thread
            self.raw_writer.write_native(block, self.source.rate)
        block = apply_gain(block, self._gain, gain)
        self._gain = gain
        if self._resampler is None or self._resampler.in_rate != self.source.rate:
            self._resampler = StreamResampler(self.source.rate)
        x = self._resampler.process(block)
        if x.size == 0:
            return
        self._pending = np.concatenate([self._pending, x]) if self._pending.size else x
        n = len(self._pending) // FRAME
        for i in range(n):
            self._frame(self._pending[i * FRAME:(i + 1) * FRAME], wall)
        self._pending = self._pending[n * FRAME:].copy()

    def _frame(self, frame: np.ndarray, wall: float) -> None:
        self.frames += 1
        self._arrivals.append((self.frames * FRAME_S, wall))
        db = frame_db(frame)
        self.level_rms_db = db
        self.level_peak = float(np.abs(frame).max())
        if self.level_peak >= 0.999:
            self.stats.inc(f"mic{self.mic_id}.clipped_frames")
        prob = self.vad.frame_prob(frame)
        if self.calibrating:
            self._calib.append(db)
            if len(self._calib) * FRAME_S >= self.calibrate_s:
                floor = self.gate.calibrate(self._calib)
                self.calibrating = False
                log.info("mic%d noise floor %.1f dBFS (gate %.1f dBFS)", self.mic_id, floor, self.gate.threshold_db)
                if self.bus:
                    self.bus.publish(StatusEvent("calibrated", f"Noise floor {floor:.1f} dBFS", "info",
                                                 {"mic_id": self.mic_id, "floor_db": floor}))
            # while calibrating, frames still pass through the segmenter (gate = absolute floor)
        self.seg.push(frame, prob, self.gate.is_open(db), db)

    def _flush(self) -> None:
        if self._resampler is not None and self._resampler._rs is not None:
            tail = self._resampler.process(np.zeros(0, dtype=np.float32), last=True)
            if tail.size:
                self._pending = np.concatenate([self._pending, tail])
        if self._pending.size:
            pad = np.zeros(FRAME - len(self._pending) % FRAME, dtype=np.float32) if len(self._pending) % FRAME else np.zeros(0, np.float32)
            p = np.concatenate([self._pending, pad])
            for i in range(len(p) // FRAME):
                self._frame(p[i * FRAME:(i + 1) * FRAME], time.time())
            self._pending = np.zeros(0, dtype=np.float32)
        self.seg.flush()
