"""TranscriptEvent (the single data contract) and an in-process pub/sub EventBus.

GUI, writer and future adapters (OSC / WebSocket / XR - NOT implemented) consume the same events.
"""
from __future__ import annotations

import itertools
import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Callable

log = logging.getLogger(__name__)

PROVISIONAL, CANONICAL = "provisional", "canonical"
TR_PENDING, TR_OK, TR_FAILED, TR_DISABLED = "pending", "ok", "failed", "disabled"


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    prob: float


@dataclass(frozen=True)
class TranscriptEvent:
    id: str
    session_id: str
    start: float                    # stream time (s since session start)
    end: float
    wall_time: float                # unix time the event (this revision) was produced
    speaker: str
    mic_id: int
    source_language: str
    source_text: str
    target_language: str | None
    translated_text: str | None
    translation_status: str         # pending | ok | failed | disabled
    stage: str                      # provisional | canonical
    is_final: bool
    confidence: float | None        # mean word probability from the model; None if unknown
    words: tuple[Word, ...] = ()
    stable_words: int = 0           # provisional only: words[:stable_words] are stable
    revision: int = 0               # increments when the same id is re-published (translation update)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["words"] = [asdict(w) for w in self.words]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TranscriptEvent":
        d = dict(d)
        d["words"] = tuple(Word(**w) for w in d.get("words", ()))
        return cls(**d)

    def evolve(self, **changes) -> "TranscriptEvent":
        return replace(self, revision=self.revision + 1, wall_time=time.time(), **changes)


@dataclass(frozen=True)
class StatusEvent:
    """Non-transcript notifications (mic lost, overflow, CPU fallback, ...)."""
    kind: str
    message: str
    level: str = "warning"          # info | warning | error | fatal
    data: dict = field(default_factory=dict)
    wall_time: float = field(default_factory=time.time)


_seq = itertools.count(1)


def new_event_id(session_id: str) -> str:
    return f"{session_id}-{next(_seq):06d}-{uuid.uuid4().hex[:6]}"


class EventBus:
    """Synchronous in-process pub/sub. Subscribers must be fast (enqueue and return).

    A failing subscriber never breaks publishing; its error is logged and counted.
    """

    def __init__(self) -> None:
        self._subs: list[tuple[type | None, Callable]] = []
        self._lock = threading.Lock()
        self.subscriber_errors = 0
        self.published = 0

    def subscribe(self, callback: Callable, event_type: type | None = None) -> Callable[[], None]:
        entry = (event_type, callback)
        with self._lock:
            self._subs.append(entry)

        def unsubscribe():
            with self._lock:
                if entry in self._subs:
                    self._subs.remove(entry)
        return unsubscribe

    def publish(self, event) -> None:
        with self._lock:
            subs = list(self._subs)
            self.published += 1
        for et, cb in subs:
            if et is not None and not isinstance(event, et):
                continue
            try:
                cb(event)
            except Exception:
                with self._lock:
                    self.subscriber_errors += 1
                log.exception("EventBus subscriber %r failed on %s", cb, type(event).__name__)
