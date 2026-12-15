import pytest

from src import languages
from src.diagnostics.rejected_log import RejectedLog
from src.engine import quality_gate as Q
from src.engine.quality_gate import Candidate, QualityGate


def cand(text, lang="de", **kw):
    d = dict(text=text, language=lang, stage="tier2", mic_id=0, start=1.0, end=3.0, avg_logprob=-0.2,
             no_speech_prob=0.05, compression_ratio=1.4, speech_ms=1800.0, vad_mean=0.9, n_words=len(text.split()))
    d.update(kw)
    return Candidate(**d)


@pytest.fixture
def gate(tmp_path):
    return QualityGate(rejected_log=RejectedLog(tmp_path / "rej.jsonl"))


def test_normal_speech_accepted(gate):
    assert gate.check(cand("Wir beginnen heute mit der Untersuchung.")) is None


@pytest.mark.parametrize("c,reason", [
    (cand(""), Q.EMPTY),
    (cand("ja ja ja ja ja ja", compression_ratio=1.5), Q.REPETITION),
    (cand("das ist das ist das ist das ist gut"), Q.REPETITION),
    (cand("hahahahahahaha"), Q.REPETITION),
    (cand("text", compression_ratio=2.6), Q.COMPRESSION),
    (cand("Wir beginnen heute.", no_speech_prob=0.8, avg_logprob=-1.2), Q.NO_SPEECH),
    (cand("Wir beginnen heute.", no_speech_prob=0.8, vad_mean=0.3), Q.NO_SPEECH),
    (cand("Wir beginnen heute.", avg_logprob=-1.3), Q.LOGPROB),
    (cand("Wir beginnen heute.", speech_ms=120.0), Q.TOO_SHORT),
    (cand("Hallo", vad_mean=0.4, speech_ms=400.0), Q.TOO_SHORT),
    (cand("eins zwei drei vier fünf sechs sieben acht neun zehn", start=1.0, end=1.8), Q.RATE),
])
def test_rejections(gate, c, reason):
    assert gate.check(c) == reason


def test_three_repeats_allowed_four_rejected(gate):
    assert gate.check(cand("nein nein nein, das stimmt nicht")) is None
    assert gate.check(cand("nein nein nein nein, das stimmt nicht")) == Q.REPETITION


@pytest.mark.parametrize("lang", ["de", "en"])
def test_artifact_phrases_from_registry(gate, lang):
    for phrase in languages.get(lang).artifact_phrases:
        p = phrase.lstrip("=")
        reason = gate.check(cand(p + ".", lang, vad_mean=0.6, avg_logprob=-0.5, speech_ms=2000.0))
        # single-word phrases are already caught one rule earlier (too_short); either way: rejected
        assert reason == Q.ARTIFACT or (len(p.split()) == 1 and reason == Q.TOO_SHORT), (p, reason)


def test_whole_segment_phrase_only_matches_whole_segment(gate):
    assert gate.check(cand("Vielen Dank für die schnelle Antwort.", vad_mean=0.7)) is None
    assert gate.check(cand("Vielen Dank.", vad_mean=0.7)) == Q.ARTIFACT
    assert gate.check(cand("Vielen Dank.", vad_mean=0.95, avg_logprob=-0.2, no_speech_prob=0.05)) is None


def test_measured_noise_hallucinations_rejected_even_if_vad_fooled(gate):
    # scores measured on noise-only chunks (tools/probe_scores.py): nsp >= 0.69, confident logprob
    for text, nsp, lp in [("Vielen Dank.", 0.726, -0.172), ("Untertitelung. BR 2018", 0.714, -0.563),
                          ("Untertitelung des ZDF, 2020", 0.695, -0.282)]:
        assert gate.check(cand(text, vad_mean=0.95, no_speech_prob=nsp, avg_logprob=lp)) is not None, text


def test_artifact_phrase_allowed_when_clearly_spoken(gate):
    c = cand("Vielen Dank fürs Zuschauen!", vad_mean=0.95, avg_logprob=-0.2, no_speech_prob=0.02)
    assert gate.check(c) is None


def test_rejections_logged_with_reason(tmp_path):
    log = RejectedLog(tmp_path / "rej.jsonl")
    g = QualityGate(rejected_log=log)
    g.check(cand("Thank you for watching.", "en", vad_mean=0.4))
    log.close()
    import json
    rec = json.loads((tmp_path / "rej.jsonl").read_text(encoding="utf-8").strip())
    assert rec["reason"] == Q.ARTIFACT and rec["text"] == "Thank you for watching." and rec["audio_s"] == 2.0


def test_dummy_language_artifacts_need_no_code_change(gate):
    languages.register_language(languages.Language("xq", "Testisch", "xq", "xqq_Latn",
                                                   artifact_phrases=("Abonniert den Kanal",)))
    try:
        assert gate.check(cand("Abonniert den Kanal", "xq", vad_mean=0.5)) == Q.ARTIFACT
    finally:
        languages.unregister_language("xq")


def test_edge_words_without_vad_dropped_and_logged(tmp_path):
    from src.core.events import Word
    log = RejectedLog(tmp_path / "r.jsonl")
    g = QualityGate(rejected_log=log)
    vad = {"so": 0.62, "that": 0.84, "everyone": 0.86, "can": 0.5, "see": 0.05, "it": 0.01, "uh": 0.05}
    ws = [Word(" " + t, i, i + 0.3, 0.99) for i, t in enumerate(["uh", "so", "that", "everyone", "can", "see", "it"])]
    out = g.trim_edge_words(ws, lambda w: vad[w.text.strip()], "tier2", 0, "en")
    assert [w.text.strip() for w in out] == ["so", "that", "everyone", "can"]
    assert log.entries[0]["reason"] == Q.EDGE_WORD and log.entries[0]["text"] == "uh see it"


def test_real_telephone_speech_scores_accepted(gate):
    """Measured on CALLHOME German (real speech, 8 kHz): these were wrongly rejected by the Phase 1 gate."""
    for text, nsp, lp, vad, dur in [
        ("Ist es nicht schlecht für den Cholesterinspiegel oder sowas?", 0.1931, -0.0911, 0.3471, 3.0),
        ("Ja, wenn du sagst für Männer, dann wird er wohl für Frauen anders sein.", 0.0053, -0.1254, 0.4696, 3.6),
        ("Mittags.", 0.2749, -0.5837, 0.5002, 0.6),
        ("Um vier, dann ist es bei euch.", 0.0279, -0.1231, 0.6452, 1.6),
    ]:
        c = cand(text, no_speech_prob=nsp, avg_logprob=lp, vad_mean=vad, start=1.0, end=1.0 + dur,
                 speech_ms=dur * 1000 * 0.7)
        assert gate.check(c) is None, text


@pytest.mark.parametrize("out", ["==References==", "==References====External links==", "See [[Berlin]]",
                                 "{{citation needed}}", "<b>Hello</b>", "Visit https://example.org"])
def test_translation_markup_rejected(gate, out):
    assert gate.check_translation("gegeben.", out, "de", "en") == Q.TR_MARKUP


def test_is_fragment():
    from src.core.translation_worker import is_fragment
    assert is_fragment("gegeben.") and is_fragment("wieder bei der Wahl.") and is_fragment("…und so weiter.")
    assert not is_fragment("Ja.") and not is_fragment("Yes.") and not is_fragment("Juni 2010.")


def test_translation_checks(gate):
    assert gate.check_translation("Guten Morgen.", "Good morning.", "de", "en") is None
    assert gate.check_translation("Guten Morgen.", "", "de", "en") == Q.TR_EMPTY
    assert gate.check_translation("Guten Morgen.", "the the the the the", "de", "en") == Q.TR_REPETITION
    assert gate.check_translation("Ja.", " ".join(["word"] + ["x%d" % i for i in range(20)]), "de", "en") == Q.TR_LENGTH
