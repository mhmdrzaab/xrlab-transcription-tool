import json

import pytest

import config


def test_defaults_valid_and_roundtrip(tmp_path):
    s = config.load(tmp_path / "missing.json")
    assert s.language.source_language  # filled from registry
    assert s.language.target_language is None
    assert s.audio.save_raw_audio is False
    p = tmp_path / "settings.json"
    s.appearance.transcript_px = 22
    config.save(s, p)
    s2 = config.load(p)
    assert s2.appearance.transcript_px == 22
    assert s2.version == config.SETTINGS_VERSION


@pytest.mark.parametrize("mutate", [
    lambda s: setattr(s.language, "source_language", "xx"),
    lambda s: setattr(s.language, "target_language", s.language.source_language),
    lambda s: setattr(s.appearance, "theme", "neon"),
    lambda s: setattr(s.appearance, "transcript_px", 40),
    lambda s: setattr(s.vad, "speech_threshold", 1.5),
])
def test_validation_rejects(mutate):
    s = config.Settings()
    s.validate()
    mutate(s)
    with pytest.raises(config.SettingsError):
        s.validate()


def test_v1_settings_migrate_to_speakers(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"version": 1, "audio": {"mic1_device": "Mic A", "mic2_device": "Mic B",
                                                     "speaker1_name": "Anna", "speaker2_name": "Ben"}}),
                 encoding="utf-8")
    s = config.load(p)
    assert [(x.name, x.device) for x in s.speakers] == [("Anna", "Mic A"), ("Ben", "Mic B")]
    assert s.version == config.SETTINGS_VERSION


def test_speaker_target_auto_gives_interpreter_mode():
    from src import languages
    a, b = [l.code for l in languages.all_languages()][:2]
    s = config.Settings()
    s.language.source_language, s.language.target_language = a, b
    s.speakers = [config.SpeakerSettings(name="1"), config.SpeakerSettings(name="2", language=b)]
    s.validate()
    assert s.speaker_target(0) == b          # spoken a -> translate to b
    assert s.speaker_target(1) == a          # speaks b -> translated into a (the other side)
    s.language.target_language = None
    assert s.speaker_target(0) is None and s.speaker_target(1) is None
    s.speakers[1].target = a
    assert s.speaker_target(1) == a          # explicit per-speaker target wins


def test_newer_version_rejected(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"version": 999}), encoding="utf-8")
    with pytest.raises(config.SettingsError):
        config.load(p)
