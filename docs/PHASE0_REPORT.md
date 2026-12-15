# Phase 0 Report: Foundation

Date: 2026-11-12. Built on the **development laptop**, not on the target XR PC (see STATUS).

## STATUS

Phase 0 is complete on this machine. `setup.bat` runs end to end, and `start.bat --diagnostic` returns **0 FAIL, 1 WARN, 20 checks**.

- **NOT VERIFIED: RTX 5080 / Blackwell compatibility.** The prompt's first Phase 0 requirement cannot be met here. This laptop has an RTX 3070 Ti Laptop GPU (Ampere, compute capability 8.6). A pass on Ampere does not prove Blackwell (sm_120) support. **Action on the XR PC:** copy the folder without `.venv`, run `setup.bat`, then run `start.bat --diagnostic`. The diagnostic prints the GPU name, the compute capability and a real float16 inference per model.
- The project root is `C:\Users\mhmdr\Desktop\Speech to Text`. All code uses project-relative paths (`src/paths.py`), so it can move to `C:\Users\XR PC\Desktop\Speech to Text` unchanged.

## VERIFIED HARDWARE (this laptop)

| Item | Value | Tag |
|---|---|---|
| GPU | NVIDIA GeForce RTX 3070 Ti Laptop GPU, 8.0 GB, compute capability 8.6 | VERIFIED |
| Driver | 617.42, driver CUDA 13.4 | VERIFIED |
| CUDA user-space | `nvidia-cublas-cu12` 12.9.2.10, `nvidia-cudnn-cu12` 9.28.1.4 (pip wheels, DLL dirs registered at startup) | VERIFIED |
| CTranslate2 | 4.9.0, 1 CUDA device, compute types include float16/bfloat16/int8_float16 | VERIFIED |
| faster-whisper | 1.2.1 | VERIFIED |
| Python | 3.11.9 (installed per-user via winget during this phase) | VERIFIED |
| CPU fallback | none. Every model is created with `device="cuda"`, and a test proves an invalid CUDA device raises instead of falling back | VERIFIED |

## GPU inference proof (`start.bat --diagnostic`)

The smoke audio is **synthetic** (Windows SAPI voices Hedda de-DE / David en-US), so it is only a "does it run" check. **These numbers are not accuracy measurements.**

| Model | Load | VRAM delta | de 7.0 s audio (warm) | en 6.3 s audio (warm) | Tag |
|---|---|---|---|---|---|
| large-v3-turbo fp16 | 2.7 s | +2.10 GB | 0.34 s | 0.32 s | VERIFIED |
| large-v3 fp16 | 3.5 s | +3.53 GB | 0.67 s | 0.63 s | VERIFIED |

Transcripts:
- large-v3 de/en and turbo en matched the TTS script word for word (the number came out as "10").
- **turbo de produced "ungefähr hr 10 Minuten"**, with a spurious "hr" token, reproducibly over 2 runs. That is a small Tier-1 (provisional) error on synthetic audio. It is exactly the kind of output Tier 2 replaces, but it is noted here and must be watched in Phase 1.

## AUDIO

- WASAPI enumeration: 1 input on this laptop, `Microphone Array (Intel Smart Sound Technology)`, native 48000 Hz, 2 ch. VERIFIED
- The selected mic (system default, nothing hard-coded) opened at its **native** 48 kHz, and 1 s was read (48000 samples). VERIFIED
- Silero VAD v5.1.2 ONNX on onnxruntime CPU: max speech probability 0.012 on digital silence and 1.000 on smoke speech. VERIFIED
- Resampling via `soxr` HQ in `src/audio/wavio.py`. Used for files only; the live-capture path is Phase 1. PARTIALLY VERIFIED

## DE → EN / EN → DE (load and run check only; benchmark is Phase 1/3)

| Engine | Pair | VRAM | Latency (1 sentence, warm) | Output | Tag |
|---|---|---|---|---|---|
| opus-mt-de-en (CT2 fp16) | de→en | +0.12 GB | 84 ms | "We're starting the investigation of space today." | VERIFIED runs |
| opus-mt-en-de (CT2 fp16) | en→de | +0.12 GB | 70 ms | "Wir beginnen heute mit der Inspektion des Raumes." | VERIFIED runs |
| NLLB-200-distilled-600M (CT2 fp16) | de→en | +1.16 GB total | 221 ms | "We're going to start examining the room today." | VERIFIED runs |
| NLLB-200-distilled-600M | en→de | (same) | 201 ms | "Wir beginnen heute mit der Inspektion des Raumes." | VERIFIED runs |

Opus-MT translated "Raum" as "space" in this sentence and NLLB as "room". That is a single anecdote, not a result. The 30-sentence chrF/latency/VRAM benchmark that picks the defaults is **NOT VERIFIED (not done yet)**.

## CONTINUOUS SPEECH / MULTI-SPEAKER

Not in Phase 0 scope. NOT VERIFIED.

## PERFORMANCE

- **WARN, VRAM:** with all 5 models loaded at once, the GPU reports **7.98 / 8.00 GB in use**. On this 8 GB laptop that is at the limit and risks spilling into shared memory. Mitigation for Phase 1: load only the selected translation engine per pair. Opus-MT for both directions is about 0.25 GB, which gives an estimated ~6 GB total (estimate, NOT VERIFIED). On the 16 GB RTX 5080 this is not expected to be a problem (NOT VERIFIED).
- p50/p90/p99 latencies: none yet (needs the streaming engine, Phase 1).

## OFFLINE

- Offline flags `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, `HF_DATASETS_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY` are set by `app.py` before any import, and again in `start.bat`. VERIFIED
- A **network guard** (`src/runtime_env.py`) blocks and counts every non-loopback socket connection at runtime. The full diagnostic loaded every model with **0 blocked attempts**. VERIFIED
- Models load only from local paths (`local_files_only=True`). VERIFIED
- Test with the network adapter actually disabled: **NOT VERIFIED**. I did not change system network settings; the guard is the in-process equivalent.

## TESTS

`.venv\Scripts\python -m pytest`: **18 passed** in 4.3 s. VERIFIED

- `test_languages.py`: launch set, duplicate rejection, a **dummy third language (fr) registers and becomes selectable with no engine code changes**, and NLLB serves every registered pair.
- `test_config.py`: defaults, round-trip, validation rejections, refusal of a newer settings version.
- `test_offline.py`: offline flags; the guard blocks external hosts and allows loopback; no URLs in runtime code; no `de`/`en` hard-coding outside the registry.
- `test_gpu_smoke.py`: turbo transcribes on CUDA; an invalid CUDA device raises (no silent CPU fallback).

## UI SCREENSHOTS

None. The UI is Phase 2.

## FILES CHANGED (all new)

```text
app.py  config.py  setup.bat  start.bat  requirements.txt  requirements-convert.txt
requirements.lock.txt  pytest.ini  README.md  .gitignore
src/paths.py  src/runtime_env.py  src/languages.py
src/audio/{vad.py, devices.py, wavio.py}
src/translation/{base.py, ctranslate_engine.py}
src/diagnostics/diagnostic.py
tools/setup_models.py  tools/make_smoke_audio.ps1
tests/{conftest.py, test_languages.py, test_config.py, test_offline.py, test_gpu_smoke.py}
tests/data/smoke/{de,en}_smoke.{wav,txt}   (synthetic)
models/ (~5.9 GB, with manifest.json: source repo, revision, sha256 per file)
assets/fonts/ (Inter 4.0, SIL OFL)
```

## KNOWN LIMITATIONS

1. RTX 5080 support has not been checked yet; it has to be run on the XR PC.
2. Hugging Face downloads were cut off repeatedly with connection resets (WinError 10054). `setup_models.py` now downloads one connection at a time, without Xet, with 8 resume/retry attempts, and skips models already installed. It succeeded on the third run.
3. transformers 5.22 prints a warning about an "incorrect regex pattern" when loading the NLLB tokenizer. The output looked correct on the test sentences. Tokenization must be checked in the translation benchmark before NLLB can become a default.
4. Existing models from older "Transcription Tool" builds in `Documents\Codex\...` were found and **intentionally not reused** (the prompt requires a clean structure). The fresh downloads have recorded provenance.
5. `torch` (CPU) is in the venv only for one-time model conversion. It is not imported at runtime.
6. winget was run with `--accept-source-agreements`, which accepted the msstore source terms on this machine.

## NEXT STEP

Phase 1, headless engine. Before that, ideally run `setup.bat` and `start.bat --diagnostic` on the XR PC and send me the output, so that the Blackwell question is settled.
