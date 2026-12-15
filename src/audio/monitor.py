"""Mic amplification: play the speakers' mics live through an audio output (e.g. the jack cabled to the mixer).

Off by default. The receiver's callback (sources.DeviceStream) hands every block - already passed through
mic separation, so only the person speaking is open - to `MONITOR.push()`. Nothing else happens on the
audio thread: the block is mixed, scaled, soft-limited and queued. A WASAPI output stream on the chosen
device pulls from that queue in its own callback. The queue is kept short (target 30 ms, hard cap 80 ms):
if the output falls behind, the oldest audio is dropped instead of letting the delay grow.

Delay from mic to speaker: receiver block (20 ms) + cushion (30 ms) + Windows output (~22 ms, measured) = ~70 ms.
That is fine for a room PA; for zero delay, use the DJI receiver's own headphone/line output into the mixer.
"""
from __future__ import annotations

import logging
import threading
from collections import deque

import numpy as np

log = logging.getLogger(__name__)
TARGET_S = 0.03            # queue level the output aims for
MAX_S = 0.08               # never let the delay grow beyond this (drop the oldest audio)


class Monitor:
    def __init__(self):
        self.enabled = False
        self.device: str | None = None         # output device name; None = system default output
        self.gain = 1.0                        # linear (volume % / 100)
        self.only_active = True                # amplify only open (speaking) mics - uses mic separation
        self.include: set[int] | None = None   # channels to amplify (None = every assigned channel)
        self.rate = 48000
        self._q: deque = deque()
        self._queued = 0
        self._lock = threading.Lock()
        self._stream = None
        self._out_rate = 0
        self.underruns = 0
        self.dropped = 0
        self._priming = True                   # jitter cushion: wait for TARGET_S of audio before playing
        self.level_db = -120.0
        self.error: str | None = None

    # ------------------------------------------------------------------ control (GUI thread)
    def configure(self, enabled: bool, device: str | None, volume_pct: int, only_active: bool = True) -> None:
        reopen = (enabled and (self._stream is None or device != self.device))
        self.device, self.gain, self.only_active = device, max(0.0, volume_pct / 100.0), only_active
        self.enabled = enabled
        if not enabled:
            self._close()
        elif reopen:
            self._close()
            self._open()

    def _open(self) -> None:
        import sounddevice as sd
        self.error = None
        try:
            idx, rate = resolve_output(self.device)
            self._out_rate = rate
            self._stream = sd.OutputStream(device=idx, samplerate=rate, channels=2, dtype="float32",
                                           latency="low", callback=self._callback,
                                           extra_settings=sd.WasapiSettings(exclusive=False, auto_convert=True))
            self._stream.start()
            log.info("mic amplification on: %s @ %d Hz", self.device or "default output", rate)
        except Exception as e:
            self._stream = None
            self.error = str(e)
            log.error("mic amplification could not open %s: %s", self.device or "default output", e)

    def _close(self) -> None:
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception as e:
                log.warning("mic amplification close: %s", e)
        with self._lock:
            self._q.clear()
            self._queued = 0

    @property
    def running(self) -> bool:
        return self._stream is not None

    # ------------------------------------------------------------------ receiver thread
    def push(self, block: np.ndarray, gains: dict[int, float], channels: list[int], rate: int) -> None:
        """block: frames x device channels (raw). gains: mic separation per channel (1.0 = open)."""
        if not self.enabled or self._stream is None or not channels:
            return
        chans = [c for c in channels if c < block.shape[1] and (self.include is None or c in self.include)]
        if not chans:
            return
        mix = np.zeros(block.shape[0], dtype=np.float32)
        for c in chans:
            g = gains.get(c, 1.0) if self.only_active else 1.0
            if g > 0.0:
                mix += block[:, c] * np.float32(g)
        mix *= np.float32(self.gain)
        mix = soft_limit(mix)
        if rate != self._out_rate and self._out_rate:
            mix = _resample_linear(mix, rate, self._out_rate)
        lvl = float(np.sqrt(np.mean(mix.astype(np.float64) ** 2))) if mix.size else 0.0
        self.level_db = 20 * np.log10(max(lvl, 1e-6))
        cap = int(MAX_S * (self._out_rate or rate))
        with self._lock:
            self._q.append(mix)
            self._queued += mix.size
            while self._queued > cap and len(self._q) > 1:      # falling behind: keep the delay short
                old = self._q.popleft()
                self._queued -= old.size
                self.dropped += old.size

    # ------------------------------------------------------------------ output thread
    def _callback(self, outdata, frames, time_info, status):
        out = np.zeros(frames, dtype=np.float32)
        filled = 0
        with self._lock:
            # the receiver delivers 20 ms pieces, the output asks for smaller ones at other moments: keep a
            # small cushion (TARGET_S) so it never runs dry mid-word (that would crackle); refill after a gap
            if self._priming:
                if self._queued < TARGET_S * (self._out_rate or self.rate):
                    outdata[:] = 0
                    return
                self._priming = False
            while filled < frames and self._q:
                head = self._q[0]
                take = min(frames - filled, head.size)
                out[filled:filled + take] = head[:take]
                filled += take
                if take == head.size:
                    self._q.popleft()
                else:
                    self._q[0] = head[take:]
                self._queued -= take
        if filled < frames and self.enabled:
            self.underruns += 1
            self._priming = True
        outdata[:, 0] = out
        outdata[:, 1] = out


def soft_limit(x: np.ndarray, knee: float = 0.8) -> np.ndarray:
    """No hard clipping when the volume is high: above the knee the signal is bent smoothly toward 1.0."""
    a = np.abs(x)
    if a.size == 0 or float(a.max()) <= knee:
        return x
    over = a > knee
    y = x.copy()
    y[over] = np.sign(x[over]) * (knee + (1 - knee) * np.tanh((a[over] - knee) / (1 - knee)))
    return y


def _resample_linear(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    n = max(1, int(round(x.size * dst / src)))
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)


def output_devices() -> list[dict]:
    """WASAPI outputs for the UI: name, default flag."""
    import sounddevice as sd
    apis = sd.query_hostapis()
    w = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
    default = apis[w]["default_output_device"] if w is not None else -1
    return [{"name": d["name"], "default": i == default}
            for i, d in enumerate(sd.query_devices())
            if d["max_output_channels"] > 0 and (w is None or d["hostapi"] == w)]


def resolve_output(name: str | None) -> tuple[int, int]:
    import sounddevice as sd
    apis = sd.query_hostapis()
    w = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
    devs = [(i, d) for i, d in enumerate(sd.query_devices())
            if d["max_output_channels"] > 0 and (w is None or d["hostapi"] == w)]
    if name:
        for i, d in devs:
            if d["name"] == name:
                return i, int(d["default_samplerate"])
        for i, d in devs:
            if name.lower() in d["name"].lower():
                return i, int(d["default_samplerate"])
        raise RuntimeError(f"output not found: {name}")
    i = apis[w]["default_output_device"] if w is not None else sd.default.device[1]
    return i, int(sd.query_devices(i)["default_samplerate"])


MONITOR = Monitor()
