"""Automatic German / English detection per utterance (speaker language 'Auto-detect')."""
import numpy as np
import pytest

import config
from src.engine import langdetect
from src.engine.langdetect import AUTO, detect, resolve_target

CODES = {"de": "de", "en": "en"}
SEC = np.zeros(16000 * 2, dtype=np.float32)


class FakeModel:
    def __init__(self, probs):
        self.probs = probs

    def detect_language(self, audio):
        best = max(self.probs, key=lambda x: x[1])
        return best[0], best[1], list(self.probs)


def test_picks_the_language_among_german_and_english_only():
    # Whisper thinks Dutch, but only German / English are allowed: German wins among those
    m = FakeModel([("nl", 0.6), ("de", 0.3), ("en", 0.1)])
    lang, p = detect(m, SEC, ["de", "en"], CODES)
    assert lang == "de" and p == pytest.approx(0.75)


def test_does_not_flip_on_an_uncertain_phrase():
    m = FakeModel([("en", 0.55), ("de", 0.45)])                     # "Okay, ja" - ambiguous
    assert detect(m, SEC, ["de", "en"], CODES, previous="de")[0] == "de"
    sure = FakeModel([("en", 0.95), ("de", 0.05)])
    assert detect(sure, SEC, ["de", "en"], CODES, previous="de")[0] == "en"


def test_very_short_audio_keeps_the_previous_language():
    m = FakeModel([("en", 0.99), ("de", 0.01)])
    assert detect(m, SEC[:4000], ["de", "en"], CODES, previous="de")[0] == "de"


def test_detection_failure_never_breaks_transcription():
    class Broken:
        def detect_language(self, audio):
            raise RuntimeError("cuda hiccup")
    assert detect(Broken(), SEC, ["de", "en"], CODES, previous="en")[0] == "en"


def test_translation_goes_to_the_other_language_of_the_pair():
    pair = ("de", "en")
    assert resolve_target("de", AUTO, pair) == "en"
    assert resolve_target("en", AUTO, pair) == "de"
    assert resolve_target("en", "en", pair) is None                  # fixed target, already spoken
    assert resolve_target("de", "en", pair) == "en"
    assert resolve_target("de", None, pair) is None                  # translation off
    # session "Translated to" Off: auto still means German <-> English (bug seen live on 2026-11-18)
    assert resolve_target("de", AUTO, ("de", None), ["de", "en"]) == "en"
    assert resolve_target("en", AUTO, ("de", None), ["de", "en"]) == "de"
    assert resolve_target("en", AUTO, None, ["de", "en"]) == "de"


def test_settings_accept_auto_detect_per_speaker():
    s = config.Settings()
    s.language.source_language, s.language.target_language = "de", "en"
    s.speakers = [config.SpeakerSettings(name="Anna", language=config.LANG_AUTO)]
    s.validate()
    assert s.speaker_language(0) == "auto" and s.speaker_target(0) == config.TARGET_AUTO
    s.speakers[0].target = None
    assert s.speaker_target(0) is None
    s.language.target_language = None
    s.speakers[0].target = config.TARGET_AUTO
    assert s.speaker_target(0) == config.TARGET_AUTO                  # still: into the other language
    s2 = config.Settings.from_dict({"speakers": [{"name": "A", "language": "auto"}]})
    assert s2.speakers[0].language == "auto"


def test_tier2_detects_once_per_utterance_and_translates_into_the_other_language():
    from types import SimpleNamespace
    from src.core.context import MicState
    from src.engine.tier2 import Tier2Worker
    ms = MicState(0, "Anna", AUTO, AUTO)
    ms.auto_candidates, ms.auto_pair, ms.detected_language = ("de", "en"), ("de", "en"), "de"
    stats = SimpleNamespace(inc=lambda *a, **k: None)
    w = Tier2Worker(FakeModel([("en", 0.97), ("de", 0.03)]), SimpleNamespace(mics={0: ms}, stats=stats))
    chunk = SimpleNamespace(language=AUTO, mic_id=0, utterance_id=5, chunk_index=0, audio=SEC)
    assert w._language(chunk, ms) == "en" and ms.detected_language == "en"
    w.model = FakeModel([("de", 0.99), ("en", 0.01)])
    later = SimpleNamespace(language=AUTO, mic_id=0, utterance_id=5, chunk_index=1, audio=SEC)
    assert w._language(later, ms) == "en"                            # same utterance: no switch mid-sentence
    nxt = SimpleNamespace(language=AUTO, mic_id=0, utterance_id=6, chunk_index=0, audio=SEC)
    assert w._language(nxt, ms) == "de"
    assert langdetect.resolve_target("de", ms.target_language, ms.auto_pair) == "en"


def test_reported_case_auto_detect_with_session_translation_off_translates_both_ways():
    """2026-11-18, Correction session 14:02-14:59: Mohammad switched to Auto-detect, detection was right
    (German and English), but every sentence came out untranslated because the session target was Off."""
    from types import SimpleNamespace
    from src.core.context import MicState
    from src.core.events import Word
    from src.engine.tier2 import Tier2Worker
    s = config.Settings()
    s.language.source_language, s.language.target_language = "de", None
    s.speakers = [config.SpeakerSettings(name="Philipp", language="de", target="en"),
                  config.SpeakerSettings(name="Mohammad", language=config.LANG_AUTO)]
    s.validate()
    ms = MicState(1, "Mohammad", s.speaker_language(1), s.speaker_target(1))
    ms.auto_candidates, ms.auto_pair = ("de", "en"), s.session_pair()
    out = []
    bus = SimpleNamespace(publish=out.append)
    ctx = SimpleNamespace(mics={1: ms}, stats=SimpleNamespace(inc=lambda *a, **k: None), session_id="t", bus=bus)
    w = Tier2Worker(None, ctx)
    for lang, text in (("de", " Okay, jetzt möchte ich was auf Deutsch sagen."), ("en", " It is detecting the language.")):
        w._emit(1, [Word(text, 0.0, 1.0, 0.9)], lang)
    targets = [(e.source_language, e.target_language) for e in out if hasattr(e, "target_language")]
    assert targets == [("de", "en"), ("en", "de")]


def test_engine_starts_with_auto_detect_speakers():
    """Found by replaying the Correction session: with a speaker on Auto-detect BEFORE Start, building the
    engine failed ("Language 'auto' is not registered"). Live it only worked because it was switched mid-session."""
    from src.audio.capture import FileSource
    from src.core.pipeline import MicSpec, Models, Pipeline
    specs = [MicSpec(i, FileSource(i, None, audio=np.zeros(16000, np.float32)), f"Mic {i + 1}", AUTO, AUTO,
                     floor_db=-70.0, pair=("de", None)) for i in range(2)]
    p = Pipeline(Models(None, None), specs, save=False, enable_tier1=False)
    ms = p.mic_states[0]
    assert ms.source_language == AUTO and ms.auto_candidates == ("de", "en") and ms.detected_language == "de"
    assert resolve_target("en", ms.target_language, ms.auto_pair, ms.auto_candidates) == "de"
