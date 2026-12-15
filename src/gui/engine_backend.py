"""EngineBackend: the real pipeline behind the UI.

Threads: model loading, pipeline start/stop and diagnostics run on worker threads; engine events reach
the GUI through Qt signals (auto-queued across threads). Levels (20 Hz) and metrics (1 Hz) are polled
on the GUI thread from plain numeric attributes (no locks, no blocking).
"""
from __future__ import annotations

import logging
import shutil
import threading
import time

import numpy as np
from PySide6.QtCore import QTimer, Signal

from src import languages, paths
from src.core.events import CANONICAL, StatusEvent, TranscriptEvent
from src.gui.backend import (CALIBRATING, ERROR, LOADING, READY, RECORDING, STOPPING, TESTING, Backend, Metrics,
                             Readiness)

log = logging.getLogger(__name__)
CALIBRATE_S = 2.0
LOW_DISK_GB = 2.0


class EngineBackend(Backend):
    _stopped = Signal()
    _loaded = Signal()
    _started = Signal(float)
    _start_failed = Signal(str)

    def __init__(self, settings):
        super().__init__(settings)
        self._stopped.connect(self._on_stopped)
        self._loaded.connect(self._on_loaded)
        self._started.connect(self._on_started)
        self._start_failed.connect(self._on_start_failed)
        self.models = None
        self.pipeline = None
        self.state = LOADING
        self._events: dict[str, TranscriptEvent] = {}
        self._gpu_name: str | None = None
        self._nvml = None
        self._last_counters: dict = {}
        self._low_disk_warned = False
        self._stop_requested = False
        self._test = None
        self._levels_t = QTimer(self, interval=50)
        self._levels_t.timeout.connect(self._poll_levels)
        self._metrics_t = QTimer(self, interval=1000)
        self._metrics_t.timeout.connect(self._poll_metrics)
        self._calib_t = QTimer(self, singleShot=True)
        self._calib_t.timeout.connect(self._calibrated)

    def _set_state(self, s: str):
        self.state = s
        self.state_changed.emit(s)

    def _status(self, kind, msg, level="warning"):
        self.status.emit(StatusEvent(kind, msg, level))

    # ------------------------------------------------------------------ startup
    def startup(self) -> None:
        self._set_state(LOADING)
        # Import the heavy modules on the GUI thread first (about 2 s). Importing them on the loader thread
        # while the GUI thread spins its event loop can starve the loader (measured: no progress in 60 s).
        import ctranslate2  # noqa: F401
        import faster_whisper  # noqa: F401
        import pynvml  # noqa: F401
        import transformers  # noqa: F401
        from src.core import pipeline  # noqa: F401
        from src.translation import ctranslate_engine  # noqa: F401
        threading.Thread(target=self._load, name="model-loader", daemon=True).start()

    def _load(self):
        steps = ["Checking GPU…", "Loading live model…", "Loading accurate model…", "Loading translator…",
                 "Checking inputs…"]
        n = len(steps)
        detail = {}
        try:
            self.loading_step.emit(steps[0], 0, n)
            import ctranslate2
            import pynvml
            from src.runtime_env import register_cuda_dll_dirs
            register_cuda_dll_dirs()
            pynvml.nvmlInit()
            self._nvml = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(self._nvml)
            self._gpu_name = name.decode() if isinstance(name, bytes) else name
            if ctranslate2.get_cuda_device_count() < 1:
                raise RuntimeError("CUDA is not available to CTranslate2")
            detail["gpu"] = f"{self._gpu_name.replace('NVIDIA GeForce ', '')} · CUDA float16"
            from src.core.pipeline import Models
            from src.engine.whisper import load_whisper
            self.loading_step.emit(steps[1], 1, n)
            live = load_whisper(paths.WHISPER_LIVE)
            self.loading_step.emit(steps[2], 2, n)
            canonical = load_whisper(paths.WHISPER_CANONICAL)
            self.models = Models(live, canonical)
            self.loading_step.emit(steps[3], 3, n)
            s = self.settings
            for i in range(len(s.speakers)):
                src, tgt = s.speaker_language(i), s.speaker_target(i)
                for a, b in self._directions(src, tgt):
                    self._preload_translator(a, b)
            names = ["large-v3-turbo", "large-v3"] + sorted(self.models.translation_cache)
            detail["models"] = " · ".join(names)
        except Exception as e:
            log.exception("startup failed")
            self.readiness.emit(Readiness(None, False, False, {"gpu": str(e)}))
            self.status.emit(StatusEvent("fatal", f"Could not start the recognition engine on the GPU:\n{e}\n\n"
                                         "The app does not fall back to the CPU. Run start.bat --diagnostic.",
                                         "fatal"))
            self._set_state(ERROR)
            return
        self.loading_step.emit(steps[4], 4, n)
        devs = self.input_devices()
        mic_ok = bool(devs) or any(sp.source != "mic" for sp in self.settings.speakers)
        detail["microphone"] = (", ".join(sorted({sp.name for sp in self.settings.speakers})) + " · "
                                + (devs[0]["name"] if devs else "no microphone")) if devs else "no microphone found"
        self.readiness.emit(Readiness(mic_ok, True, True, detail))
        self.mics_changed.emit(self.mic_infos())
        self._loaded.emit()                  # finish on the GUI thread: QTimers can only start there

    def _on_loaded(self):
        self._metrics_t.start()
        self._poll_metrics()
        self._set_state(READY)

    def _directions(self, src, tgt):
        """Translation directions a speaker can need (auto language/target: every direction of the pair)."""
        from src import languages
        from src.engine import langdetect
        if not tgt:
            return []
        srcs = [l.code for l in languages.all_languages()] if src == langdetect.AUTO else [src]
        out = []
        for a in srcs:
            b = (langdetect.resolve_target(a, tgt, self.settings.session_pair(), [l.code for l in languages.all_languages()])
                 if tgt == langdetect.AUTO else tgt)
            if b and b != a:
                out.append((a, b))
        return out

    def _preload_translator(self, src: str, tgt: str):
        from src.core.translation_worker import choose_spec
        from src.translation.ctranslate_engine import CTranslateEngine
        spec = choose_spec(src, tgt, self.settings.language.translation_engine.get(f"{src}>{tgt}"))
        if spec and spec.dir_name not in self.models.translation_cache:
            self.models.translation_cache[spec.dir_name] = CTranslateEngine(spec)

    # ------------------------------------------------------------------ session
    def start(self) -> None:
        if self.state not in (READY,) or self.models is None:
            return
        if self._test:
            self.test_inputs(False)
        self._set_state(CALIBRATING)          # immediate feedback; the pipeline is built off the GUI thread

        def work():
            try:
                self._build_pipeline()        # VAD models, session folder, opening devices / loopback
            except Exception as e:
                log.exception("start failed")
                self.pipeline = None
                self._start_failed.emit(str(e))
                return
            self._started.emit(time.time())
        threading.Thread(target=work, name="session-start", daemon=True).start()

    def _on_started(self, wall: float):
        self.session_started.emit(wall)
        self._levels_t.start()
        self._calib_t.start(int(CALIBRATE_S * 1000) + 100)
        if self._stop_requested:
            self._stop_requested = False
            self.stop()

    def _on_start_failed(self, msg: str):
        self._status("start_failed", f"Could not start listening: {msg}", "error")
        self._set_state(READY)

    def _build_pipeline(self):
        from src.audio.sources import SourceFactory
        from src.core.events import EventBus
        from src.core.pipeline import MicSpec, Pipeline
        from src.engine.segmenter import SegmenterConfig
        s = self.settings
        bus = EventBus()
        factory = SourceFactory(None, bus)
        self.source_factory = factory          # the GUI reads the crosstalk gate state from its streams
        specs = []
        for i, sp in enumerate(s.speakers):
            src = factory.make(i, sp)
            calib = CALIBRATE_S if sp.source == "mic" else 0.0
            specs.append(MicSpec(i, src, sp.name, s.speaker_language(i), s.speaker_target(i), pair=s.session_pair(),
                                 calibrate_s=calib,
                                 floor_db=None if sp.source == "mic" else -70.0))
        from src.gui.backend import source_label
        info = {"speakers": [{"mic_id": i, "name": sp.name, "source": source_label(sp), "source_kind": sp.source,
                              "channel": None if sp.channel is None else sp.channel + 1,
                              "language": s.speaker_language(i), "target": s.speaker_target(i)}
                             for i, sp in enumerate(s.speakers)],
                "gpu": self._gpu_name,
                "translation_engines": dict(s.language.translation_engine) or "default (Opus-MT)"}
        p = Pipeline(self.models, specs, session_root=s.sessions_path, save_raw_audio=s.audio.save_raw_audio,
                     seg_cfg=SegmenterConfig.from_settings(s.vad), gate_margin_db=s.vad.noise_gate_margin_db,
                     engine_prefs=s.language.translation_engine, bus=bus, session_title=s.session_title,
                     session_info=info)
        factory.stats = p.stats
        for spec in specs:
            if hasattr(spec.source, "stats"):
                spec.source.stats = p.stats
        for st in factory.streams.values():
            st.stats = p.stats
        bus.subscribe(self._on_engine_event)
        self._events.clear()
        self._last_counters = {}
        self.pipeline = p
        try:
            p.start()                    # opens devices; raises if one is missing
        except Exception:
            p.stop()                     # release whatever was opened; the session folder keeps the log
            raise

    def _on_engine_event(self, ev):      # engine threads -> Qt signal (queued to the GUI thread)
        if isinstance(ev, TranscriptEvent):
            if ev.stage == CANONICAL:
                self._events[ev.id] = ev
            self.transcript.emit(ev)
        elif isinstance(ev, StatusEvent):
            self.status.emit(ev)

    def _calibrated(self):
        if self.state == CALIBRATING:
            self._set_state(RECORDING)

    def stop(self) -> None:
        if self.state == CALIBRATING and self.pipeline is None:
            self._stop_requested = True        # still starting: stop as soon as the pipeline is up
            return
        if self.pipeline is None or self.state not in (CALIBRATING, RECORDING):
            return
        self._calib_t.stop()
        self._set_state(STOPPING)
        p = self.pipeline

        def work():
            try:
                summary = p.stop()
                log.info("session stopped: %s", summary.get("session_folder"))
            except Exception as e:
                log.exception("stop failed")
                self.status.emit(StatusEvent("stop_failed", f"Problem while finishing the session: {e}", "error"))
            self._stopped.emit()             # finish on the GUI thread (QTimers belong to it)
        threading.Thread(target=work, name="session-stop", daemon=True).start()

    def _on_stopped(self):
        self._levels_t.stop()
        self._poll_metrics()                 # final "Saved hh:mm:ss" / word count
        self._set_state(READY)

    def shutdown(self) -> None:
        self._metrics_t.stop()
        self._levels_t.stop()
        if self._test:
            self.test_inputs(False)
        if self.pipeline is not None and self.state in (CALIBRATING, RECORDING):
            self.pipeline.stop()
        # release GPU memory (models + translators); otherwise it stays allocated until the process exits
        self.pipeline = None
        self.models = None
        import gc
        gc.collect()

    # ------------------------------------------------------------------ live controls
    def apply_languages(self) -> None:
        s = self.settings
        if self.pipeline is not None and self.state in (CALIBRATING, RECORDING):
            for i in range(len(s.speakers)):
                if i in self.pipeline.mic_states:
                    ms = self.pipeline.mic_states[i]
                    lang, tgt = s.speaker_language(i), s.speaker_target(i)
                    self.pipeline.set_pair(i, s.session_pair())
                    if ms.source_language != lang:
                        self.pipeline.set_source_language(i, lang)
                    self.pipeline.set_target_language(i, tgt)
        self.mics_changed.emit(self.mic_infos())

    def rename_speaker(self, mic_id: int, name: str) -> None:
        if self.pipeline is not None and mic_id in self.pipeline.mic_states:
            self.pipeline.mic_states[mic_id].speaker = name
        self.mics_changed.emit(self.mic_infos())

    def retry_translation(self, event_id: str) -> None:
        ev = self._events.get(event_id)
        if ev is not None and self.pipeline is not None:
            self.pipeline.translator.retry(ev)

    def recalibrate(self) -> None:
        if self.pipeline is None or self.state != RECORDING:
            self._status("calibrate", "Start listening first; the room noise is measured at every start.", "info")
            return
        for proc in self.pipeline.processors:
            proc.recalibrate(CALIBRATE_S)
        self._status("calibrating", "Measuring room noise… stay quiet for two seconds", "info")

    # ------------------------------------------------------------------ polling (GUI thread)
    def _poll_levels(self):
        src = self.pipeline.processors if self.pipeline is not None else (self._test or [])
        out = {}
        for p in src:
            out[p.mic_id] = (p.level_rms_db, 20 * np.log10(max(p.level_peak, 1e-6)))
        if out:
            self.levels.emit(out)

    def _poll_metrics(self):
        m = Metrics(gpu_name=self._gpu_name, device="cuda" if self.models else None)
        if self._nvml is not None:
            try:
                import pynvml
                m.vram_used_gb = pynvml.nvmlDeviceGetMemoryInfo(self._nvml).used / 2**30
            except Exception:
                m.vram_used_gb = None
        p = self.pipeline
        if p is not None:
            with p.stats._lock:
                prev = list(p.stats.samples.get("preview_latency_s", []))[-30:]
                fin = list(p.stats.samples.get("final_latency_s", []))[-20:]
                counters = dict(p.stats.counters)
            m.live_latency_s = float(np.median(prev)) if prev else None
            m.final_latency_s = float(np.median(fin)) if fin else None
            m.counters = counters
            if p.writer is not None:
                m.saved_at = p.writer.last_saved
                m.words = p.writer.word_count
            if p.session is not None:
                m.session_folder = str(p.session.folder)
            self._check_counters(counters)
            try:
                free = shutil.disk_usage(self.settings.sessions_path).free / 2**30
                if free < LOW_DISK_GB and not self._low_disk_warned:
                    self._low_disk_warned = True
                    self._status("low_disk", f"Low disk space: {free:.1f} GB left for sessions")
            except OSError:
                pass
        self.metrics.emit(m)

    def _check_counters(self, c: dict):
        def grew(key_pred):
            now = sum(v for k, v in c.items() if key_pred(k))
            before = sum(v for k, v in self._last_counters.items() if key_pred(k))
            return now - before
        n = grew(lambda k: "overflow" in k)
        if n > 0:
            self._status("overflow", f"Audio buffer overflow: {n} blocks dropped (counted in Diagnostics)")
        n = grew(lambda k: k in ("tier2.errors", "tier1.errors"))
        if n > 0:
            self._status("engine_error", f"Recognition error on {n} chunk(s); see session.log", "error")
        self._last_counters = dict(c)

    # ------------------------------------------------------------------ inputs / tools
    def input_devices(self) -> list[dict]:
        try:
            from src.audio.sources import describe_inputs
            return describe_inputs()
        except Exception as e:
            log.warning("device listing failed: %s", e)
            return []

    def programs(self) -> list[dict]:
        try:
            from src.audio.process_loopback import AVAILABLE, list_audio_programs
            return list_audio_programs() if AVAILABLE else []
        except Exception as e:
            log.warning("program listing failed: %s", e)
            return []

    def test_inputs(self, on: bool) -> None:
        """Meters only: opens every speaker's source, no transcription, nothing saved."""
        if on and self.state != READY:
            return
        if not on:
            for proc in self._test or []:
                proc.source.stop()
            self._test = None
            self._levels_t.stop()
            if self.state == TESTING:
                self._set_state(READY)
            return
        from src.audio.sources import SourceFactory
        factory = SourceFactory()
        self.source_factory = factory
        procs = []
        try:
            for i, sp in enumerate(self.settings.speakers):
                src = factory.make(i, sp)
                src.start()
                procs.append(_LevelOnly(src))
        except Exception as e:
            for p in procs:
                p.source.stop()
            self._status("test_failed", f"Input test failed: {e}", "error")
            return
        self._test = procs
        self._levels_t.start()
        self._set_state(TESTING)

    def run_diagnostic(self) -> None:
        def work():
            lines = []
            from src.diagnostics.diagnostic import Diagnostic
            d = Diagnostic(mic_probe=False, out=lines.append, preloaded=self.models)
            d.run()
            self.diagnostic_done.emit("\n".join(lines))
        threading.Thread(target=work, name="diagnostic", daemon=True).start()

    def rejected_entries(self) -> list[dict]:
        return list(self.pipeline.rejected.entries) if self.pipeline is not None else []


class _LevelOnly:
    """Input test: reads a source and keeps only level meters (runs on its own thread)."""

    def __init__(self, source):
        self.source = source
        self.mic_id = source.mic_id
        self.level_rms_db = -120.0
        self.level_peak = 0.0
        threading.Thread(target=self._run, daemon=True, name=f"level{self.mic_id}").start()

    def _run(self):
        from src.audio.capture import EOF
        while True:
            item = self.source.q.get()
            if item is EOF:
                return
            block = item[0]
            if len(item) > 2 and item[2] != 1.0:     # input test meters show the crosstalk gate too
                block = block * np.float32(item[2])
            x = block.mean(axis=1) if block.ndim == 2 else block
            if x.size:
                self.level_rms_db = float(10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-12))
                self.level_peak = float(np.abs(x).max())
