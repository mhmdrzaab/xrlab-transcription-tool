"""Silero VAD (v5 ONNX) via onnxruntime, 16 kHz, 512-sample frames (32 ms)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from src import paths

SR = 16000
FRAME = 512
CONTEXT = 64


class SileroVAD:
    def __init__(self, model_path: Path = paths.SILERO_VAD_FILE):
        import onnxruntime as ort
        if not Path(model_path).is_file():
            raise FileNotFoundError(f"Silero VAD model missing: {model_path} (run setup.bat)")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(str(model_path), sess_options=opts,
                                          providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, CONTEXT), dtype=np.float32)

    def frame_prob(self, frame: np.ndarray) -> float:
        """Speech probability for exactly one 512-sample float32 frame at 16 kHz."""
        if frame.shape != (FRAME,):
            raise ValueError(f"VAD frame must be {FRAME} samples, got {frame.shape}")
        x = np.concatenate([self._context, frame.astype(np.float32)[None, :]], axis=1)
        out, self._state = self._sess.run(
            None, {"input": x, "state": self._state, "sr": np.array(SR, dtype=np.int64)})
        self._context = x[:, -CONTEXT:]
        return float(out[0][0])

    def probs(self, audio: np.ndarray) -> np.ndarray:
        """Per-frame probabilities for a whole 16 kHz mono buffer (trailing partial frame dropped)."""
        n = len(audio) // FRAME
        return np.array([self.frame_prob(audio[i * FRAME:(i + 1) * FRAME]) for i in range(n)], dtype=np.float32)
