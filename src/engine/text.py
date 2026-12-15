"""Language-agnostic text helpers (normalization, repetition detection)."""
from __future__ import annotations

import re
import unicodedata

_PUNCT = re.compile(r"[^\w\s']", re.UNICODE)
_WS = re.compile(r"\s+")
_CHAR_LOOP = re.compile(r"(\S{2,10}?)\1{4,}")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower()
    t = _PUNCT.sub(" ", t)
    return _WS.sub(" ", t).strip()


def tokens(text: str) -> list[str]:
    n = normalize(text)
    return n.split() if n else []


def max_consecutive_repeat(toks: list[str], max_n: int = 4) -> tuple[int, int]:
    """Largest number of consecutive repetitions of any n-gram (n <= max_n). Returns (count, n)."""
    best = (1 if toks else 0, 1)
    L = len(toks)
    for n in range(1, max_n + 1):
        i = 0
        while i + n <= L:
            gram = toks[i:i + n]
            count = 1
            j = i + n
            while j + n <= L and toks[j:j + n] == gram:
                count += 1
                j += n
            if count > best[0]:
                best = (count, n)
            i = j if count > 1 else i + 1
    return best


def has_char_loop(text: str) -> bool:
    """e.g. 'hahahahaha' or '------' style loops inside a token."""
    return bool(_CHAR_LOOP.search(normalize(text).replace(" ", "")))


def duplicate_ngrams(toks: list[str], n: int = 2) -> list[str]:
    """Immediately repeated n-grams ('a b a b') - used by tests/eval as a duplicate detector."""
    out = []
    for i in range(len(toks) - 2 * n + 1):
        if toks[i:i + n] == toks[i + n:i + 2 * n]:
            out.append(" ".join(toks[i:i + n]))
    return out
