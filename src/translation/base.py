"""TranslationEngine interface. Engines work on language pairs from the registry."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class TranslationError(RuntimeError):
    pass


@dataclass(frozen=True)
class TranslationResult:
    text: str
    source_language: str
    target_language: str
    engine: str
    latency_s: float


class TranslationEngine(ABC):
    name: str = "base"

    @abstractmethod
    def supports(self, src: str, tgt: str) -> bool: ...

    @abstractmethod
    def translate(self, texts: list[str], src: str, tgt: str) -> list[TranslationResult]:
        """Translate finalized sentences. Raises TranslationError on failure (never returns '')."""

    @abstractmethod
    def close(self) -> None: ...
