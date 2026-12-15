"""Sentence finalizer: committed (canonical, reconciled) words -> finalized sentences/segments.

Chunks feed rolling stable text; a segment is finalized at a sentence end, at the end of an
utterance, or (for very long unpunctuated runs) at a clause boundary / hard word limit.
"""
from __future__ import annotations

import re
import time
from typing import Callable

from src import languages
from src.core.events import Word

_SENT_END = re.compile(r"[.!?…]+[\"'»«”)]*$")
_ORDINAL = re.compile(r"^(\d+|\w)\.$")   # "3." (ordinal) or single letter "z." / "B." (abbreviation part)


HOLD_S = 2.5      # an unfinished sentence waits this long for the same speaker to continue it


class Finalizer:
    """Also joins a sentence that was cut by a pause: when an utterance ends WITHOUT a sentence ending, the
    words are held up to `hold_s` (audio gap and wall clock) so the continuation becomes one sentence.
    Measured reason: a lone tail like "gegeben." made Opus-MT output "==References==" and reads badly."""

    def __init__(self, emit: Callable[[list[Word], str], None], max_words: int = 40, min_clause_words: int = 8,
                 hold_s: float = HOLD_S, clock: Callable[[], float] = time.monotonic):
        self.emit = emit                      # emit(words, language)
        self.max_words = max_words
        self.min_clause_words = min_clause_words
        self.hold_s = hold_s
        self.clock = clock
        self._buf: list[Word] = []
        self._lang = ""
        self._hold_until: float | None = None

    @property
    def holding(self) -> bool:
        return self._hold_until is not None

    def expire(self) -> None:
        """Called periodically: an unfinished sentence nobody continued is finalized as it is."""
        if self._hold_until is not None and self.clock() >= self._hold_until:
            self._hold_until = None
            self._flush()

    def flush_all(self) -> None:
        self._hold_until = None
        self._flush()

    @property
    def pending(self) -> list[Word]:
        return list(self._buf)

    def drop_last(self) -> Word | None:
        """Remove the last not-yet-finalized word (used to replace a word fragment cut at a chunk boundary)."""
        return self._buf.pop() if self._buf else None

    def _is_sentence_end(self, w: Word) -> bool:
        t = w.text.strip()
        if not _SENT_END.search(t) or _ORDINAL.match(t):
            return False
        try:
            abbr = languages.get(self._lang).abbreviations
        except KeyError:
            abbr = ()
        return t not in abbr

    def add(self, words: list[Word], language: str, utterance_end: bool) -> None:
        if self._hold_until is not None:
            self._hold_until = None
            # continuation only if the same language and the speaker went on soon enough (audio time)
            if language != self._lang or (words and self._buf and words[0].start - self._buf[-1].end > self.hold_s):
                self._flush()
        if self._buf and language != self._lang:
            self._flush()
        self._lang = language
        self._buf.extend(words)
        i = 0
        while i < len(self._buf):
            if self._is_sentence_end(self._buf[i]):
                self._out(i + 1)
                i = 0
                continue
            i += 1
        while len(self._buf) > self.max_words:
            cut = None
            for j in range(len(self._buf) - 1, self.min_clause_words - 1, -1):
                if self._buf[j].text.strip().endswith((",", ";", ":", "–", "-")) and j < self.max_words:
                    cut = j + 1
                    break
            self._out(cut or self.max_words)
        if utterance_end and self._buf:
            if self.hold_s > 0:
                self._hold_until = self.clock() + self.hold_s     # unfinished sentence: wait for its end
            else:
                self._flush()

    def _out(self, n: int) -> None:
        seg, self._buf = self._buf[:n], self._buf[n:]
        if seg:
            self.emit(seg, self._lang)

    def _flush(self) -> None:
        self._out(len(self._buf))
