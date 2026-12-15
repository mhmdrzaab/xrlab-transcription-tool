# Local Speech-to-Text & Translation (offline)

Status: **Phase 3 (integration)**. The app runs the real engine.

```bat
start.bat                                                 :: the app (F8 start/stop, F11 audience fullscreen)
start.bat --ui-demo                                       :: same UI on a scripted simulator, no engine
.venv\Scripts\python -m tools.ui_screenshots              :: every UI state, dark + light -> docs\ui
```

Session folders (`sessions\<date>_<time>_<title>\`): `transcript\` (txt per language, bilingual txt, .srt
subtitles, json), `audio\` (one WAV per speaker, native rate, 24-bit, if recording is on), `data\`
(`session.jsonl` crash-safe master record, rejected segments, log), `session_info.json`, `README.txt`.

Remote control: Session tab → *Remote control* → scan the QR code with a phone/iPad on the same Wi-Fi.

Fonts: drop any `.ttf`/`.otf` into `assets\fonts\custom\` and choose it under Appearance → Typography.

Sources per speaker (Input tab): a microphone **channel** (multi-channel receivers such as a DJI Mic 3
appear as one device with several channels), **one program** (Windows process loopback; a browser means
all its tabs), or **system audio** (everything except this app).

## Headless use

```bat
start.bat --file recording.wav --lang de --target en      :: file, as fast as possible
start.bat --file recording.wav --lang de --realtime       :: paced: shows provisional text + latency
start.bat --live --lang en --target de                    :: live microphone, Ctrl+C to stop
```

Each run writes `sessions\YYYY-MM-DD_HH-MM-SS\` (`session.jsonl`, `transcript_<lang>.txt`,
`transcript.json`, `session.log`, `rejected_segments.jsonl`).

## Evaluation

```bat
.venv\Scripts\python -m tools.gen_test_audio            :: synthetic corpus (noise, TTS) - not for accuracy claims
.venv\Scripts\python -m tools.eval silence              :: noise beds must give 0 accepted segments
.venv\Scripts\python -m tools.eval gate_stress          :: noise fed straight to Whisper, gate must reject all
.venv\Scripts\python -m tools.eval hallucination        :: speech-like noise, trailing-off speech
.venv\Scripts\python -m tools.eval wer tests\data\de --lang de   :: WER/CER on REAL recordings + .txt refs
.venv\Scripts\python -m tools.eval latency file.wav --lang de --target en
.venv\Scripts\python -m tools.eval switch               :: de -> en swap mid-session
.venv\Scripts\python -m tools.mt_bench                  :: translation engines, chrF + latency + VRAM
.venv\Scripts\python -m tools.soak --minutes 30         :: latency / memory trends
```

Real recordings go into `tests\data\de\` and `tests\data\en\` (`name.wav` + `name.txt`).

## Setup (one time, online)

```bat
setup.bat
```

This creates `.venv`, installs dependencies (frozen to `requirements.lock.txt`), generates
synthetic smoke-test audio with the offline Windows voices, downloads/converts every model into
`.\models` (manifest with sha256 in `models\manifest.json`), downloads the Inter font into
`.\assets\fonts`, and runs the diagnostic.

| Model | Source | Use |
|---|---|---|
| `models/whisper/large-v3-turbo` | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | Tier 1 (live) |
| `models/whisper/large-v3` | `Systran/faster-whisper-large-v3` | Tier 2 (canonical) |
| `models/vad/silero_vad.onnx` | snakers4/silero-vad v5.1.2 | VAD |
| `models/translation/opus-mt-de-en`, `opus-mt-en-de` | Helsinki-NLP, converted to CTranslate2 fp16 | MT candidate A |
| `models/translation/nllb-200-distilled-600M` | facebook, converted to CTranslate2 fp16 | MT candidate B |

## Run (offline)

```bat
start.bat --diagnostic
```

At runtime the app sets `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`, loads models only from
local paths, and installs a network guard that blocks (and counts) every non-loopback connection.

## Tests

```bat
.venv\Scripts\python -m pytest
```

## Moving to another PC

Everything uses project-relative paths. Copy the folder **without** `.venv` and run `setup.bat`
there (the venv is machine-specific). `models\` can be copied to skip the downloads.
