"""EventBus, writer (crash-safe jsonl), translation worker states, noise gate, text helpers."""
import json
import time

import numpy as np
import pytest

from src.core.events import (CANONICAL, TR_DISABLED, TR_FAILED, TR_OK, TR_PENDING, EventBus, TranscriptEvent,
                             Word, new_event_id)
from src.core.stats import Stats
from src.core.translation_worker import TranslationWorker, split_long
from src.core.writer import SessionWriter, read_session_jsonl
from src.audio.noise_gate import NoiseGate, frame_db
from src.engine.quality_gate import QualityGate
from src.engine.text import max_consecutive_repeat
from src.translation.base import TranslationEngine, TranslationError, TranslationResult


def ev(text="Hallo Welt.", src="de", tgt="en", status=TR_PENDING, start=1.0):
    return TranscriptEvent(new_event_id("s"), "s", start, start + 1, time.time(), "Speaker 1", 0, src, text, tgt,
                           None, status, CANONICAL, True, 0.9, (Word(" Hallo", start, start + .5, .9),))


def test_bus_counts_subscriber_errors_and_keeps_delivering():
    bus, got = EventBus(), []
    bus.subscribe(lambda e: 1 / 0)
    bus.subscribe(got.append)
    bus.publish("x")
    assert got == ["x"] and bus.subscriber_errors == 1


def test_event_roundtrip_and_evolve():
    e = ev()
    assert TranscriptEvent.from_dict(json.loads(json.dumps(e.to_dict()))) == e
    e2 = e.evolve(translation_status=TR_OK, translated_text="Hello world.")
    assert e2.id == e.id and e2.revision == 1


def test_writer_jsonl_txt_and_transcript_json(tmp_path):
    bus, stats = EventBus(), Stats()
    w = SessionWriter(tmp_path, bus, stats)
    a, b = ev("Erster Satz.", start=0.0), ev("Hello there.", src="en", tgt=None, status=TR_DISABLED, start=2.0)
    bus.publish(a)
    bus.publish(b)
    bus.publish(a.evolve(translated_text="First sentence.", translation_status=TR_OK))
    w.q.join()
    lines = (tmp_path / "data" / "session.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(l)["type"] for l in lines] == ["segment", "segment", "update"]
    w.close()
    T = tmp_path / "transcript"
    assert "Erster Satz." in (T / "transcript_de.txt").read_text(encoding="utf-8")
    en = (T / "transcript_en.txt").read_text(encoding="utf-8")
    assert "First sentence." in en and "Hello there." in en       # split by language
    data = json.loads((T / "transcript.json").read_text(encoding="utf-8"))
    assert [s["source_text"] for s in data["segments"]] == ["Erster Satz.", "Hello there."]
    assert data["segments"][0]["translated_text"] == "First sentence."
    bi = (T / "transcript_bilingual.txt").read_text(encoding="utf-8")
    assert bi.index("Erster Satz.") < bi.index("First sentence.") < bi.index("Hello there.")
    srt_de = (T / "transcript_de.srt").read_text(encoding="utf-8")
    assert srt_de.startswith("1\n00:00:00,000 --> ") and "Erster Satz." in srt_de
    assert "First sentence." in (T / "transcript_en.srt").read_text(encoding="utf-8")


def test_raw_recorder_is_playable_and_crash_safe(tmp_path):
    import wave
    from src.core.session import RawRecorder
    r = RawRecorder(tmp_path / "a.wav", sync_s=0.05)
    tone = (0.5 * np.sin(np.linspace(0, 2 * np.pi * 440, 48000))).astype(np.float32)
    for i in range(0, 48000, 960):
        r.write_native(tone[i:i + 960], 48000)
    time.sleep(0.4)                                  # header synced while still recording (crash case)
    with wave.open(str(tmp_path / "a.wav")) as wf:
        assert wf.getframerate() == 48000 and wf.getsampwidth() == 3 and wf.getnframes() > 0
    r.close()
    with wave.open(str(tmp_path / "a.wav")) as wf:
        assert wf.getnframes() == 48000
        raw = np.frombuffer(wf.readframes(48000), np.uint8).reshape(-1, 3)
    vals = (raw[:, 0].astype(np.int32) | raw[:, 1].astype(np.int32) << 8 | raw[:, 2].astype(np.int32) << 16)
    vals = np.where(vals >= 1 << 23, vals - (1 << 24), vals) / 8388608.0
    assert np.max(np.abs(vals - tone)) < 1e-5                 # 24-bit round trip


def test_session_folder_layout(tmp_path):
    from src.core.session import Session, list_sessions
    s = Session(tmp_path, Stats(), save_raw_audio=True, title="Conference Day 1", info={"speakers": [{"name": "Anna"}]})
    s.raw_writer(0, "Anna").write_native(np.zeros(4800, np.float32), 48000)
    s.close({"words": 12})
    f = s.folder
    assert f.name.endswith("_Conference-Day-1")
    assert (f / "README.txt").exists() and (f / "transcript").is_dir() and (f / "data").is_dir()
    assert (f / "audio" / "01_Anna.wav").exists()
    info = json.loads((f / "session_info.json").read_text(encoding="utf-8"))
    assert info["title"] == "Conference Day 1" and info["duration_s"] is not None and info["counts"]["words"] == 12
    rows = list_sessions(tmp_path)
    assert rows[0]["title"] == "Conference Day 1" and rows[0]["speakers"] == ["Anna"]


def test_reader_tolerates_truncated_last_line(tmp_path):
    p = tmp_path / "session.jsonl"
    good = json.dumps({"type": "segment", "event": ev().to_dict()})
    p.write_text(good + "\n" + good[: len(good) // 2], encoding="utf-8")
    events, bad = read_session_jsonl(p)
    assert len(events) == 1 and bad == 1


class FakeEngine(TranslationEngine):
    name = "fake"

    def __init__(self, fail=False):
        self.fail = fail

    def supports(self, s, t):
        return True

    def translate(self, texts, s, t):
        if self.fail:
            raise TranslationError("boom")
        return [TranslationResult(f"EN:{x}", s, t, "fake", 0.01) for x in texts]

    def close(self):
        pass


@pytest.mark.parametrize("fail,expected", [(False, TR_OK), (True, TR_FAILED)])
def test_translation_worker_states(fail, expected, monkeypatch):
    from src.core import translation_worker as tw
    from src import languages
    spec = languages.translation_models()[0]
    monkeypatch.setattr(tw, "choose_spec", lambda s, t, p=None: spec)
    bus, stats, seen = EventBus(), Stats(), []
    bus.subscribe(seen.append, TranscriptEvent)
    w = TranslationWorker(bus, stats, QualityGate(), engine_factory=lambda s: FakeEngine(fail))
    w.start()
    bus.publish(ev())
    w.q.join()
    w.stop()
    assert [e.translation_status for e in seen] == [TR_PENDING, expected]
    if not fail:
        assert seen[-1].translated_text == "EN:Hallo Welt."


def test_split_long_at_clauses():
    text = ", ".join(" ".join(f"w{i}{j}" for j in range(12)) for i in range(6))
    parts = split_long(text, 30)
    assert len(parts) > 1 and all(len(p.split()) <= 30 for p in parts)
    assert " ".join(parts).replace(",", "") == text.replace(",", "")


def test_noise_gate():
    g = NoiseGate(6.0)
    assert g.threshold_db == -70.0
    g.calibrate([-50.0] * 20)
    assert g.is_open(-40.0) and not g.is_open(-46.0)
    g.calibrate([-10.0] * 5)       # someone talked during calibration -> clamped
    assert g.floor_db == -35.0
    assert abs(frame_db(np.full(512, 0.1, np.float32)) - (-20.0)) < 0.01


def test_repeat_detector():
    assert max_consecutive_repeat("a b a b a b a b c".split())[0] == 4
    assert max_consecutive_repeat("a b c".split())[0] == 1
