"""Overlap reconciliation between consecutive chunks of one long utterance.

Chunk A (cut) and chunk B overlap by ~0.45 s. Rules:
1. A keeps only words whose midpoint is before A.keep_until (the middle of the overlap).
2. B drops every word that lies before the last committed word's end (minus a small tolerance);
   the committed end is capped at A's boundary and B's words are judged by their midpoint.
3. Fallback when timestamps disagree: token-overlap matching between the committed tail and B's head.
Result: no duplicated phrases ("verändert sich verändert sich") and no gap at the cut.
"""
from __future__ import annotations

from src.core.events import Word
from src.engine.text import normalize


def keep_before(words: list[Word], keep_until: float | None) -> list[Word]:
    if keep_until is None:
        return list(words)
    return [w for w in words if (w.start + w.end) / 2 < keep_until]


def reconcile(committed_end: float | None, committed_tail: list[str], new_words: list[Word],
              tol: float = 0.05, max_overlap_tokens: int = 8, boundary: float | None = None) -> list[Word]:
    """`boundary` = previous chunk's keep_until. Whisper often stretches the LAST word of a chunk to the
    chunk end, so the committed end is capped at the boundary, and B's words are judged by their
    midpoint (a word straddling the boundary was dropped by A and must be kept by B: no gap)."""
    out = list(new_words)
    if committed_end is not None:
        eff = committed_end if boundary is None else min(committed_end, boundary)
        out = [w for w in out if (w.start + w.end) / 2 >= eff - tol]
    if committed_tail and out:
        head = [normalize(w.text) for w in out[:max_overlap_tokens]]
        k_max = min(len(committed_tail), len(head))
        for k in range(k_max, 0, -1):
            if committed_tail[-k:] == head[:k]:
                # a single matching token is only treated as duplicate if it sits right at the boundary
                if k >= 2 or committed_end is None or out[0].start < committed_end + 0.25:
                    out = out[k:]
                break
    return out
