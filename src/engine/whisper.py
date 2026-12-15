"""Whisper model loading and the shared decode call (both tiers). GPU only, no silent CPU fallback."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from src import languages, paths
from src.core.events import Word
from src.engine.quality_gate import Candidate, QualityGate
from src.engine.segmenter import Chunk

log = logging.getLogger(__name__)


class ModelLoadError(RuntimeError):
    pass


def load_whisper(name: str, device: str = "cuda", compute_type: str = "float16"):
    from faster_whisper import WhisperModel
    d = paths.WHISPER_MODELS / name
    if not (d / "model.bin").is_file():
        raise ModelLoadError(f"Whisper model missing: {d} (run setup.bat)")
    try:
        t0 = time.perf_counter()
        m = WhisperModel(str(d), device=device, compute_type=compute_type, local_files_only=True)
        log.info("loaded whisper %s on %s/%s in %.1f s", name, device, compute_type, time.perf_counter() - t0)
        return m
    except Exception as e:  # surfaced to the caller/UI; never retried on CPU
        raise ModelLoadError(f"Could not load {name} on {device}: {e}") from e


@dataclass
class DecodeConfig:
    beam_size: int = 5
    temperature: tuple[float, ...] = (0.0, 0.2, 0.4)
    compression_ratio_threshold: float = 2.2      # also used by the quality gate
    log_prob_threshold: float = -1.0
    condition_on_previous_text: bool = False
    word_timestamps: bool = True

    def kwargs(self, language_code: str) -> dict:
        return dict(language=language_code, task="transcribe", beam_size=self.beam_size,
                    temperature=list(self.temperature),
                    compression_ratio_threshold=self.compression_ratio_threshold,
                    log_prob_threshold=self.log_prob_threshold,
                    no_speech_threshold=None,      # never let faster-whisper drop silently; our gate decides + logs
                    condition_on_previous_text=self.condition_on_previous_text,
                    initial_prompt=None, hotwords=None, vad_filter=False,
                    word_timestamps=self.word_timestamps)


TIER1_DECODE = DecodeConfig(beam_size=1, temperature=(0.0,))
TIER2_DECODE = DecodeConfig()


@dataclass
class DecodedSegment:
    words: list[Word]
    text: str
    accepted: bool
    reason: str | None


def decode(model, audio: np.ndarray, offset: float, language: str, cfg: DecodeConfig, gate: QualityGate,
           stage: str, mic_id: int, vad_chunk: Chunk | None) -> list[DecodedSegment]:
    """Transcribe audio and run every segment through the shared quality gate."""
    lang = languages.get(language)
    segs, _info = model.transcribe(audio, **cfg.kwargs(lang.whisper_code))
    out: list[DecodedSegment] = []
    for s in segs:
        start, end = offset + s.start, offset + s.end
        words = [Word(w.word, offset + w.start, offset + w.end, float(w.probability)) for w in (s.words or [])]
        if vad_chunk is not None:
            speech_ms = vad_chunk.speech_ms(start, end, thr=gate.cfg.speech_frame_vad)
            vad_mean = vad_chunk.mean_prob(start, end)
        else:
            speech_ms, vad_mean = (end - start) * 1000, 1.0
        cand = Candidate(text=s.text.strip(), language=language, stage=stage, mic_id=mic_id, start=start, end=end,
                         avg_logprob=float(s.avg_logprob), no_speech_prob=float(s.no_speech_prob),
                         compression_ratio=float(s.compression_ratio), speech_ms=speech_ms, vad_mean=vad_mean,
                         n_words=len(words))
        reason = gate.check(cand)
        if reason is None and vad_chunk is not None and words:
            # peak (not mean) VAD inside the word: Whisper often stretches edge words into the adjacent pause
            words = gate.trim_edge_words(words, lambda w: vad_chunk.peak_prob(w.start, w.end), stage, mic_id, language)
            if not words:
                reason = "edge_word_no_vad"
        out.append(DecodedSegment(words, cand.text, reason is None, reason))
    return out
