"""Typed, validated, versioned settings stored as JSON (settings.json in the project root)."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from src import paths

log = logging.getLogger(__name__)

SETTINGS_VERSION = 2
MAX_SPEAKERS = 8
SOURCE_KINDS = ("mic", "system", "app")
TARGET_AUTO = "auto"       # speaker target = the other side of the session pair (interpreter mode)
LANG_AUTO = "auto"         # speaker language detected per utterance among the installed languages (de / en)
THEMES = ("dark", "light", "custom")
ACCENT_PRESETS = ("red", "blue", "green", "violet", "magenta", "amber", "teal")
CAPTION_PX_RANGE = (16, 120)
AUDIENCE_STYLES = ("rolling", "stream", "teleprompter", "still")
PARAGRAPH_RULES = ("pause_or_speaker", "pause_or_length", "pause", "speaker", "never")


def is_hex(c) -> bool:
    return isinstance(c, str) and len(c) == 7 and c.startswith("#") and all(
        ch in "0123456789abcdefABCDEF" for ch in c[1:])
SPEAKER_COLOR_PRESETS = ("blue", "amber", "green", "violet", "pink", "cyan", "yellow", "white")


class SettingsError(ValueError):
    pass


@dataclass
class SpeakerSettings:
    name: str = "Speaker 1"
    source: str = "mic"                 # mic | system (everything except this app) | app (one program)
    device: str | None = None           # mic: device name; None = system default input
    channel: int | None = None          # mic: 0-based hardware channel; None = mix all channels
    app_exe: str | None = None          # app: executable name, resolved to a running PID at start
    app_title: str = ""                 # app: last seen window title (display only)
    language: str = ""                  # spoken language; "" = session spoken language; "auto" = detect
    target: str | None = TARGET_AUTO    # auto | language code | None (= off)
    color: str = ""                     # "" = automatic, preset name (blue, amber, ...) or "#RRGGBB"


@dataclass
class AudioSettings:
    save_raw_audio: bool = False
    # clip-on mics hearing each other (several speakers on one receiver): quieter copies of a voice on the
    # other channels are lowered before speech detection. Strength 1 (gentle) .. 10 (strong).
    crosstalk: bool = True
    # amplification: play the mics live through an audio output (e.g. the jack cabled to the mixer)
    amplify: bool = False
    amplify_device: str | None = None    # output device name; None = Windows default output
    amplify_volume: int = 100            # percent, 0..400
    amplify_only_active: bool = True     # only the person speaking (uses mic separation): less echo, less feedback
    crosstalk_strength: int = 7          # 7: tuned on a DJI Mic 3 session (19 doubled sentences -> 0)
    # v1 fields, kept so old settings files load; migrated into `speakers`
    mic1_device: str | None = None
    mic2_device: str | None = None
    speaker1_name: str = "Speaker 1"
    speaker2_name: str = "Speaker 2"


@dataclass
class VadSettings:
    speech_threshold: float = 0.5
    min_speech_ms: int = 250
    end_silence_ms: int = 600
    pre_roll_ms: int = 300
    post_pad_ms: int = 150
    max_utterance_s: float = 7.0
    overlap_s: float = 0.45
    noise_gate_margin_db: float = 6.0


@dataclass
class LanguageSettings:
    source_language: str = ""          # session spoken language (filled from the registry on first run)
    target_language: str | None = None  # session translation target; None = off
    translation_engine: dict[str, str] = field(default_factory=dict)  # "src>tgt" -> engine
    glossary: dict[str, str] = field(default_factory=dict)            # per source language; EMPTY by default


@dataclass
class AppearanceSettings:
    theme: str = "dark"                 # dark | light | custom
    accent: str = "red"                 # custom theme: preset name or "#RRGGBB" (dark / light use red)
    custom_base: str = "dark"           # custom theme: dark | light
    glow: int = 70                      # audience background light, 0..100
    transcript_px: int = 19
    caption_px: int = 56
    reduce_motion: bool = False
    low_conf_underline: bool = False
    glow_motion: bool = True            # the audience light drifts very slowly (off with "reduce motion")
    ui_font: str = ""                   # "" = Inter
    caption_font: str = ""              # audience captions; "" = same as the interface
    brand: str = "XR+LAB"
    title: str = "The Transcription Tool"


@dataclass
class DisplaySettings:
    """Audience window (and its preview)."""
    shows: str = "translation_original"  # translation_original | translation | original
    layout: str = "flow"                 # flow (one continuous paragraph) | shared (passages) | side_by_side
    paragraph_pause_s: float = 6.0       # flow: a pause at least this long starts a new paragraph
    paragraph_max_chars: int = 360       # flow: a paragraph longer than this breaks at the next sentence end
    # how text moves on the audience screen (continuous paragraph and side by side):
    #   rolling      new sentences rise in, older lines glide up (paragraph-aware dimming)
    #   stream       each sentence is revealed word by word at reading pace (speeds up when text waits)
    #   teleprompter the text scrolls continuously, at a speed that follows how much is waiting
    #   still        no motion at all
    style: str = "rolling"
    speaker_style: str = "color"         # color (one flowing text) | color_newline (new line per speaker)
    paragraphs: str = "pause_or_speaker" # pause_or_speaker | pause_or_length | pause | speaker | never
    timing: str = "translated"           # translated | immediate
    orientation: str = "portrait"        # portrait | landscape
    history: int = 3                     # passages visible
    speaker_names: bool = True           # every layout: a small name at each speaker change
    title: str = ""                      # small title above the rule; "" = app title


@dataclass
class Settings:
    version: int = SETTINGS_VERSION
    speakers: list = field(default_factory=lambda: [SpeakerSettings()])
    audio: AudioSettings = field(default_factory=AudioSettings)
    vad: VadSettings = field(default_factory=VadSettings)
    language: LanguageSettings = field(default_factory=LanguageSettings)
    appearance: AppearanceSettings = field(default_factory=AppearanceSettings)
    display: DisplaySettings = field(default_factory=DisplaySettings)
    sessions_dir: str = ""              # empty = <project>/sessions
    session_title: str = ""             # optional; becomes part of the session folder name
    remote_enabled: bool = False        # phone / tablet control on the local network (off by default)
    remote_port: int = 8765
    remote_key: str = ""                # secret in the link / QR code; generated on first use
    ui: dict = field(default_factory=dict)   # window geometry etc. (opaque to the engine)

    # ------------------------------------------------------------------
    def validate(self) -> None:
        from src import languages
        codes = {l.code for l in languages.all_languages()}
        if not self.language.source_language:
            self.language.source_language = languages.all_languages()[0].code
        if self.language.source_language not in codes:
            raise SettingsError(f"Unknown source language {self.language.source_language!r}")
        tgt = self.language.target_language
        if tgt is not None and (tgt not in codes or tgt == self.language.source_language):
            raise SettingsError(f"Invalid target language {tgt!r}")
        if not self.speakers:
            self.speakers = [SpeakerSettings()]
        if len(self.speakers) > MAX_SPEAKERS:
            raise SettingsError(f"At most {MAX_SPEAKERS} speakers")
        for i, sp in enumerate(self.speakers):
            if sp.source not in SOURCE_KINDS:
                raise SettingsError(f"speaker {i + 1}: unknown source {sp.source!r}")
            if sp.language and sp.language != LANG_AUTO and sp.language not in codes:
                raise SettingsError(f"speaker {i + 1}: unknown language {sp.language!r}")
            if sp.target not in (None, TARGET_AUTO) and sp.target not in codes:
                raise SettingsError(f"speaker {i + 1}: unknown target {sp.target!r}")
            if sp.channel is not None and not 0 <= sp.channel < 64:
                raise SettingsError(f"speaker {i + 1}: channel out of range")
            if sp.color and not (sp.color in SPEAKER_COLOR_PRESETS or
                                 (sp.color.startswith("#") and len(sp.color) == 7)):
                raise SettingsError(f"speaker {i + 1}: invalid colour {sp.color!r}")
        if not 0 <= self.audio.amplify_volume <= 400:
            raise SettingsError("audio.amplify_volume must be 0..400")
        if not 1 <= self.audio.crosstalk_strength <= 10:
            raise SettingsError("audio.crosstalk_strength must be 1..10")
        a = self.appearance
        if a.theme == "system":                         # removed option: Dark is the projection default
            a.theme = "dark"
        if a.theme == "forum12":                        # event theme (tag forum12-edition): closest look
            a.theme, a.custom_base, a.accent = "custom", "dark", "magenta"
        if a.theme in ("dark", "light") and a.accent != "red":
            a.theme, a.custom_base = "custom", a.theme  # an accent other than red now lives in Custom
        if a.theme not in THEMES:
            raise SettingsError(f"Invalid theme {a.theme!r}")
        if a.accent not in ACCENT_PRESETS and not is_hex(a.accent):
            raise SettingsError(f"Invalid accent {a.accent!r}")
        if a.custom_base not in ("dark", "light"):
            raise SettingsError(f"Invalid custom_base {a.custom_base!r}")
        if not 0 <= a.glow <= 100:
            raise SettingsError("glow must be 0..100")
        if not 16 <= a.transcript_px <= 28:
            raise SettingsError("transcript_px must be 16..28")
        if not CAPTION_PX_RANGE[0] <= a.caption_px <= CAPTION_PX_RANGE[1]:
            raise SettingsError(f"caption_px must be {CAPTION_PX_RANGE[0]}..{CAPTION_PX_RANGE[1]}")
        d = self.display
        if d.speaker_style == "color_name":             # names are now one switch for every layout
            d.speaker_style = "color"
        if d.shows not in ("translation_original", "translation", "original"):
            raise SettingsError(f"Invalid display.shows {d.shows!r}")
        if not 1.0 <= d.paragraph_pause_s <= 60.0 or not 80 <= d.paragraph_max_chars <= 2000:
            raise SettingsError("display paragraph settings out of range")
        for name, allowed in (("speaker_style", ("color", "color_newline")),
                              ("paragraphs", PARAGRAPH_RULES), ("style", AUDIENCE_STYLES),
                              ("timing", ("translated", "immediate"))):
            if getattr(d, name) not in allowed:
                raise SettingsError(f"display.{name} must be one of {allowed}")
        if d.layout not in ("flow", "shared", "side_by_side") or d.orientation not in ("portrait", "landscape"):
            raise SettingsError("Invalid display layout/orientation")
        if not 1 <= d.history <= 8:
            raise SettingsError("display.history must be 1..8")
        v = self.vad
        if not 0.0 < v.speech_threshold < 1.0:
            raise SettingsError("vad.speech_threshold must be in (0,1)")
        for name in ("min_speech_ms", "end_silence_ms", "pre_roll_ms", "post_pad_ms"):
            if getattr(v, name) < 0:
                raise SettingsError(f"vad.{name} must be >= 0")
        if not 2.0 <= v.max_utterance_s <= 30.0:
            raise SettingsError("vad.max_utterance_s must be 2..30")
        if not 0.0 <= v.overlap_s < v.max_utterance_s / 2:
            raise SettingsError("vad.overlap_s out of range")

    # ------------------------------------------------------------------
    def speaker_language(self, i: int) -> str:
        return self.speakers[i].language or self.language.source_language

    def speaker_target(self, i: int) -> str | None:
        """Resolve 'auto': the session target, or - if this speaker speaks the target language - the
        session spoken language (German speaker -> English, English speaker -> German)."""
        sp = self.speakers[i]
        if self.speaker_language(i) == LANG_AUTO:
            # detected per utterance: 'auto' = translate into the other language of the session pair
            if sp.target == TARGET_AUTO:
                return TARGET_AUTO          # always the other language, even when the session target is Off
            return sp.target
        if sp.target != TARGET_AUTO:
            return sp.target if sp.target != self.speaker_language(i) else None
        lang = self.speaker_language(i)
        tgt = self.language.target_language
        if tgt is None:
            return None
        if tgt == lang:
            return self.language.source_language if self.language.source_language != lang else None
        return tgt

    def session_pair(self) -> tuple[str, str | None]:
        return self.language.source_language, self.language.target_language

    @property
    def sessions_path(self) -> Path:
        return Path(self.sessions_dir) if self.sessions_dir else paths.SESSIONS

    # ------------------------------------------------------------------
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        data = _migrate(dict(data))
        s = cls()
        for f in fields(cls):
            if f.name not in data:
                continue
            cur = getattr(s, f.name)
            val = data[f.name]
            if f.name == "speakers":
                if not isinstance(val, list):
                    raise SettingsError("speakers must be a list")
                known = {x.name for x in fields(SpeakerSettings)}
                s.speakers = [SpeakerSettings(**{k: v for k, v in d.items() if k in known}) for d in val]
            elif hasattr(cur, "__dataclass_fields__"):
                if not isinstance(val, dict):
                    raise SettingsError(f"Section {f.name!r} must be an object")
                known = {x.name for x in fields(cur)}
                unknown = set(val) - known
                if unknown:
                    log.warning("Ignoring unknown settings keys in %s: %s", f.name, sorted(unknown))
                setattr(s, f.name, type(cur)(**{k: v for k, v in val.items() if k in known}))
            else:
                setattr(s, f.name, val)
        s.validate()
        return s


def _migrate(data: dict) -> dict:
    v = data.get("version", 0)
    if v > SETTINGS_VERSION:
        raise SettingsError(f"settings.json version {v} is newer than this app ({SETTINGS_VERSION})")
    if v < 2 and "speakers" not in data:
        a = data.get("audio", {}) or {}
        sp = [asdict(SpeakerSettings(name=a.get("speaker1_name", "Speaker 1"), device=a.get("mic1_device")))]
        if a.get("mic2_device"):
            sp.append(asdict(SpeakerSettings(name=a.get("speaker2_name", "Speaker 2"), device=a.get("mic2_device"))))
        data["speakers"] = sp
    d = data.get("display")
    if isinstance(d, dict) and ("appear" in d or "overflow" in d):
        # two older options ("New sentences appear", "When the text reaches the top") became one Style
        appear, overflow = d.pop("appear", "fade"), d.pop("overflow", "glide")
        if "style" not in d:
            d["style"] = ("still" if appear == "instant" or overflow == "lines" else
                          "stream" if appear == "words" else "rolling")
    data["version"] = SETTINGS_VERSION
    return data


def load(path: Path = paths.SETTINGS_FILE) -> Settings:
    if not path.exists():
        s = Settings()
        s.validate()
        return s
    with open(path, encoding="utf-8") as fh:
        return Settings.from_dict(json.load(fh))


def save(settings: Settings, path: Path = paths.SETTINGS_FILE) -> None:
    settings.validate()
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(settings.to_json())
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
