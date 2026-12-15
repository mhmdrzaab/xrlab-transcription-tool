"""Streaming high-quality resampling (soxr) from the device's native rate to 16 kHz mono float32."""
from __future__ import annotations

import numpy as np

TARGET_SR = 16000


class StreamResampler:
    def __init__(self, in_rate: int, out_rate: int = TARGET_SR):
        self.in_rate = int(in_rate)
        self.out_rate = out_rate
        self._rs = None
        if self.in_rate != out_rate:
            import soxr
            self._rs = soxr.ResampleStream(self.in_rate, out_rate, 1, dtype="float32", quality="HQ")

    def process(self, block: np.ndarray, last: bool = False) -> np.ndarray:
        """block: (n,) or (n, channels) float32 at in_rate. Returns mono float32 at 16 kHz."""
        x = block.mean(axis=1) if block.ndim == 2 else block
        x = np.ascontiguousarray(x, dtype=np.float32)
        if self._rs is None:
            return x
        return self._rs.resample_chunk(x, last=last)
