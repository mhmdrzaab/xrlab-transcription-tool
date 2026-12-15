"""Minimal WAV loading to 16 kHz mono float32 (stdlib wave + soxr)."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

TARGET_SR = 16000


def load_wav_16k_mono(path: Path | str) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported sample width {sw} in {path}")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != TARGET_SR:
        import soxr
        x = soxr.resample(x, sr, TARGET_SR, quality="HQ")
    return np.ascontiguousarray(x, dtype=np.float32)
