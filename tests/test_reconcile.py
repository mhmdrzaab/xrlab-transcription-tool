"""Overlap reconciliation with synthetic overlapping chunks: no duplicates, no gaps."""
from src.core.events import Word
from src.engine.reconcile import keep_before, reconcile
from src.engine.text import duplicate_ngrams, normalize, tokens


def W(text, s, e, p=0.9):
    return Word(" " + text, s, e, p)


def words_from(text: str, start: float, step: float = 0.4):
    return [W(t, start + i * step, start + i * step + step * 0.8) for i, t in enumerate(text.split())]


def joined(ws):
    return "".join(w.text for w in ws).strip()


def run_chain(chunks):
    """Mimic Tier 2: chunks = [(words, keep_until)] -> committed words."""
    committed, end, tail, boundary = [], None, [], None
    for i, (ws, keep) in enumerate(chunks):
        if i > 0:
            ws = reconcile(end, tail, ws, boundary=boundary)
        ws = keep_before(ws, keep)
        boundary = keep
        if ws:
            end = ws[-1].end
            tail = (tail + [normalize(w.text) for w in ws])[-8:]
        committed += ws
    return committed


def test_classic_duplicate_removed_by_timestamps():
    # A covers 0..7.0 s, cut at 7.0, overlap 0.45 -> B starts 6.55
    a = words_from("die Temperatur im Raum verändert sich", 4.6, 0.4)   # last word 6.6..6.92
    keep = 7.0 - 0.45 / 2
    b = [W("verändert", 6.2 + 0.05, 6.5), W("sich", 6.6, 6.92), W("kaum", 7.0, 7.3), W("über", 7.4, 7.7)]
    out = run_chain([(a, keep), (b, None)])
    txt = joined(out)
    assert "verändert sich verändert sich" not in txt
    assert txt.endswith("verändert sich kaum über")
    assert duplicate_ngrams(tokens(txt)) == []


def test_token_overlap_fallback_when_timestamps_drift():
    a = words_from("wir messen die Temperatur", 3.0)
    keep = 10.0
    # B's timestamps are shifted late (decoder drift): time rule alone would keep the duplicate
    b = [W("die", a[-2].end + 0.1, a[-2].end + 0.3), W("Temperatur", a[-1].end + 0.1, a[-1].end + 0.5),
         W("im", a[-1].end + 0.6, a[-1].end + 0.7), W("Raum", a[-1].end + 0.8, a[-1].end + 1.1)]
    out = run_chain([(a, keep), (b, None)])
    assert joined(out) == "wir messen die Temperatur im Raum"


def test_no_gap_word_straddling_cut_goes_to_next_chunk():
    keep = 6.775
    a = [W("eins", 5.8, 6.2), W("zwei", 6.6, 7.0)]          # midpoint 6.8 >= keep -> belongs to B
    b = [W("zwei", 6.62, 7.0), W("drei", 7.1, 7.5)]
    out = run_chain([(a, keep), (b, None)])
    assert joined(out) == "eins zwei drei"


def test_stretched_last_word_does_not_eat_next_word():
    """Measured failure: Whisper stretched A's last word to the chunk end -> B's next word was dropped."""
    keep = 6.775
    a = [W("festhalten", 5.9, 7.0)]                       # end stretched to chunk end (midpoint 6.45 < keep)
    b = [W("festhalten", 5.95, 6.6), W("damit", 6.65, 6.95), W("alle", 7.0, 7.2)]
    out = run_chain([(a, keep), (b, None)])
    assert joined(out) == "festhalten damit alle"


def test_legit_repetition_not_removed():
    a = words_from("das ist sehr", 1.0)
    b = [W("sehr", a[-1].end + 0.6, a[-1].end + 0.9), W("gut", a[-1].end + 1.0, a[-1].end + 1.3)]
    out = run_chain([(a, None), (b, None)])
    assert joined(out) == "das ist sehr sehr gut"


def test_many_chunks_random_overlaps_never_duplicate():
    import random
    rnd = random.Random(7)
    ref = ("eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn "
           "sechzehn siebzehn achtzehn neunzehn zwanzig").split() * 3
    words = [W(t, i * 0.35, i * 0.35 + 0.28) for i, t in enumerate(ref)]
    total = words[-1].end + 0.2
    chunks, start = [], 0.0
    while start < total:
        end = min(total, start + 7.0)
        last = end >= total
        keep = None if last else end - 0.225
        # decoder of each chunk sees the words inside [start, end] with small jitter
        cw = [Word(w.text, w.start + rnd.uniform(-0.03, 0.03), w.end + rnd.uniform(-0.03, 0.03), w.prob)
              for w in words if w.start >= start - 0.01 and w.end <= end + 0.01]
        chunks.append((cw, keep))
        start = end - 0.45
        if last:
            break
    out = run_chain(chunks)
    assert [normalize(w.text) for w in out] == ref
