"""The UI's only window into the engine: `EngineBackend` (real pipeline) or `SimBackend` (scripted demo).

Everything reaches the GUI thread through Qt signals (queued across threads). The UI never touches
engine internals and never blocks on them. The backend reads the shared `config.Settings` object
(speakers, languages); the UI edits it and calls `apply_languages()` / `rename_speaker()`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

# app states
LOADING, READY, CALIBRATING, RECORDING, STOPPING, TESTING, ERROR = (
    "loading", "ready", "calibrating", "recording", "stopping", "testing", "error")


@dataclass
class Metrics:
    """Only measured values; None means unknown and is shown as '—'."""
    gpu_name: str | None = None
    vram_used_gb: float | None = None
    device: str | None = None            # "cuda" | "cpu" (cpu -> "CPU mode, slow" badge)
    live_latency_s: float | None = None
    final_latency_s: float | None = None
    saved_at: float | None = None        # unix time of last fsync
    words: int = 0
    session_folder: str | None = None
    counters: dict = field(default_factory=dict)


@dataclass
class MicInfo:
    mic_id: int
    device_name: str                     # human label of the source
    speaker: str
    source_language: str
    target_language: str | None


@dataclass
class Readiness:
    microphone: bool | None = None
    gpu: bool | None = None
    models: bool | None = None
    detail: dict = field(default_factory=dict)


class Backend(QObject):
    transcript = Signal(object)              # TranscriptEvent (any revision)
    status = Signal(object)                  # StatusEvent -> toasts
    state_changed = Signal(str)              # see states above
    loading_step = Signal(str, int, int)     # label, step index (0-based), total
    levels = Signal(object)                  # dict mic_id -> (rms_db, peak_db)
    metrics = Signal(object)                 # Metrics
    readiness = Signal(object)               # Readiness
    mics_changed = Signal(list)              # list[MicInfo]
    session_started = Signal(float)          # unix time of stream t=0 (for wall-clock timestamps)
    diagnostic_done = Signal(str)            # human-readable diagnostic report

    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings

    def attach(self, settings) -> None:
        self.settings = settings

    # --- commands (override) ---
    def startup(self) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def shutdown(self) -> None: ...
    def apply_languages(self) -> None: ...
    def rename_speaker(self, mic_id: int, name: str) -> None: ...
    def retry_translation(self, event_id: str) -> None: ...
    def recalibrate(self) -> None: ...
    def test_inputs(self, on: bool) -> None: ...
    def run_diagnostic(self) -> None: ...

    def rejected_entries(self) -> list[dict]:
        return []

    def input_devices(self) -> list[dict]:
        """[{name, channels, rate, default}]"""
        return []

    def programs(self) -> list[dict]:
        """[{pid, exe, title}] running programs that can be captured."""
        return []

    def mic_infos(self) -> list[MicInfo]:
        s = self.settings
        if s is None:
            return []
        out = []
        for i, sp in enumerate(s.speakers):
            out.append(MicInfo(i, source_label(sp), sp.name, s.speaker_language(i), s.speaker_target(i)))
        return out


def source_label(sp) -> str:
    if sp.source == "system":
        return "System audio"
    if sp.source == "app":
        return sp.app_exe or "Program"
    name = sp.device or "System default microphone"
    return f"{name} · channel {sp.channel + 1}" if sp.channel is not None else name


def language_note(settings, i: int) -> str:
    """'Deutsch -> English', 'Auto-detect (Deutsch / English) -> the other language', '... not translated'."""
    from src import languages
    import config
    lang, tgt = settings.speaker_language(i), settings.speaker_target(i)
    if lang == config.LANG_AUTO:
        names = " / ".join(l.native_name for l in languages.all_languages())
        if tgt == config.TARGET_AUTO:
            return f"Auto-detect · translated into the other language ({names.replace(' / ', ' ⇄ ')})"
        return f"Auto-detect ({names})" + (f" → {languages.get(tgt).native_name}" if tgt else " · not translated")
    name = languages.get(lang).native_name
    return f"{name} → {languages.get(tgt).native_name}" if tgt else f"{name} · not translated"
