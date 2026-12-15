import pytest

from src import languages
from src.languages import Language, TranslationModelSpec


def test_launch_set():
    codes = [l.code for l in languages.all_languages()]
    assert codes[:2] == ["de", "en"]
    assert languages.get("de").native_name == "Deutsch"
    assert languages.get("en").native_name == "English"
    for l in languages.all_languages():
        assert l.glossary == ()  # vocabulary biasing off by default
        assert l.artifact_phrases


def test_duplicate_registration_rejected():
    with pytest.raises(ValueError):
        languages.register_language(Language("de", "X", "de", "deu_Latn"))


def test_dummy_third_language_registers_without_code_changes(tmp_path, monkeypatch):
    """Adding a language = registry entry + model; nothing else."""
    from src import paths
    monkeypatch.setattr(paths, "TRANSLATION_MODELS", tmp_path)
    fr = Language("fr", "Français", "fr", "fra_Latn", artifact_phrases=("Sous-titres réalisés par",))
    spec = TranslationModelSpec("opus-mt", "opus-mt-de-fr", "Helsinki-NLP/opus-mt-de-fr", pairs=(("de", "fr"),))
    languages.register_language(fr)
    languages.register_translation_model(spec)
    try:
        assert languages.get("fr").native_name == "Français"
        assert ("de", "fr") not in languages.installed_pairs()  # model not installed yet
        (tmp_path / "opus-mt-de-fr").mkdir()
        (tmp_path / "opus-mt-de-fr" / "model.bin").write_bytes(b"x")
        assert ("de", "fr") in languages.installed_pairs()
        assert "fr" in languages.target_options("de")
        # settings accept the new language without code changes
        import config
        s = config.Settings()
        s.language.source_language, s.language.target_language = "fr", None
        s.validate()
        s.language.source_language, s.language.target_language = "de", "fr"
        s.validate()
    finally:
        languages.unregister_translation_model(spec)
        languages.unregister_language("fr")


def test_nllb_serves_all_registered_pairs():
    nllb = next(m for m in languages.translation_models() if m.engine == "nllb")
    assert nllb.serves("de", "en") and nllb.serves("en", "de")
    assert not nllb.serves("de", "de")
