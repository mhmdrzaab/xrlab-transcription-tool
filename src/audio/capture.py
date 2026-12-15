"""Audio sources.

MicCapture: WASAPI input at the device's NATIVE rate. The PortAudio callback only copies the block
(plus an arrival timestamp) into a bounded queue; overflow is counted, never silent.
FileSource: feeds a WAV file into the same kind of queue (optionally paced in real time).
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path

import numpy as np

from src.audio import devices
from src.core.events import StatusEvent

log = logging.getLogger(__name__)

EOF = object()   # end-of-stream marker placed into the block queue


class MicCapture:
    def __init__(self, mic_id: int, device_name: str | None, stats, bus=None,
                 queue_blocks: int = 400, block_ms: int = 20):
        self.mic_id = mic_id
        self.device_name = device_name
        self.stats = stats
        self.bus = bus
        self.q: queue.Queue = queue.Queue(maxsize=queue_blocks)
        self.block_ms = block_ms
        self.device: devices.InputDevice | None = None
        self.rate = 0
        self.channels = 1
        self._stream = None
        self._stop = threading.Event()
        self._monitor: threading.Thread | None = None
        self.lost = False

    # -- callback thread: copy + enqueue only ------------------------------
    def _callback(self, indata, frames, time_info, status):
        if status:
            self.stats.inc(f"mic{self.mic_id}.portaudio_status")
        try:
            self.q.put_nowait((indata.copy(), time.time()))
        except queue.Full:
            self.stats.inc(f"mic{self.mic_id}.capture_overflow_blocks")

    def _open(self) -> None:
        import sounddevice as sd
        devs = devices.list_input_devices()
        dev = devices.resolve(self.device_name, devs)
        if dev is None:
            raise RuntimeError(f"Microphone not found: {self.device_name!r}")
        self.device = dev
        self.rate = dev.native_rate
        self.channels = min(dev.max_channels, 2)
        extra = sd.WasapiSettings(exclusive=False) if "WASAPI" in dev.hostapi else None
        self._stream = sd.InputStream(device=dev.index, samplerate=self.rate, channels=self.channels,
                                      dtype="float32", blocksize=int(self.rate * self.block_ms / 1000),
                                      latency="low", callback=self._callback, extra_settings=extra)
        self._stream.start()
        log.info("mic%d opened: %s @ %d Hz, %d ch", self.mic_id, dev.name, self.rate, self.channels)

    def start(self) -> None:
        self._open()
        self._monitor = threading.Thread(target=self._watch, name=f"mic{self.mic_id}-monitor", daemon=True)
        self._monitor.start()

    def _watch(self) -> None:
        """Detect a lost device and try to reopen it every 2 s."""
        while not self._stop.wait(0.5):
            s = self._stream
            if s is not None and s.active:
                continue
            if not self.lost:
                self.lost = True
                self.stats.inc(f"mic{self.mic_id}.lost")
                log.error("mic%d stream stopped (device lost?)", self.mic_id)
                if self.bus:
                    self.bus.publish(StatusEvent("mic_lost", f"Microphone disconnected: {self.device_name or 'default'}",
                                                 "warning", {"mic_id": self.mic_id}))
            try:
                if s is not None:
                    s.close(ignore_errors=True)
                self._stream = None
                import sounddevice as sd
                sd._terminate()        # refresh PortAudio's device list
                sd._initialize()
                self._open()
                self.lost = False
                self.stats.inc(f"mic{self.mic_id}.reconnected")
                if self.bus:
                    self.bus.publish(StatusEvent("mic_reconnected", "Microphone reconnected", "info",
                                                 {"mic_id": self.mic_id}))
            except Exception as e:
                log.warning("mic%d reopen failed: %s", self.mic_id, e)
                self._stop.wait(1.5)

    def stop(self) -> None:
        self._stop.set()
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        self.q.put(EOF)


class FileSource:
    """Pushes a WAV file as 20 ms blocks into a queue (blocking put: files never drop audio)."""

    def __init__(self, mic_id: int, path: Path | str, realtime: bool = False, block_ms: int = 20,
                 queue_blocks: int = 400, audio: np.ndarray | None = None):
        from src.audio.wavio import load_wav_16k_mono
        self.mic_id = mic_id
        self.audio = audio if audio is not None else load_wav_16k_mono(path)
        self.rate = 16000
        self.channels = 1
        self.realtime = realtime
        self.block = int(16000 * block_ms / 1000)
        self.q: queue.Queue = queue.Queue(maxsize=queue_blocks)
        self._stop = threading.Event()
        self._t: threading.Thread | None = None
        self._pause_at: int | None = None
        self.paused = threading.Event()      # set when the feeder reached the pause point
        self._resume = threading.Event()

    @property
    def duration(self) -> float:
        return len(self.audio) / 16000

    def pause_at(self, seconds: float) -> None:
        """Test hook: stop feeding at `seconds` until resume() (e.g. to switch language mid-file)."""
        self._pause_at = int(seconds * 16000)

    def resume(self) -> None:
        self._resume.set()

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name=f"file{self.mic_id}", daemon=True)
        self._t.start()

    def _run(self) -> None:
        t0 = time.perf_counter()
        for i in range(0, len(self.audio), self.block):
            if self._stop.is_set():
                break
            if self._pause_at is not None and i >= self._pause_at:
                self._pause_at = None
                self.paused.set()
                self._resume.wait()
            if self.realtime:
                due = t0 + i / 16000
                d = due - time.perf_counter()
                if d > 0:
                    time.sleep(d)
            self.q.put((self.audio[i:i + self.block], time.time()))
        self.q.put(EOF)

    def stop(self) -> None:
        self._stop.set()
