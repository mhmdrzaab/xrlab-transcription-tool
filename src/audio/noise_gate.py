"""Energy gate before VAD: a frame may START an utterance only if it is above noise floor + margin."""
from __future__ import annotations

import numpy as np

ABS_FLOOR_DB = -70.0      # below this nothing is speech
MAX_FLOOR_DB = -35.0      # a calibration louder than this is clamped (someone was talking)


def frame_db(frame: np.ndarray) -> float:
    return float(10.0 * np.log10(np.mean(frame.astype(np.float64) ** 2) + 1e-12))


class NoiseGate:
    def __init__(self, margin_db: float = 6.0, floor_db: float | None = None):
        self.margin_db = margin_db
        self.floor_db = floor_db

    def calibrate(self, frame_dbs: list[float] | np.ndarray, percentile: float = 50.0) -> float:
        a = np.asarray(frame_dbs, dtype=np.float64)
        if a.size == 0:
            raise ValueError("calibration needs at least one frame")
        self.floor_db = float(min(np.percentile(a, percentile), MAX_FLOOR_DB))
        return self.floor_db

    @property
    def threshold_db(self) -> float:
        if self.floor_db is None:
            return ABS_FLOOR_DB
        return max(self.floor_db + self.margin_db, ABS_FLOOR_DB)

    def is_open(self, db: float) -> bool:
        return db >= self.threshold_db
