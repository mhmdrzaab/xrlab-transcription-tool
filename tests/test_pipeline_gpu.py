"""End-to-end pipeline on the GPU (synthetic TTS audio: structural checks, not accuracy)."""
import json

import pytest

from src import languages, paths
from src.core.events import CANONICAL, TR_OK, EventBus, TranscriptEvent
from src.core.pipeline import Models, run_file
from src.core.writer import read_session_jsonl
from src.engine.text import duplicate_ngrams, tokens

pytestmark = pytest.mark.gpu
SYN = paths.TEST_DATA / "synthetic"


@pytest.fixture(scope="module")
def models():
    return Models.load(tier1=False)


def run(models, wav, lang, target, tmp_path, **kw):
    bus, evs = EventBus(), []
    bus.subscribe(evs.append, TranscriptEvent)
    p, summary = run_file(models, wav, lang, target, bus=bus, session_root=tmp_path, **kw)
    finals = {}
    for e in evs:
        if e.stage == CANONICAL:
            finals[e.id] = e
    return sorted(finals.values(), key=lambda e: e.start), summary, p


@pytest.mark.parametrize("lang,target,wav", [
    ("de", "en", SYN / "de" / "monologue_de_1.wav"),
    ("en", "de", SYN / "en" / "monologue_en_1.wav"),
])
def test_end_to_end_translation_both_directions(models, tmp_path, lang, target, wav):
    canon, summary, p = run(models, wav, lang, target, tmp_path)
    assert len(canon) >= 3
    assert all(e.translation_status == TR_OK and e.translated_text for e in canon)
    assert all(e.source_language == lang and e.target_language == target for e in canon)
    text = " ".join(e.source_text for e in canon)
    assert duplicate_ngrams(tokens(text), 2) == []
    folder = p.session.folder
    events, bad = read_session_jsonl(folder / "data" / "session.jsonl")
    assert bad == 0 and len(events) == len(canon)
    T = folder / "transcript"
    assert (T / f"transcript_{lang}.txt").exists() and (T / f"transcript_{target}.txt").exists()
    assert (T / f"transcript_{lang}.srt").exists() and (folder / "session_info.json").exists()
    data = json.loads((T / "transcript.json").read_text(encoding="utf-8"))
    assert len(data["segments"]) == len(canon)
    assert summary["counters"].get("tier2.queue_overflow", 0) == 0


def test_translation_off_saves_source_only(models, tmp_path):
    canon, _, p = run(models, SYN / "de" / "monologue_de_1.wav", "de", None, tmp_path)
    assert canon and all(e.translation_status == "disabled" and e.translated_text is None for e in canon)
    assert [f.name for f in (p.session.folder / "transcript").glob("transcript_*.txt")
            if f.name != "transcript_bilingual.txt"] == ["transcript_de.txt"]


def test_dummy_registry_language_runs_through_pipeline(models, tmp_path):
    """A new registry entry is accepted by the engine without code changes."""
    lang = languages.Language("xd", "Dummydeutsch", "de", "deu_Latn", artifact_phrases=("Dummy-Artefakt",))
    languages.register_language(lang)
    try:
        canon, _, p = run(models, SYN / "de" / "monologue_de_1.wav", "xd", None, tmp_path)
        assert canon and all(e.source_language == "xd" for e in canon)
        assert (p.session.folder / "transcript" / "transcript_xd.txt").exists()
    finally:
        languages.unregister_language("xd")
