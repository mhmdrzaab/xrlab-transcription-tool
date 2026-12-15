"""Thread-safe counters and latency samples. Everything dropped, rejected or overflowed is counted here."""
from __future__ import annotations

import threading
from collections import defaultdict, deque
from functools import partial

import numpy as np

MAX_SAMPLES = 50_000   # per metric; bounded so multi-hour sessions do not grow memory


class Stats:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.samples: dict[str, deque] = defaultdict(partial(deque, maxlen=MAX_SAMPLES))

    def inc(self, name: str, n: int = 1) -> None:
        with self._lock:
            self.counters[name] += n

    def sample(self, name: str, value: float) -> None:
        with self._lock:
            self.samples[name].append(float(value))

    def get(self, name: str) -> int:
        with self._lock:
            return self.counters.get(name, 0)

    def snapshot(self) -> dict:
        with self._lock:
            return {"counters": dict(self.counters),
                    "latency": {k: percentiles(list(v)) for k, v in self.samples.items()}}


def percentiles(values) -> dict:
    if not values:
        return {"n": 0, "p50": None, "p90": None, "p99": None, "max": None}
    a = np.asarray(values)
    return {"n": int(a.size), "p50": round(float(np.percentile(a, 50)), 3),
            "p90": round(float(np.percentile(a, 90)), 3), "p99": round(float(np.percentile(a, 99)), 3),
            "max": round(float(a.max()), 3)}
