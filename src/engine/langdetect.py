"""Automatic spoken-language detection per utterance (e.g. German / English), restricted to the installed
languages, with a little stickiness so a speaker does not flip on a short or ambiguous phrase.

Used when a speaker's language is set to "auto": Tier 2 detects the language at the start of every utterance
(the first chunk; later chunks of the same utterance keep it), Tier 1 shows the live line in the language
last detected for that speaker, and the translation goes to the other language of the session pair.
"""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)
AUTO = "auto"
STICKY = 0.72          # switch away from the speaker's previous language only if the new one is this sure
MIN_SECONDS = 0.6      # shorter audio is too little to decide on: keep the previous language


def detect(model, audio: np.ndarray, candidates: list[str], whisper_codes: dict[str, str],
           previous: str | None = None) -> tuple[str, float]:
    """Return (language code, probability among the candidates). audio: 16 kHz mono float32."""
    if previous and len(audio) < MIN_SECONDS * 16000:
        return previous, 1.0
    try:
        _lang, _p, probs = model.detect_language(audio=audio)
    except Exception as e:                       # never break transcription because detection failed
        log.warning("language detection failed: %s", e)
        return previous or candidates[0], 0.0
    by_code = {whisper_codes.get(c, c): c for c in candidates}
    scores = {by_code[w]: float(p) for w, p in probs if w in by_code}
    if not scores:
        return previous or candidates[0], 0.0
    total = sum(scores.values()) or 1.0
    best = max(scores, key=scores.get)
    p_best = scores[best] / total                # relative to the allowed languages only
    if previous and best != previous and p_best < STICKY:
        return previous, scores.get(previous, 0.0) / total
    return best, p_best


def resolve_target(spoken: str, target: str | None, pair: tuple[str, str | None] | None,
                   candidates=None) -> str | None:
    """Translation target for an utterance in `spoken`.
    target AUTO: the OTHER language - of the session pair if it contains the spoken one, otherwise of the
    installed languages (German <-> English). It must not depend on the session's "Translated to": on
    2026-11-18 a speaker switched to Auto-detect while the session target was Off and nothing was translated.
    A fixed code: that code unless it is the spoken one."""
    if target is None:
        return None
    if target == AUTO:
        if pair and pair[1] is not None and spoken in pair:
            return pair[1] if spoken == pair[0] else pair[0]
        others = [c for c in (candidates or ()) if c != spoken]
        if len(others) == 1:
            return others[0]
        if pair and pair[1] is not None:
            return pair[1] if spoken != pair[1] else pair[0]
        return others[0] if others else None
    return None if target == spoken else target
