"""Language registry: the ONLY module that knows about specific languages.

Adding a language = add a `Language` entry (+ translation model specs, test
recordings and artifact phrases). No engine, quality-gate, writer or UI code changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from src import paths


@dataclass(frozen=True)
class Language:
    code: str                      # ISO 639-1, used as our internal id
    native_name: str               # display name in the language itself
    whisper_code: str              # Whisper `language=` value
    nllb_code: str                 # NLLB-200 / FLORES-200 code
    # Known Whisper hallucinations on silence/noise. Substring match, or "=phrase" for a whole-segment match
    # (for phrases that are also normal speech; they still pass when VAD + model are clearly confident).
    artifact_phrases: tuple[str, ...] = ()
    glossary: tuple[str, ...] = ()           # empty by default (vocabulary biasing OFF)
    abbreviations: tuple[str, ...] = ()      # tokens ending in "." that do NOT end a sentence


@dataclass(frozen=True)
class TranslationModelSpec:
    """One installable translation model. `pairs` lists the (src, tgt) it serves."""
    engine: str                    # "opus-mt" (per pair) or "nllb" (multilingual)
    dir_name: str                  # folder under models/translation
    hf_repo: str                   # used only by setup (online), never at runtime
    pairs: tuple[tuple[str, str], ...] | None = None  # None = every pair of registered langs with an nllb_code

    @property
    def path(self) -> Path:
        return paths.TRANSLATION_MODELS / self.dir_name

    def is_installed(self) -> bool:
        return (self.path / "model.bin").is_file()

    def serves(self, src: str, tgt: str) -> bool:
        if src == tgt:
            return False
        if self.pairs is None:
            return bool(_LANGS.get(src) and _LANGS.get(tgt) and _LANGS[src].nllb_code and _LANGS[tgt].nllb_code)
        return (src, tgt) in self.pairs


_LANGS: dict[str, Language] = {}
_MODELS: list[TranslationModelSpec] = []


def register_language(lang: Language) -> None:
    if not lang.code or lang.code in _LANGS:
        raise ValueError(f"Language code invalid or already registered: {lang.code!r}")
    _LANGS[lang.code] = lang


def unregister_language(code: str) -> None:
    """Test helper."""
    _LANGS.pop(code, None)


def register_translation_model(spec: TranslationModelSpec) -> None:
    _MODELS.append(spec)


def unregister_translation_model(spec: TranslationModelSpec) -> None:
    if spec in _MODELS:
        _MODELS.remove(spec)


def get(code: str) -> Language:
    try:
        return _LANGS[code]
    except KeyError:
        raise KeyError(f"Language {code!r} is not registered") from None


def all_languages() -> list[Language]:
    return list(_LANGS.values())


def translation_models() -> list[TranslationModelSpec]:
    return list(_MODELS)


def engines_for_pair(src: str, tgt: str, installed_only: bool = True) -> list[TranslationModelSpec]:
    return [m for m in _MODELS if m.serves(src, tgt) and (m.is_installed() or not installed_only)]


def installed_pairs() -> list[tuple[str, str]]:
    codes = list(_LANGS)
    return [(s, t) for s in codes for t in codes if s != t and engines_for_pair(s, t)]


def target_options(src: str) -> list[str]:
    """Targets selectable for a spoken language (UI adds "Off")."""
    return [t for (s, t) in installed_pairs() if s == src]


# --------------------------------------------------------------------------
# Launch set
# --------------------------------------------------------------------------
register_language(Language(
    code="de", native_name="Deutsch", whisper_code="de", nllb_code="deu_Latn",
    artifact_phrases=(
        "Untertitel der Amara.org-Community",
        "Untertitel im Auftrag des ZDF",
        "Untertitelung des ZDF",
        "Untertitelung im Auftrag des ZDF",
        "Vielen Dank fürs Zuschauen",
        "Vielen Dank für's Zuschauen",
        "Danke fürs Zuschauen",
        "Bis zum nächsten Mal",
        "Copyright WDR",
        "Untertitel",                 # catches "Untertitelung. BR 2018", "Untertitel von ..." (measured)
        "=Vielen Dank", "=Danke", "=Danke schön", "=Tschüss", "=Ja", "=Okay",
    ),
    abbreviations=("z.B.", "z. B.", "d.h.", "u.a.", "bzw.", "ca.", "Dr.", "Nr.", "usw.", "etc.", "evtl.",
                   "ggf.", "Hr.", "Fr.", "Prof.", "St.", "vgl.", "inkl.", "zzgl.", "Abb.", "Bd.", "S."),
))
register_language(Language(
    code="en", native_name="English", whisper_code="en", nllb_code="eng_Latn",
    artifact_phrases=(
        "Thank you for watching",
        "Thanks for watching",
        "Subtitles by the Amara.org community",
        "Please subscribe",
        "Like and subscribe",
        "Subtitles by",
        "=Thank you", "=Thanks", "=Bye", "=You", "=Okay", "=So",
    ),
    abbreviations=("Mr.", "Mrs.", "Ms.", "Dr.", "e.g.", "i.e.", "etc.", "vs.", "Prof.", "St.", "No.", "approx.",
                   "Fig.", "Inc.", "Ltd."),
))

register_translation_model(TranslationModelSpec(
    engine="opus-mt", dir_name="opus-mt-de-en", hf_repo="Helsinki-NLP/opus-mt-de-en", pairs=(("de", "en"),)))
register_translation_model(TranslationModelSpec(
    engine="opus-mt", dir_name="opus-mt-en-de", hf_repo="Helsinki-NLP/opus-mt-en-de", pairs=(("en", "de"),)))
register_translation_model(TranslationModelSpec(
    engine="nllb", dir_name="nllb-200-distilled-600M", hf_repo="facebook/nllb-200-distilled-600M", pairs=None))
