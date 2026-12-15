from src.core.events import Word
from src.engine.finalizer import Finalizer


def ws(text, t0=0.0):
    return [Word(" " + t, t0 + i * 0.3, t0 + i * 0.3 + 0.25, 0.9) for i, t in enumerate(text.split())]


def collect():
    out = []
    return out, Finalizer(lambda words, lang: out.append(("".join(w.text for w in words).strip(), lang)))


def test_sentences_split_and_rest_held_until_utterance_end():
    out, f = collect()
    f.add(ws("Das ist gut. Wir messen"), "de", utterance_end=False)
    assert out == [("Das ist gut.", "de")]
    f.add(ws("die Temperatur."), "de", utterance_end=False)
    assert out[-1] == ("Wir messen die Temperatur.", "de")
    f.add(ws("und dann"), "de", utterance_end=True)
    assert out[-1] == ("Wir messen die Temperatur.", "de") and f.holding   # unfinished: waits for its end
    f.flush_all()                                                           # e.g. session stop
    assert out[-1] == ("und dann", "de")


def test_abbreviations_and_ordinals_do_not_split():
    out, f = collect()
    f.add(ws("Wir treffen uns z. B. am 3. Mai mit Dr. Weber."), "de", utterance_end=True)
    assert out == [("Wir treffen uns z. B. am 3. Mai mit Dr. Weber.", "de")]
    out2, f2 = collect()
    f2.add(ws("I met Mr. Smith, e.g. yesterday."), "en", utterance_end=True)
    assert len(out2) == 1


def test_long_unpunctuated_run_split_at_clause():
    out, f = collect()
    text = " ".join(f"w{i}," if i == 20 else f"w{i}" for i in range(60))
    f.add(ws(text), "de", utterance_end=False)
    assert out and out[0][0].endswith("w20,")
    assert all(len(o[0].split()) <= 40 for o in out)


def test_sentence_cut_by_pause_is_joined():
    """Measured: a pause mid-sentence produced the lone tail "gegeben." (and "==References==" from Opus-MT)."""
    clock = [0.0]
    out = []
    f = Finalizer(lambda w, l: out.append("".join(x.text for x in w).strip()), clock=lambda: clock[0])
    f.add(ws("Es hat damals eine Einigung", 0.0), "de", utterance_end=True)
    assert out == [] and f.holding                       # no sentence end: held, not emitted
    clock[0] = 1.2
    f.add(ws("gegeben.", 2.2), "de", utterance_end=True)  # speaker continues within 2.5 s
    assert out == ["Es hat damals eine Einigung gegeben."]


def test_held_sentence_released_after_timeout_or_long_gap():
    clock = [0.0]
    out = []
    f = Finalizer(lambda w, l: out.append("".join(x.text for x in w).strip()), clock=lambda: clock[0])
    f.add(ws("und dann", 0.0), "de", utterance_end=True)
    clock[0] = 1.0
    f.expire()
    assert out == []
    clock[0] = 2.6
    f.expire()
    assert out == ["und dann"]                            # nobody continued: emitted as it is
    f.add(ws("ein neuer Anfang", 10.0), "de", utterance_end=True)
    f.add(ws("Ganz anders.", 20.0), "de", utterance_end=True)   # 10 s audio gap: not joined
    assert out[-2:] == ["ein neuer Anfang", "Ganz anders."]


def test_complete_sentence_is_not_delayed():
    out, f = collect()
    f.add(ws("Das ist fertig."), "de", utterance_end=True)
    assert out == [("Das ist fertig.", "de")] and not f.holding


def test_language_change_flushes():
    out, f = collect()
    f.add(ws("Hallo zusammen"), "de", utterance_end=False)
    f.add(ws("hello everyone."), "en", utterance_end=True)
    assert out == [("Hallo zusammen", "de"), ("hello everyone.", "en")]
