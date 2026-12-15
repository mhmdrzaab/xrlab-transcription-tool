# XR+LAB Transcription Tool

**Live speech-to-text and translation for talks, panels and workshops, running entirely on your own PC.**

Speakers talk, and the app writes down what they say and translates it (German ⇄ English and more) within about a second. The text appears on a projector or second screen for the audience. Nothing is sent to the internet: recognition and translation run locally on your graphics card.

![A live session: the transcript with translations on the left, the audience preview on the right](docs/screenshots/live-session-dark.png)

---

## What it does

- 🎙️ **Several speakers at once.** Each speaker gets their own microphone, or one channel of a multi-channel receiver such as a DJI Mic. You can also capture **one program** (a browser, a video call) or **all system audio**.
- 🌍 **Live translation.** Each speaker can have their own language. The app translates every sentence into the other language (interpreter mode) or into a language you choose.
- 🖥️ **An audience screen.** A clean full-screen caption view for the projector or a second monitor (F11). You choose the theme, colours, text size, font and layout.
- 📱 **Phone remote control.** Scan a QR code and start, stop or adjust the session from a phone or tablet on the same Wi-Fi.
- 🔒 **Fully offline.** After the one-time setup no internet is needed. The app actively blocks outgoing network connections.
- 💾 **Everything is saved.** Each session gets its own folder with text per language, a bilingual transcript, `.srt` subtitles, JSON and, optionally, one audio file per speaker.

| Speakers and inputs | Audience preview |
|---|---|
| ![Choosing a source, channel, colour and language for each speaker](docs/screenshots/speakers-and-inputs-light.png) | ![The audience preview with four speakers](docs/screenshots/audience-preview-light.png) |

<p align="center"><img src="docs/screenshots/audience-screen-dark.png" width="330" alt="The full-screen audience view"><br><em>The audience screen, as seen on the projector</em></p>

---

## What you need

| | |
|---|---|
| **System** | Windows 10 or 11, 64-bit |
| **Graphics card** | An NVIDIA GPU with a current driver; **8 GB of video memory or more** recommended. Speech recognition runs on the GPU only. |
| **Python** | Python **3.11** (64-bit), installed once: `winget install -e --id Python.Python.3.11 --scope user` |
| **Disk space** | About **10 GB** for the speech and translation models |
| **Internet** | Only once, during setup, to download the models |

## Install

1. **Download** the app: the green **Code** button on this page → **Download ZIP**. Unzip it to a normal folder, e.g. `C:\Apps\XR+LAB Transcription Tool`. If you use Git, `git clone` works too.
2. **Double-click `setup.bat`.** It creates a Python environment, installs the dependencies, downloads the models (several GB, so give it time), puts a shortcut on your Desktop and runs a short self-check.
3. **Done.** From now on the app runs offline.

## Use

1. Start it with the Desktop shortcut or `start.bat`. The first start can take up to a minute while the models load onto the GPU.
2. **Input** tab: give each speaker a source, then choose what they speak and what to translate into.
3. Press **F8** to start or stop listening.
4. Click **Open audience**, drag the window to the projector, and press **F11** for full screen.
5. Optional: on the **Session** tab, open *Remote control* and scan the QR code with your phone.

Your sessions are saved in the `sessions\` folder next to the app, one folder per session:

```
sessions\2026-11-27_0915_Conference-Day-1\
  transcript\   text per language, bilingual text, .srt subtitles, json
  audio\        one WAV per speaker (if "Record audio" is on)
  data\         crash-safe master record and log
```

**Own fonts:** copy `.ttf` or `.otf` files into `assets\fonts\custom\` and choose them under *Appearance → Typography*.

### Troubleshooting

| Problem | What to do |
|---|---|
| "Python 3.11 is not installed" | Install it (see *What you need*) and start again. |
| The window does not open | Run `start.bat --diagnostic` and read the output. |
| No microphone or program listed | Windows Settings → Privacy → Microphone, then restart the app. |
| Out of GPU memory | Close other GPU-heavy programs (games, video editors). |
| Moved the folder to another PC | Copy the whole folder and run `setup.bat` there once. |

---

## Customizing it for your event

The app is designed to be restyled. The **Appearance** tab already lets you pick a dark, light or custom theme with your own accent colour, and the audience screen's fonts, size and layout. A fuller event look (your own palette, logo, title and texts) takes only a few small changes in the code:

- `src/gui/theme/tokens.py`: the colour palettes. Add your own next to Dark and Light.
- `config.py`: the default settings, including the brand text shown in the header (`brand`).
- `assets/icon/` and `assets/fonts/`: the app icon and fonts.

An example of a complete event customization is the version made for the **Forum12** symposium. It is kept in this repository as the tag [`forum12-edition`](../../tree/forum12-edition).

**Want this for your own conference or symposium?** I'm happy to do the customization for you, or to walk you through it in a short call. Get in touch via [my GitHub profile](https://github.com/mhmdrzaab).

---

## For developers

<details>
<summary>Command line, evaluation, tests and project layout</summary>

### Headless use

```bat
start.bat --file recording.wav --lang de --target en      :: file, as fast as possible
start.bat --file recording.wav --lang de --realtime       :: paced: shows provisional text + latency
start.bat --live --lang en --target de                    :: live microphone, Ctrl+C to stop
start.bat --ui-demo                                       :: the UI on a scripted simulator, no engine
start.bat --diagnostic                                    :: offline self-check
```

### Models

`setup.bat` downloads and converts every model into `.\models` (with sha256 checksums in `models\manifest.json`).

| Model | Source | Use |
|---|---|---|
| `models/whisper/large-v3-turbo` | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` | Tier 1 (live) |
| `models/whisper/large-v3` | `Systran/faster-whisper-large-v3` | Tier 2 (final) |
| `models/vad/silero_vad.onnx` | snakers4/silero-vad v5.1.2 | Voice activity detection |
| `models/translation/opus-mt-de-en`, `opus-mt-en-de` | Helsinki-NLP, converted to CTranslate2 fp16 | Translation (engine A) |
| `models/translation/nllb-200-distilled-600M` | Meta, converted to CTranslate2 fp16 | Translation (engine B) |

At runtime the app sets `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`, loads models only from local paths, and installs a network guard that blocks (and counts) every non-loopback connection.

### Evaluation

```bat
.venv\Scripts\python -m tools.gen_test_audio            :: synthetic test corpus (noise, TTS)
.venv\Scripts\python -m tools.eval silence              :: noise beds must give 0 accepted segments
.venv\Scripts\python -m tools.eval gate_stress          :: noise fed straight to Whisper, gate must reject all
.venv\Scripts\python -m tools.eval hallucination        :: speech-like noise, trailing-off speech
.venv\Scripts\python -m tools.eval wer tests\data\de --lang de   :: WER/CER on real recordings + .txt refs
.venv\Scripts\python -m tools.eval latency file.wav --lang de --target en
.venv\Scripts\python -m tools.mt_bench                  :: translation engines: chrF, latency, VRAM
.venv\Scripts\python -m tools.soak --minutes 30         :: latency / memory trends
.venv\Scripts\python -m tools.ui_screenshots            :: every UI state, dark + light -> docs\ui
```

Test audio is not stored in the repository. `setup.bat` creates the smoke-test clips and `tools.gen_test_audio` creates the synthetic corpus. Real recordings go into `tests\data\de\` and `tests\data\en\` (`name.wav` + `name.txt`).

### Tests

```bat
.venv\Scripts\python -m pytest
```

### Layout

```
app.py            entry point (GUI, headless, diagnostic)
config.py         typed, validated settings (settings.json)
src/audio/        capture, per-program loopback, VAD, noise gate, crosstalk
src/engine/       two-tier Whisper recognition, quality gate, reconciliation
src/translation/  CTranslate2 translation engines
src/core/         session pipeline, writers, stats
src/gui/          PySide6 interface, theme tokens, audience window
src/remote/       phone remote (local web server + page)
tools/            setup, evaluation, screenshots, icon
docs/             development reports and evaluation results
```

</details>

---

## License

The code is released under the **[MIT License](LICENSE)**: you may use, change and share it freely, also commercially, as long as the copyright notice stays with it.

The models and fonts are downloaded or bundled under their own licenses:

- Whisper and faster-whisper models: MIT. Silero VAD: MIT.
- OPUS-MT (Helsinki-NLP): CC-BY 4.0.
- **NLLB-200 (Meta): CC-BY-NC 4.0, which means non-commercial use only.** For commercial use, use the OPUS-MT engine.
- Fonts Inter, IBM Plex Mono and JetBrains Mono: SIL Open Font License. The license texts are in `assets/fonts/`.

## Credits

Built by **[Mohammad Bidhendi](https://github.com/mhmdrzaab)** at the **XR+LAB, HFT Stuttgart**. Feedback and ideas are welcome: open an issue on this page.
