# Phase 3 Report: Integration, New Sources, Redesign

Date: 2026-11-12. Hardware: development laptop (RTX 3070 Ti Laptop, 8 GB). The DJI Mic 3 was not connected.

## STATUS

The app (`start.bat`) now runs the **real engine** behind a redesigned UI in the visual language of your previous app:
- black canvas, red accent and tab underline, a compact settings column, a spacious audience surface;
- a separate audience window.

Requested additions:
- multi-channel inputs (one speaker per hardware channel, for the DJI Mic 3);
- **one program** as a source (process loopback);
- **system audio** as a source.

**105 tests passed** in a full run, including the new end-to-end test with the real engine inside the window. The UI and settings tests (39) were rerun after the last fixes and pass.

## WHAT WAS VERIFIED (this session)

| Claim | Evidence | Tag |
|---|---|---|
| Real engine in the GUI, end to end | `tests/test_engine_gui.py`. A separate process plays German speech; source = System audio. In the window: "Wir beginnen heute mit der Untersuchung des Raumes. Die Messung dauert ungefähr 10 Minuten." → "We're starting the investigation of space today." / "The measurement takes about 10 minutes." The audience preview got the passages, measured latency and GPU appeared, `session.jsonl` was written | VERIFIED |
| GUI responsiveness with the real engine | Heartbeat max stall **71 ms**, including the test's own 30 ms waits (spec: never freeze) | VERIFIED |
| Capture of one program | `ProcessLoopbackCapture` recorded only a separate player process (10.9 s, peak 0.45); the pipeline transcribed and translated it correctly | VERIFIED |
| System audio minus this app | Same mechanism, exclude mode with our PID: captured and transcribed | VERIFIED |
| One device, several speakers on separate channels | One WASAPI stream, three taps (ch 1, ch 2, mix) on the laptop mic array; one stream opened | VERIFIED (2-channel device) |
| **DJI Mic 3, 4 channels** | Generic multi-channel support is in place; the receiver itself was not tested | **NOT VERIFIED** (not connected) |
| Interpreter mode | Speaker 2 speaks the target language and is translated the other way (`speaker_target`, unit tests, simulator and screenshots) | VERIFIED (logic); the engine path was tested with one speaker |
| Settings v1 → v2 migration | Old mic1/mic2 settings become speakers (unit test) | VERIFIED |
| WCAG AA | Every text color on every surface, 2 themes × 4 accent presets; white text on the red button 5.1:1 | VERIFIED |
| Shortcuts | F8, Ctrl+, (toggle settings column), Ctrl+M / F2 (Input tab, focus on the source), Ctrl+1…5 (tabs), F11 (audience window / fullscreen), Esc, Ctrl+Shift+L, Ctrl+Shift+C, Ctrl+S: each triggered in a test | VERIFIED |

## BUGS FOUND AND FIXED IN THIS PHASE

1. **Engine stuck on "loading" forever.** The loader thread was starved while importing on a background thread as the GUI thread spun its event loop. Heavy modules are now imported first on the GUI thread.
2. **Metrics never updated** (latency, GPU, "Saved"). A Qt timer was started from the loader thread, which Qt silently ignores. Startup now finishes on the GUI thread through a signal.
3. **198 ms GUI freeze at Start.** The pipeline (VAD models, session folder, opening sources) was built on the GUI thread; it now runs on a worker thread. Pressing Stop while starting is remembered.
4. Seven design defects from the screenshot review: segmented-control artefacts, missing preview title, cramped bilingual columns next to the preview (now stacked with a `DEUTSCH → ENGLISH` label), live dot in accent instead of speaker colour, colliding meters with 4 speakers, truncated "Session language", red "Saved" link.
5. A false help text ("the light never sits behind the newest line") was replaced with a true one.
6. During the input test the main button said "Start listening" although it stops the test; it now says "Stop test".
7. Screenshot tool slowdown (about 25 s per image): deleted windows were never freed. The full set now renders in 17 s.

## DESIGN (what changed compared with your previous app, and why)

- **Kept:** black canvas, red accent system, tab underline, the right settings column with collapsible sections (red heading when open, thin dividers, small grey explanations), the portrait audience window with a glow and thin red rule, "Live monitor · operator only".
- **Improved:**
  - The empty space beside the preview now holds the **operator transcript** (aligned bilingual rows, speaker chips, translation states, Retry). A `Both / Transcript / Audience preview` switch chooses the view.
  - Each speaker gets a card: source (mic + channel / program / system), "Speaks" and "Translate to" (Auto = interpreter mode), a live meter, and a one-line summary of the resolved route.
  - Measured-value chips (GPU, latency) show "—" until measured.
  - Four accent presets.
  - The background-light intensity is adjustable.
  - The audience never shows a blank line: the original is shown while a translation is pending or failed.
- **Not adopted:** DeepL / online translation (the project rules forbid any cloud call) and the Gemma context option (not part of this project).

## SCREENSHOTS

`docs/ui/`: 13 states × dark/light × 1440×900/1920×1080, plus the audience window (`14_audience_window_*`):
01 loading · 02 ready · 03 calibrating · 04 conversation (2 speakers, interpreter mode) · 05 pending/failed · 06 translation off · 07 Input tab (4 speakers: DJI channels + Chrome) · 08 Appearance · 09 Display · 10 Translation · 11 toasts · 12 CPU fallback · 13 input test.

## FEEDBACK ROUND (2026-11-13)

| # | Request | Change | Status |
|---|---|---|---|
| 1 | `==References====External links==` in the English text | Cause: the speaker paused mid-sentence, so the finalizer emitted a lone tail ("gegeben.", "Juni 2010."), and Opus-MT de→en hallucinates Wikipedia markup for such fragments. Fixes: (a) the finalizer holds an unfinished sentence up to 2.5 s for its continuation; (b) fragments are translated as a continuation ("… gegeben."); (c) the quality gate rejects markup, URLs or HTML not in the source, with one retry as a continuation | VERIFIED on all 4 real cases from the session data plus unit tests |
| 2 | Background motion lags | Ribbons, body trails, mesh, dot grid and the preset machinery are removed. Only the soft light is left: optional, very slow drift, rendered at 1/8 resolution at 10 fps. The text is cached and never re-laid-out for it (about 5 ms per light frame at 1080p) | VERIFIED (test + measurement) |
| 3 | Sliders laggy | Cause: every slider tick regenerated the whole style sheet. Sizes and light now update only the views that use them; only theme, accent and fonts rebuild the theme. Large caption glyphs are now cached (`QT_MAX_CACHED_GLYPH_SIZE=320`): a full 1080p audience repaint dropped from 47 to ~20 ms | VERIFIED (test: no theme rebuild during 129 slider steps) |
| 4 | Keep the Forum12 palette as its own theme | Theme: Dark / Light / System / **Forum12** (magenta accent, violet-blue light, dark). It changes colours only. Fonts and title stay as set | VERIFIED |
| 5 | Audience window stays portrait in landscape | The window takes the new shape at once, keeping its centre. Each orientation remembers its own position and size; a fullscreen window stays fullscreen | VERIFIED (test) |
| 7a | Too many menus | Session: Languages, Recording & files, Remote, Recognition, Diagnostics. Appearance: Theme and colour, Typography, Audience background (2 controls), Motion and reading aids, Name. Display: Audience window (incl. orientation), What the audience sees (show, size, title), Speaker layout (only options that apply to the chosen layout), Fine-tuning (collapsed) | Done; judged by screenshots |
| 7b | Wheel must never change a value | Spin boxes, sliders and dropdowns ignore the wheel even when focused; it scrolls the panel instead | VERIFIED (test) |
| 7c/d | Old text should fade out; new text should arrive smoothly | Recency dimming by age: 100 % → 82 % → 68 % → 56 % → 45 %. The previous newest steps down while the new one arrives. New text fades in over 0.8 s and older lines glide up over 0.7 s. Passages fade in, and the one leaving fades out at the top. Every layout waits for the translation (or 4 s) so text never jumps | VERIFIED (tests, screenshot 19 mid-arrival); feel NOT VERIFIED on the projector |

Real-engine GUI test after these changes, with the moving light on: final latency 1.40 s median (1.33–1.41 s before), max GUI stall 69 ms. All 137 other tests pass.

New screenshots: `16_forum12*`, `17_passages*`, `18_landscape*` (audience window 1280×720), `19_arrival*`.

## FEEDBACK ROUND 2 (2026-11-13)

| Report | Cause found | Change | Status |
|---|---|---|---|
| Changing a speaker's colour does nothing | The audience used speaker colours only once 2+ different speakers had text on screen, and never for passage text | Colours (and names) follow the configured speakers. One speaker with a chosen colour also shows it | VERIFIED (test) |
| History contrast barely visible | Steps of 100/82/68 % were too close | 100 → 55 → 45 → 38 → 32 %, and a taller fade at the top | VERIFIED (frame film) |
| New text jumps, not smooth | (1) Ease-out glide: 75 % of the move in the first 0.25 s. (2) Paragraph breaks were recomputed when old text scrolled out, re-wrapping visible lines. (3) Second speaker's first sentence switched colour/names for all text | Ease-in-out glide over 0.9 s. The new sentence rises ~half a line into place while fading in. Paragraph breaks are decided once per sentence. Colour and names no longer depend on who has spoken | VERIFIED (frame film, stability test); feel on the projector NOT VERIFIED |
| Tabs scattered / crowded | — | 4 tabs: **Speakers** (languages + inputs), **Audience** (window, text size, font, title, layout, names, background, motion), **Appearance** (theme, interface font/size, reduce motion, name), **Session** (files, phone control, translation engine, recognition and voice detection, diagnostics) | Done |
| Theme: no System, add Custom | — | Dark · Light · Forum12 · Custom (dark or light base, 7 accent presets or any colour; text contrast is kept automatically) | VERIFIED (contrast test for every theme/accent + awkward custom colours) |
| Theme only changes the audience | Forum12 used the dark surfaces with a magenta accent, so the control panel barely changed | Forum12 now has its own violet-black surfaces, borders and text colours for the whole app | VERIFIED (screenshots) |
| Audience text can't go below 32 | — | 16–120 px (also from the phone) | Done |
| "Show speaker names" only worked side by side | — | One switch for every layout | VERIFIED (test) |
| Phone / tablet panel | — | Same structure as the app: Live / Audience / Look tabs on a phone, three columns on a tablet. Takes the app's theme colours live. New: orientation, show, layout, names and theme from the phone (validated allow-list) | VERIFIED (test + browser at phone size) |

Real-engine GUI test: **NOT VERIFIED this round.** Other audio was playing on the PC during the system-audio test and got transcribed instead of the test file. GUI max stall 67 ms; recognition ran. Everything else: 106 UI/remote tests and all other suites pass.

## PHONE: PREPARE SESSIONS (2026-11-13)

The phone/tablet panel has a **Session** tab (Live · Session · Audience · Look on a phone; two columns on a tablet):

- **Session:** set the session name; **New session** empties the transcript and the audience screen. The folder is saved under that name from Start; earlier sessions stay saved. The same button is on the PC (Session tab).
- **Speakers:** add and remove speakers, and change each speaker's name, colour, spoken language, translation, input and channel.
- **Same rules as the PC.** While listening, names, colours and languages can change. Inputs, the number of speakers and new sessions wait until Stop. Every value is checked against the allowed choices.
- **Two-way sync.** The PC cards update at once when the phone changes something. Text you are typing on the phone is never overwritten by the 0.5 s refresh.
- **No zoom on tap.** Form fields are 16 px, so iOS and Android don't zoom in when you tap one.

VERIFIED: remote test (including invalid values and the listening lock) and a run in the browser at phone size: added a speaker, renamed it, and the name was kept.

## AUDIENCE STYLES (2026-11-13)

One **Style** option (Audience tab and phone) replaces "New sentences appear" and "When the text reaches the top":

- **Rolling paragraphs** (default): each sentence rises in, older lines glide up with an ease-in-out.
- **Reading-pace stream:** words appear at ~190 wpm and speed up while text is waiting (up to 9 words/s). Beyond 70 waiting words it catches up silently, so it never falls far behind. The next line slides into place before its first word appears.
- **Teleprompter scroll:** continuous upward movement, 0.5–3 lines/s depending on what is waiting.
- **Still:** no motion.

Shared by all styles:

- **Paragraph-aware dimming:** newest sentence 100 %, the rest of its paragraph 75 % (fading to 45 % in very long paragraphs), the previous paragraph 48 %, older ones down to 30 %.
- **New paragraph rule** "After a pause or a speaker change" is the new default; existing choices are kept.
- **Side by side:** each speaker's column now runs the same engine: same style, own paragraphs, own dimming, with the name above the column.
- **Removed:** "Word by word" (replaced by the stream), "Start a new page", "Move up line by line" and "Instantly" (now Still).
- **Migration:** old settings are converted automatically.

Performance at 1920×1080 while moving: median 15 ms per frame (screenshot overhead included), max 36 ms when a sentence arrives. Each column's text is rendered once into an image and reused while it scrolls.

VERIFIED: 209 tests, including every style × every layout, stream pace, teleprompter continuity, dimming levels and migration. Frame films of each style. NOT VERIFIED: the look on the projector.

## LIMITATIONS

1. **DJI Mic 3:** Windows shared mode only exposes as many channels as the device format set in Sound settings. If the receiver shows 2 channels, change its format there; I couldn't check what it reports.
2. **Browser tabs cannot be isolated.** Choosing a browser captures all of its tabs (Windows has no per-tab audio). Mute the other tabs, or use a separate browser for the source.
3. Program sources are remembered by executable name. If the program isn't running at Start, Start fails with a clear message.
4. The real-engine GUI test covers **one** speaker. Two to four simultaneous sources in the real engine are NOT VERIFIED; the engine code supports them. This is Phase 4 in the original plan.
5. Harmless messages at interpreter exit (`nanobind: leaked … CSoxr`) and a first-chance COM exception logged by pytest's fault handler during `window.show()`. Neither affects behaviour or test results.
6. Accuracy on real speech is still unmeasured (no reference recordings); still an 8 GB laptop, not the RTX 5080.

## NEXT STEP

Phase 4 / hardening:
- several real sources at once (ideally with the DJI Mic 3 connected);
- mic unplug / replug;
- the 30-minute soak with the fixed RAM readout;
- the RTX 5080 check on the XR PC.
