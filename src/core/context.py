"""Shared per-microphone state read by the tiers (language selection, committed-word boundary)."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class MicState:
    mic_id: int
    speaker: str
    source_language: str                 # applied at the next utterance boundary
    target_language: str | None          # None = translation off; applied to newly finalized segments
    # source_language "auto": detected per utterance among these, translated within the session pair
    auto_candidates: tuple = ()
    auto_pair: tuple | None = None       # (session spoken, session target)
    detected_language: str | None = None # last detected (auto), shown by the live line
    arrival_wall: Callable[[float], float | None] = lambda t: None
    # committed boundary of the current utterance chain (written by Tier 2, read by Tier 1)
    chain_utt: int = 0
    committed_end: float | None = None
    committed_tail: list[str] = field(default_factory=list)
    chain_boundary: float | None = None  # keep_until of the previous (cut) chunk
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class EngineContext:
    session_id: str
    mics: dict[int, MicState]
    stats: object
    bus: object
    gate: object
