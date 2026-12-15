# Phase 2 Report: UI on the Simulator

Date: 2026-11-12. Hardware: development laptop (RTX 3070 Ti Laptop). The UI is **not** connected to the engine yet (Phase 3).

## STATUS

The complete UI from spec section 10 runs on `python app.py --ui-demo`, using the real widgets with a scripted simulator.

- All 10 required states plus 4 variants were rendered in dark and light at 1280×800 and 1920×1080 (**60 screenshots**). They were reviewed against 10.1–10.9 in three passes, and **16 defects were found and fixed**.
- 19 UI tests and 84 non-GPU tests pass (103 total; the GPU suite was not rerun).
- Before the UI work, your **CALLHOME German recording** exposed a real engine problem: on telephone speech the quality gate threw away real sentences. That was fixed and fully regression-tested (see ENGINE CHANGES).

## ENGINE CHANGES FROM THE REAL RECORDING (CALLHOME German, 240 s, 2 channels, 8 kHz)

No human reference transcript exists for it (`inspection.json` is machine output), so **no WER is claimed**. The tool `tools/eval_unlabeled.py` compares the pipeline's output with an unfiltered large-v3 pass, as a recall proxy, and lists every rejection.

| | Before | After |
|---|---|---|
| Channel 1 words kept (unfiltered Whisper: 203) | **111** | **173** |
| Channel 2 words kept (unfiltered Whisper: 401) | 395 | 412 |

- **Cause:** on 8 kHz telephone audio, Silero's probabilities sit around 0.35–0.5. The rate and too-short checks counted "speech" as VAD ≥ 0.5, so they rejected real sentences ("Ist es nicht schlecht für den Cholesterinspiegel oder sowas?").
- **Changes:** the rate check now uses the Whisper segment duration; plausibility frames count from VAD ≥ 0.3; single words need VAD mean ≥ 0.5 (was 0.8); leading edge words need peak VAD ≥ 0.1, while trailing words keep 0.3. A regression test now covers the four measured real sentences.
- **Regression after the change:**
  - 16/16 silence runs: 0 accepted.
  - Gate stress: 0/96 in both modes.
  - Hallucination suite: pass.
  - Synthetic WER: still 0.00%.

  All VERIFIED.
- **Still rejected:** short closers ("Alles Gute.", "Auf Wiedersehen.", "Mhm, und dann?") and two leading fragments. This is a deliberate trade-off.
- **Opus-MT looped** on one sentence ("half past half past half past…"). The translation gate rejected it, so that row correctly shows *Translation failed · Retry*.
- The one "Heute Mittag. Heute Mittag…" repetition is genuine: unfiltered Whisper also hears it.

## UI: WHAT EXISTS

| Spec | Implementation | Tag |
|---|---|---|
| 10.2 tokens | `src/gui/theme/tokens.py`; QSS generated from tokens; custom-painted widgets read the same tokens; Inter bundled; Cascadia Mono for times and latency; thin-stroke SVG icons (Lucide-style, ISC) recolored from tokens | VERIFIED |
| 10.3 top bar | Round 40 px record button (accent + mic / red + stop + 1.6 s pulse ring), mono timer, language pills with ⇄, mic chip with level bars, GPU / latency chips showing "—" until measured, "CPU mode, slow" badge, settings and caption buttons. Below 1440 px a compact layout (measured: 1280 px overflowed) | VERIFIED |
| 10.3 canvas | Virtualized QListView + custom delegate; single centered reading column (max 880) when translation is off; **aligned bilingual rows** when on, with language labels per group so the columns can never be misread after a swap; speaker chip (dot + name), mono timestamp, grouping; shimmer = pending, "Translation failed · Retry" chip; disabled = intentionally empty | VERIFIED |
| Live line | Fixed-height area: stable words in full color, unstable tail at 55 %, pulsing dot, ≤ 110 ms fade when Tier 2 replaces it. **Reserved height, so finalized lines never shift.** Two mics: speaker named inline | VERIFIED (static); the crossfade was not screenshot |
| Scrolling | Auto-follow; scrolling up shows the "Jump to live ↓" pill | VERIFIED (test) |
| Selection / copy | Row-level selection with Ctrl+C, and Ctrl+Shift+C copies the whole transcript | PARTIALLY VERIFIED: **no character-level selection inside a row** (delegate list); see limitations |
| Bottom bar | Thin VU meter per mic (green → amber > −9 dB → red > −3 dB, 1.5 s peak hold, labelled when there are 2 mics), "Saved hh:mm:ss" (click opens the folder), word count, "Local" pill with tooltip | VERIFIED |
| 10.4 states | All 10 + variants, see screenshots | VERIFIED |
| 10.5 motion | 180 ms state changes, 110 ms text fades, no bounce. **Reduce motion** disables pulse, shimmer, slide and fade | PARTIALLY VERIFIED (code path; not screenshot-tested with reduce motion) |
| 10.6 settings | 420 px slide-over drawer with scrim. Audio / Recognition / Languages & translation / Appearance / Files / Diagnostics sections; Advanced (VAD values) collapsed by default. Glossary empty with a warning. Raw audio off by default, labelled ~115 MB per hour | VERIFIED |
| 10.7 caption view | F11: full window, 56 px default (48–72), last 3 sentences, older ones faded, translation below, newest always fully visible, Esc exits | VERIFIED |
| Theme | Dark / Light / System, live switch without restart (test); Windows 11 dark title bar via DWM | VERIFIED (switch); title bar NOT VERIFIED visually |
| DPI | Renders at 125 / 150 / 200 % (`*_x1.25/1.5/2.png`): correct pixel sizes, crisp, no clipping in the reviewed shots | VERIFIED (render). Not checked on a real 150 % monitor |

## REVIEW LOOP (defects found in the screenshots and fixed)

1. GPU / latency chips and the "Local" pill were truncated (size hint below painted width; chips could shrink).
2. Mic-chip level bars overlapped the device name.
3. Top-bar dividers rendered as 1 px dots (a QSS max-height rule).
4. "Listening…" was invisible (NoPen leaked from the dot painter).
5. **The live line's stable words were invisible** (same bug): only the dim tail showed.
6. Two-speaker live text had no speaker name (color only).
7. The caption view cut off the newest sentence at the bottom.
8. Drawer form columns were misaligned between sections.
9. The drawer's Test button was stretched while its meter stayed tiny.
10. The top bar overflowed at 1280 px (mic chip ran into the GPU chip).
11. Long device names pushed the drawer content past its edge.
12. Combo boxes had no dropdown arrow.
13. The record button looked active while models were loading.
14. **WCAG:** the dark `text-muted` from the spec (#647089) is 3.7:1 and was lightened to #7C88A1. Light accent, danger, warning and success were below 4.5:1 on the elevated background and were darkened.
15. Theme signal connections to deleted widgets raised `RuntimeError` (leak); fixed.
16. Fixture artifacts (stale word count and timer in the calibrating state).

## PERFORMANCE

- **GUI max stall: 9.7 ms and 11.4 ms** (two runs, heartbeat watchdog, 6 s of simulated session at 8× speed). VERIFIED
- Burst of 300 provisional events: applied **≤ 5 times** (coalesced at 30 Hz). VERIFIED
- 30+ minute sessions in the UI: NOT VERIFIED (needs the engine, Phase 3/5).

## TESTS

- `.venv\Scripts\python -m pytest tests\test_ui.py`: **19 passed**
  - WCAG AA for text, text-2, muted, accent and semantic colors on bg / surface / elevated in both themes.
  - Every shortcut actually triggered and checked: F8 start/stop, Ctrl+, and Esc, F11 and Esc, Ctrl+Shift+L swap, Ctrl+Shift+C copy, Ctrl+S save, Ctrl+M and F2 open the mic menu.
  - Shortcuts shown in tooltips.
  - Translation pending → failed in place and the Retry click.
  - Translation off gives a single column.
  - Event coalescing, jump to live, live theme switch, text-size reflow, GUI stall.
- `.venv\Scripts\python -m pytest -m "not gpu"`: **84 passed**
- `python app.py --ui-demo`: launched for 10 s, alive, no errors on stderr. VERIFIED

## UI SCREENSHOTS

`docs/ui/`, named `<state>_<theme>_<size>.png`, 60 files:

| State | File prefix |
|---|---|
| Startup / loading models | `01_loading` |
| Ready (readiness checklist) | `02_ready` |
| Calibrating room noise | `03_calibrating` |
| Recording, silence | `04_listening` |
| Recording, live text | `05_live` |
| Finalized, translation off | `06a_final_off` |
| Low-confidence underline (option on) | `06e_low_conf_underline` |
| Finalized de → en | `06b_de_en` |
| Finalized en → de | `06c_en_de` |
| Two speakers | `06d_two_speakers` |
| Translation pending / failed | `07_pending_failed` |
| Warning toasts | `08_toasts` |
| CPU fallback | `08b_cpu` |
| Settings open | `09_settings` |
| Caption view | `10_caption` |

DPI renders: `*_x1.25.png`, `*_x1.5.png`, `*_x2.png`.

## FILES CHANGED

New:

```text
src/gui/theme/   tokens.py qss.py icons.py manager.py
src/gui/widgets/ controls.py transcript.py toast.py
src/gui/views/   states.py settings_drawer.py caption_view.py
src/gui/         main_window.py backend.py app_qt.py
tools/           ui_simulator.py ui_screenshots.py eval_unlabeled.py
tests/test_ui.py   docs/ui/*.png   docs/PHASE2_REPORT.md
```

Modified:
- `app.py` (`--ui-demo`)
- `config.py` (per-language glossary, `ui` geometry)
- `src/engine/quality_gate.py`, `src/engine/whisper.py`, `src/engine/segmenter.py` (CALLHOME recalibration)
- `src/languages.py`, `tests/test_quality_gate.py`, `tests/test_offline.py` (SVG namespace allowed)

## KNOWN LIMITATIONS

1. **Text selection is row-level**, not character-level: the virtualized delegate list does not support partial selection. Ctrl+C copies the selected rows. If partial selection matters, Phase 3 could add a selectable read-only popover per row.
2. The simulator shows GPU and latency values measured on the dev laptop (RTX 3070 Ti, 6.4 GB, 0.6 s / 2.5 s), not live values; that becomes real in Phase 3.
3. Not verified: Windows dark title bar visually, real-monitor DPI, keyboard focus traversal order across the whole window (focus rings exist on every custom control), Reduce-motion screenshots, the live-line crossfade on screen.
4. "Run diagnostic", "View rejected segments" and "Test mic" show "available once the engine is connected" (Phase 3).
5. A second microphone with its own spoken language is shown as "later phase" in settings (Phase 4).

## NEXT STEP

Phase 3: wire the engine `Pipeline` behind the `Backend` interface (start/stop, language swap, translation, autosave, real metrics, diagnostics panel, mic test), then rerun the shortcut and stall tests against the real engine.
