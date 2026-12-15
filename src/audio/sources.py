"""Audio sources for speakers: hardware channels, one program, or the whole system.

- DeviceStream: ONE stream per physical device at its native rate with ALL its channels
  (e.g. a DJI Mic 3 receiver exposing 4 channels; opened through WDM-KS when WASAPI only offers a
  mixed stereo version of it, see devices.py). The PortAudio callback only copies each tap's
  channel slice into that tap's bounded queue; overflow is counted.
- ChannelTap: one speaker's view of a DeviceStream (one channel, or a mix of all channels).
- ProcessLoopbackCapture (process_loopback.py): one program's audio, or everything except this app.

All sources share the contract: .q of (block, wall_time[, gain]) / EOF, .rate, .channels, .mic_id, start(),
stop(). `gain` (device channels only) is the crosstalk gate's target gain for that block (1.0 = open).
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from src.audio import devices
from src.audio.monitor import MONITOR
from src.core.events import StatusEvent

log = logging.getLogger(__name__)
MAX_DEVICE_CHANNELS = 8


class CrosstalkSettings:
    """Live settings of the crosstalk gate (changed from the GUI / phone while running; read per block)."""
    enabled = True
    margin_db = 8.0         # a channel stays open while it is within this many dB of the loudest channel (strength 7)
    atten_db = 30.0         # how much quieter a suppressed channel becomes (not fully muted: no clicks)
    floor_db = -58.0        # below this nobody is talking: no gating at all
    hold_s = 0.12           # an open channel stays open this long after its speaker drops (tuned 2026-11-18 on
    #                         a DJI Mic 3 recording: 0.35 s let 7 s of bleed through in sentence-long pieces, 0.12 s none)
    release_db_s = 60.0     # how fast a channel's level may fall (dB per second) - bridges dips inside words


CROSSTALK = CrosstalkSettings()


def strength_to_margin(strength: int) -> float:
    """1 (gentle: keep mics open within 20 dB of the loudest) .. 10 (strong: within 3 dB). 6 -> 10 dB."""
    return max(3.0, 22.0 - 2.0 * int(strength))


def set_crosstalk(enabled: bool, strength: int) -> None:
    CROSSTALK.enabled = bool(enabled)
    CROSSTALK.margin_db = strength_to_margin(strength)


class CrosstalkGate:
    """Clip-on mics hear each other: when one person speaks, the other transmitters pick up the same
    voice 10-25 dB quieter, and each would be transcribed as its own speaker. Per block, every channel of
    one receiver is compared with the loudest one; channels clearly quieter than it carry only the other
    person's voice and are lowered by `atten_db` before speech detection. Two people really speaking at
    once are both loud, so both stay open. Only audio for transcription is gated - recordings stay raw."""

    def __init__(self, channels: list[int], settings: CrosstalkSettings = CROSSTALK):
        self.channels = list(channels)
        self.s = settings
        self.env = {c: -120.0 for c in self.channels}     # level envelope per channel (dB)
        self.open_until = {c: 0.0 for c in self.channels}
        self.gain = {c: 1.0 for c in self.channels}
        self.suppressed = {c: False for c in self.channels}

    def update(self, block: np.ndarray, now: float, rate: int = 48000) -> dict[int, float]:
        """block: frames x channels. Returns the target gain per gated channel for this block."""
        s = self.s
        if not s.enabled or len(self.channels) < 2:
            for c in self.channels:
                self.gain[c], self.suppressed[c] = 1.0, False
            return self.gain
        dt = block.shape[0] / float(rate or 48000) if block.shape[0] else 0.02
        for c in self.channels:
            x = block[:, c]
            lvl = float(10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-12))
            # fast attack, ~60 dB/s release: a voice keeps its channel open through short dips
            self.env[c] = max(lvl, self.env[c] - s.release_db_s * dt)
        loud = max(self.env.values())
        closed = 10 ** (-s.atten_db / 20.0)
        for c in self.channels:
            # in pauses (nobody above the floor) the decision is kept, not reset: re-opening every mic in
            # each gap between words let the other mics through at the start of every phrase (measured)
            if loud >= s.floor_db and self.env[c] >= loud - s.margin_db:
                self.open_until[c] = now + s.hold_s
            is_open = loud < s.floor_db or now <= self.open_until[c]   # silence: nothing to separate
            self.gain[c] = 1.0 if is_open else closed
            self.suppressed[c] = not is_open
        return self.gain


class DeviceStream:
    def __init__(self, device_name: str | None, stats=None, bus=None, block_ms: int = 20):
        self.device_name = device_name
        self.stats = stats
        self.bus = bus
        self.block_ms = block_ms
        self.taps: list["ChannelTap"] = []
        self.device: devices.InputDevice | None = None
        self.rate = 0
        self.channels = 0
        self._stream = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._monitor: threading.Thread | None = None
        self.lost = False
        self.gate: CrosstalkGate | None = None

    # ---- callback thread: copy slices into tap queues (+ the crosstalk gain), nothing else ----
    def _callback(self, indata, frames, time_info, status):
        if status and self.stats:
            self.stats.inc("device.portaudio_status")
        now = time.time()
        chans = sorted({t.channel for t in self.taps if t.channel is not None and t.channel < indata.shape[1]})
        if self.gate is None or self.gate.channels != chans:
            self.gate = CrosstalkGate(chans)
        gains = self.gate.update(indata, now, self.rate)
        if MONITOR.enabled:                     # mic amplification (live output), never allowed to break capture
            try:
                MONITOR.push(indata, gains, chans, self.rate)
            except Exception:
                if self.stats:
                    self.stats.inc("monitor.errors")
        for tap in self.taps:
            if tap.channel is None or tap.channel >= indata.shape[1]:
                block, g = indata.copy(), 1.0
            else:
                block, g = indata[:, tap.channel].copy(), gains.get(tap.channel, 1.0)
            try:
                tap.q.put_nowait((block, now, g))
            except queue.Full:
                if self.stats:
                    self.stats.inc(f"mic{tap.mic_id}.capture_overflow_blocks")

    def _open(self) -> None:
        import sounddevice as sd
        dev = devices.resolve(self.device_name, devices.list_input_devices())
        if dev is None:
            raise RuntimeError(f"Input device not found: {self.device_name or 'system default'}")
        self.device = dev
        self.rate = dev.native_rate
        self.channels = min(dev.max_channels, MAX_DEVICE_CHANNELS)
        extra = sd.WasapiSettings(exclusive=False) if "WASAPI" in dev.hostapi else None
        self._stream = sd.InputStream(device=dev.index, samplerate=self.rate, channels=self.channels,
                                      dtype="float32", blocksize=int(self.rate * self.block_ms / 1000),
                                      latency="low", callback=self._callback, extra_settings=extra)
        self._stream.start()
        log.info("device opened: %s @ %d Hz, %d ch, %d taps", dev.name, self.rate, self.channels, len(self.taps))

    def add_tap(self, tap: "ChannelTap") -> None:
        with self._lock:
            self.taps.append(tap)
            if self._stream is None:
                self._open()
                self._monitor = threading.Thread(target=self._watch, name="device-monitor", daemon=True)
                self._monitor.start()
        if tap.channel is not None and tap.channel >= self.channels:
            msg = (f"{tap.label}: channel {tap.channel + 1} requested but the device has {self.channels}. "
                   "Using all channels mixed.")
            log.warning(msg)
            if self.bus:
                self.bus.publish(StatusEvent("channel_missing", msg, "warning", {"mic_id": tap.mic_id}))

    def remove_tap(self, tap: "ChannelTap") -> None:
        with self._lock:
            if tap in self.taps:
                self.taps.remove(tap)
            if not self.taps and self._stream is not None:
                self._stop.set()
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception as e:
                    log.warning("device close: %s", e)
                self._stream = None

    def _watch(self) -> None:
        """Detect a lost device (unplugged) and reopen it every 2 s."""
        while not self._stop.wait(0.5):
            s = self._stream
            if s is not None and s.active:
                continue
            if not self.lost:
                self.lost = True
                if self.stats:
                    self.stats.inc("device.lost")
                log.error("input device stopped: %s", self.device_name)
                if self.bus:
                    self.bus.publish(StatusEvent("mic_lost", f"Microphone disconnected: {self.device_name or 'default'}",
                                                 "warning", {"device": self.device_name}))
            try:
                import sounddevice as sd
                if s is not None:
                    s.close(ignore_errors=True)
                self._stream = None
                sd._terminate()
                sd._initialize()
                self._open()
                self.lost = False
                if self.stats:
                    self.stats.inc("device.reconnected")
                if self.bus:
                    self.bus.publish(StatusEvent("mic_reconnected", "Microphone reconnected", "info",
                                                 {"device": self.device_name}))
            except Exception as e:
                log.warning("reopen failed: %s", e)
                self._stop.wait(1.5)


class ChannelTap:
    def __init__(self, mic_id: int, stream: DeviceStream, channel: int | None, label: str = "",
                 queue_blocks: int = 400):
        self.mic_id = mic_id
        self.stream = stream
        self.channel = channel
        self.label = label or f"input {mic_id + 1}"
        self.q: queue.Queue = queue.Queue(maxsize=queue_blocks)
        self.channels = 1

    @property
    def rate(self) -> int:
        return self.stream.rate

    def start(self) -> None:
        self.stream.add_tap(self)
        if self.channel is None or self.channel >= self.stream.channels:
            self.channel = None
            self.channels = self.stream.channels

    def stop(self) -> None:
        from src.audio.capture import EOF
        self.stream.remove_tap(self)
        self.q.put(EOF)


class SourceFactory:
    """Builds one source per speaker; speakers on the same device share one DeviceStream."""

    def __init__(self, stats=None, bus=None):
        self.stats = stats
        self.bus = bus
        self.streams: dict[str | None, DeviceStream] = {}

    def make(self, mic_id: int, sp) -> object:
        if sp.source == "mic":
            st = self.streams.get(sp.device)
            if st is None:
                st = self.streams[sp.device] = DeviceStream(sp.device, self.stats, self.bus)
            return ChannelTap(mic_id, st, sp.channel, sp.name)
        from src.audio import process_loopback as pl
        if sp.source == "system":
            return pl.ProcessLoopbackCapture(mic_id, pl.self_pid(), pl.EXCLUDE_TREE, self.stats, self.bus,
                                             label="System audio")
        if sp.source == "app":
            pid = resolve_app_pid(sp.app_exe)
            if pid is None:
                raise RuntimeError(f"{sp.name}: program '{sp.app_exe}' is not running")
            return pl.ProcessLoopbackCapture(mic_id, pid, pl.INCLUDE_TREE, self.stats, self.bus,
                                             label=sp.app_exe or str(pid))
        raise ValueError(f"unknown source {sp.source!r}")


def resolve_app_pid(exe: str | None) -> int | None:
    if not exe:
        return None
    from src.audio.process_loopback import list_audio_programs
    for p in list_audio_programs():
        if p["exe"].lower() == exe.lower():
            return p["pid"]
    return None


def describe_inputs() -> list[dict]:
    """For the UI: every WASAPI input with its channel count."""
    return [{"name": d.name, "channels": min(d.max_channels, MAX_DEVICE_CHANNELS), "rate": d.native_rate,
             "default": d.is_default} for d in devices.list_input_devices()]
