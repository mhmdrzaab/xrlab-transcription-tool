"""Project-relative paths. Nothing in the app may use absolute, machine-specific paths."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
WHISPER_MODELS = MODELS / "whisper"
VAD_MODELS = MODELS / "vad"
TRANSLATION_MODELS = MODELS / "translation"
MODEL_MANIFEST = MODELS / "manifest.json"
ASSETS = ROOT / "assets"
FONTS = ASSETS / "fonts"
SESSIONS = ROOT / "sessions"
SETTINGS_FILE = ROOT / "settings.json"
DIAGNOSTICS_OUT = ROOT / "diagnostics"
TEST_DATA = ROOT / "tests" / "data"

# Model directory names (the only place they are spelled out).
WHISPER_LIVE = "large-v3-turbo"
WHISPER_CANONICAL = "large-v3"
SILERO_VAD_FILE = VAD_MODELS / "silero_vad.onnx"
