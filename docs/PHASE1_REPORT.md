# Phase 1 Report: Headless Engine

Date: 2026-11-12. Hardware: development laptop (RTX 3070 Ti Laptop GPU, 8 GB). **Not** the target RTX 5080.
Raw results for every number below are in `docs/eval/*.json`.

## STATUS

The headless engine is complete and runs end to end:

capture (native rate) → soxr resample → noise gate → Silero VAD → segmenter → Tier 1 (turbo, provisional) and Tier 2 (large-v3, canonical) → shared quality gate → reconcile → sentence finalizer → translation worker → crash-safe writer

The `--file` and `--live` CLIs work. The eval, soak and MT-benchmark tools exist and were run. All 71 tests pass.

**Test data caveat:** you have not supplied any real recordings with references (`tests/data/de/`, `tests/data/en/` don't exist yet). All speech below is **synthetic TTS** (Windows SAPI voices), and all noise is generated. So **no accuracy (WER/CER) claim is made.** The synthetic numbers only show that the structure works: no gaps, no duplicates, no invented text.

## VERIFIED HARDWARE

Same as Phase 0: RTX 3070 Ti Laptop (8 GB), CUDA via CTranslate2 4.9.0, everything on GPU float16. Working VRAM with turbo + large-v3 + Opus-MT: **6.4–6.8 GB** (measured during the soak). VERIFIED. RTX 5080: NOT VERIFIED.

## AUDIO

| Item | Result | Tag |
|---|---|---|
| Live capture | WASAPI at the device's native 48 kHz, 2 ch → soxr HQ → 16 kHz mono. The callback only copies into a bounded queue; overflow is counted | VERIFIED (15 s live run, laptop mic) |
| Noise calibration | 2 s at start; measured −71.3 / −83.7 dBFS on two runs | VERIFIED |
| Mic unplug/replug | Reconnect loop and `mic_lost` / `mic_reconnected` events are implemented | **NOT VERIFIED** (the laptop's built-in mic can't be unplugged) |

### Final parameter values (starting values kept unless measured otherwise)

- VAD: threshold 0.5, hysteresis −0.15 inside speech, min speech 250 ms, end of utterance 600 ms, pre-roll 300 ms, post-pad 150 ms.
- Segmenter: max 7.0 s per chunk, 0.45 s overlap. **Changed:** the cut point is now the minimum of (160 ms-smoothed energy + 20 × smoothed VAD probability). The previous 96 ms energy-only search cut inside a word ("Messung" → "mess").
- Noise gate: floor + 6 dB (live: 2 s calibration; file: 10th percentile of the first 60 s); absolute floor −70 dBFS. The gate only decides whether an utterance may *start*.
- Decoding: `language` set explicitly, `task=transcribe`, `condition_on_previous_text=False`, `word_timestamps=True`, `vad_filter=False`, no prompt or hotwords. Temperature fallback (0, 0.2, 0.4). Tier 1 uses beam 1, Tier 2 beam 5. **`no_speech_threshold=None`**: faster-whisper otherwise *silently* drops segments. Our gate makes and logs that decision instead.

## HALLUCINATION DEFENSE (measured)

| Test | Result | Tag |
|---|---|---|
| **Silence / room noise**: 10 min room mix (fan + keyboard + mouse clicks) plus 2 min each of fan, keyboard, clicks, near-silence, 1 min digital silence, speech-like noise and borderline pink noise; run once for **de** and once for **en** | **0 accepted segments** in all 16 runs | VERIFIED |
| Same, but which layer stopped it | Silero VAD never opened (0 chunks reached Whisper), so on its own this test does not exercise the gate | (see next row) |
| **Gate stress**: VAD bypassed, 96 random 1–7 s noise chunks fed **directly to large-v3** | Whisper produced text for **96/96** (e.g. "Untertitelung des ZDF, 2020", "Vielen Dank."). With real VAD probabilities the gate rejected **96/96**. With VAD forced to 0.95 ("fooled"), the first gate version let **37** through; after tuning from measured scores, **0/96** | VERIFIED |
| **Hallucination loop**: speech-like noise, borderline noise, trailing-off speech (fade to −60 dB), de and en, with Tier 1 on | **No repeated-token output displayed** (canonical or provisional) | VERIFIED |
| Trailing-off **invented words** | Found: "…everyone involved can follow the current state at any time" became "…everyone **can see it**". Whisper "completes" a sentence cut at the end of VAD speech. **Fixed** with an edge-word check (leading/trailing words whose *peak* VAD is below 0.3 are dropped and logged). After the fix the output ends "…so that everyone can" (faded "involved" omitted = deletion, nothing invented) | VERIFIED on synthetic |
| Loop caught live | On a random English speech slice, large-v3 produced a "Before we go, let's take a look at…" loop (compression ratio 8.53); the compression check rejected it | VERIFIED |

Gate changes made from measured data: a whole-segment artifact-phrase syntax (`=Vielen Dank`, `=Thank you`, `=you` …), the substring phrase `Untertitel`, and "`no_speech_prob` > 0.6 with ≤ 3 words → reject". Measured: noise segments always had nsp ≥ 0.695, while their logprob was confident (median −0.26), so logprob alone does not help. Every rejection goes to `rejected_segments.jsonl` with a reason code. This is **audio pre-filtering and hallucination mitigation, not a guarantee**.

## CONTINUOUS SPEECH (synthetic TTS, structure only)

| File | Chunks | WER / CER | Duplicate n-grams | Gaps | Tag |
|---|---|---|---|---|---|
| de monologue 1 (~60 s) | 9 | 0.00% / 0.00% | 0 | none | VERIFIED (synthetic) |
| de monologue 2 (~60 s) | 9 | 0.00% / 0.00% | 0 | none | VERIFIED (synthetic) |
| de monologue 6.3 min | 72 | 0.00% / 0.00% | 0 | only the 7 inserted paragraph pauses | VERIFIED (synthetic) |
| en monologue (~60 s) | 8 | 0.00% / 0.00% | 0 | none | VERIFIED (synthetic) |

The first run had 1.7–2.1% WER, **all of it at chunk boundaries**. Fixes, each covered by a unit test:
1. Whisper stretches the last word of a chunk to the chunk end, which ate the next real word ("damit", "denn", "wenn" lost). Now B uses A's midpoint boundary and the committed end is capped at it.
2. A word cut at the boundary ("mess" + "Messung"): B's full word replaces A's fragment while it is still pending in the finalizer.

**0% on clean TTS is not an accuracy figure.** Real speech will be worse; it is unmeasured until you supply recordings.

## DE → EN / EN → DE

**Engine benchmark** (`tools/mt_bench.py`, 30 sentence pairs per direction across normal, conversational, technical, numbers and long sentences; references written by me, see `tests/data/mt/README.md`):

| Pair | Engine | chrF | Latency p50 / p90 / p99 | VRAM |
|---|---|---|---|---|
| de→en | **Opus-MT** | **77.6** | 37 / 71 / 79 ms | 0.29 GB |
| de→en | NLLB-200-600M | 76.1 | 131 / 222 / 274 ms | 1.25 GB |
| en→de | **Opus-MT** | **77.9** | 35 / 61 / 76 ms | 0.16 GB |
| en→de | NLLB-200-600M | 74.9 | 135 / 240 / 350 ms | 1.25 GB |

**Default: Opus-MT for both directions**, chosen from this data. NLLB stays selectable per pair (it is better on numbers in de→en: 79.9 vs 71.3). VERIFIED. Weakness: one reference per sentence, written by the same author as the test set. Known Opus-MT error: "Raum" → "space".

**End to end:** de→en and en→de each run through the full pipeline with every segment reaching `ok`, plus the session files checked (`test_pipeline_gpu.py`). The pending → ok and pending → failed state transitions are unit-tested with a fake engine. VERIFIED

**Language swap mid-session** (`tools.eval switch`): German paragraph, swap during the pause, English paragraph. Result: segments de×5 then en×7, pairs de→en then en→de, **no model reload**, 0 duplicates, all translations ok. VERIFIED.
The first run **failed**. German segments still queued for Tier 2 were finalized after the swap, picked up the new target (= their own language) and lost their translation. Fix: the language pair is captured at utterance start and travels with the audio.

## MULTI-SPEAKER

The engine is built for N microphones (per-mic state, language, speaker, finalizer). Only one mic was exercised. NOT VERIFIED (Phase 4).

## PERFORMANCE (p50 / p90 / p99)

**Real-time single files, both tiers + translation:**

| | Preview | Final | Translation |
|---|---|---|---|
| de→en (60 s) | 0.45 / 0.58 / 1.21 s (n=49) | 1.71 / 1.97 / 2.04 s (n=5) | 0.09 / 0.35 / 0.42 s |
| en→de (60 s) | 0.49 / 0.69 / 1.32 s (n=39) | 1.71 / 2.58 / 2.80 s (n=6) | 0.09 / 0.18 / 0.18 s |

**30-minute real-time soak** (de→en; German monologue + 20 s room noise, looped; Tier 1 + Tier 2 + translation + writer):

| Metric | p50 | p90 | p99 | max | n |
|---|---|---|---|---|---|
| Preview latency | 0.64 s | 0.87 s | 1.37 s | 2.24 s | 1402 |
| Final latency | 2.51 s | 3.40 s | 3.86 s | 4.01 s | 207 |
| Translation latency de→en | 0.09 s | 0.63 s | 1.23 s | 1.27 s | 207 |
| Tier 2 decode per chunk | 1.44 s | 2.30 s | 2.59 s | | 334 |

- Queues stayed at 0 and there were **0 overflows** of any kind; 207 segments, all translated, 414 records written. VERIFIED
- **VRAM:** 6.44 GB → 6.50 GB, no monotonic growth (fitted slope −114 MB/h). VERIFIED
- **Latency trend:** in 5-minute bins the final p50 went 1.85, 2.50, 2.62, 2.74, 2.70, 2.33 s. That is a single **step up at about minute 5** (preview moves at the same moment), followed by a plateau, not continuous creep. The fitted slope is +0.85 ± 0.47 s/h (r = 0.23). The cause is not verified; laptop GPU clock or thermal behaviour is the likely candidate. PARTIALLY VERIFIED: no continuous upward trend, but the step is unexplained.
- **RAM:** the 30-minute soak's RSS readout was **BROKEN** (my Win32 call read 0.0; the external fallback measured the venv launcher stub). The tool is fixed; see the RAM line below.
- The final latency is measured from the end of a segment's last word to the canonical event. For words early in a long 7 s chunk the wait is longer. It is measured per segment, not per word.
- GUI max stall: no GUI yet. NOT VERIFIED (Phase 2/3).

**RAM: 10-minute soak with the fixed readout** (en→de, `docs/eval/*_soak_10min.json`):
- Working set 1280 MB at 30 s and 1302 MB at 60 s (warm-up), then 1302 → 1307 MB over the remaining 8.5 minutes (about +0.6 MB/min, flattening).
- VRAM flat at 6.44 GB; 0 overflows.
- Final latency p50 in 30 s windows: 1.39–2.61 s with no direction. Preview p50: 0.31–0.61 s.
- Afterwards, two unbounded in-memory lists were capped: the rejected-log copy (2000 entries) and the latency samples (50,000 per metric). They were too small to explain the growth on their own.
- PARTIALLY VERIFIED: no large leak, but 10 minutes cannot rule out slow growth. The 30-minute soak must be repeated with the fixed readout (Phase 5, or as the first step on the XR PC).

## TESTS

`.venv\Scripts\python -m pytest`: **71 passed** (64 unit + 7 GPU/integration). VERIFIED

| Test file | What it covers |
|---|---|
| `test_reconcile.py` | Duplicate removal ("verändert sich verändert sich"), timestamp drift fallback, straddling word, stretched last word, legit repetition kept, 20+ random overlapping chunks give exactly the reference |
| `test_segmenter.py` | Pre-roll / post-pad exact, short-blip discard, gate, 7 s cut with 0.45 s overlap at a low-energy gap and no gap, dips, flush, snapshots |
| `test_quality_gate.py` | Every reason code, 3× repetition allowed / 4× rejected, registry artifact phrases per language, confident override, measured noise hallucinations with VAD fooled, edge-word drop + log, translation checks, dummy language |
| `test_finalizer.py` | Sentence split, abbreviations (z. B., Dr., 3. Mai, Mr., e.g.), clause split for long runs, language change |
| `test_core.py` | EventBus error counting, event round-trip, writer jsonl/txt/json split by language, truncated-line tolerance, translation ok/failed states, clause splitting, noise gate |
| `test_pipeline_gpu.py` | de→en and en→de end to end with session files, translation off, **dummy registry language runs through the pipeline** |
| `test_crash.py` | **Hard kill** (TerminateProcess) mid-session: every jsonl line intact, ≥ 3 segments, .txt consistent, no transcript.json |
| Phase 0 tests | Registry, config, offline guard, no hard-coded languages, GPU smoke |

**Offline:** every run used the in-process network guard; 0 connection attempts appeared in any summary. Not tested with the adapter physically disabled. PARTIALLY VERIFIED

## UI SCREENSHOTS

None. The UI is Phase 2.

## FILES CHANGED

New:

```text
src/audio/   capture.py processor.py resample.py noise_gate.py
src/engine/  segmenter.py tier1.py tier2.py whisper.py quality_gate.py reconcile.py finalizer.py text.py
src/core/    events.py context.py pipeline.py session.py writer.py translation_worker.py stats.py
src/diagnostics/rejected_log.py   src/cli.py
tools/       eval.py soak.py mt_bench.py gen_test_audio.py tts.ps1 probe_scores.py
tests/       test_reconcile.py test_segmenter.py test_quality_gate.py test_finalizer.py test_core.py
             test_pipeline_gpu.py test_crash.py
tests/data/  noise/ hallucination/ synthetic/ mt/   (all generated or self-written, labelled)
```

Modified: `app.py` (`--file`, `--live`), `src/languages.py` (abbreviations, more artifact phrases, `=` whole-segment syntax), `README.md`.

## KNOWN LIMITATIONS

1. **No real recordings.** WER/CER, per-category baselines (normal, technical, numbers, long, noisy) and gate thresholds tuned on real speech are all NOT VERIFIED. Quiet or far-field real speakers may be clipped by VAD/gate thresholds that were only checked on loud TTS. **This is the most important open item.**
2. Gate thresholds were tuned on synthetic noise and TTS, with a risk of overfitting to them.
3. The edge-word filter can delete real, very faint words at segment edges (deliberate trade-off).
4. Short single-word utterances such as "Ja." or "Okay." are rejected unless VAD and the model are clearly confident. Expect lost backchannel words.
5. Mic unplug/replug recovery is NOT VERIFIED.
6. The 30-minute soak's RAM readout was broken (see PERFORMANCE); there is an unexplained latency step at about 5 minutes.
7. Hardware is still the 8 GB laptop, not the RTX 5080.

## NEXT STEP

- Supply real de and en recordings with `.txt` references in `tests/data/de` and `tests/data/en`, then run `python -m tools.eval all`.
- Phase 2: UI on the simulator.
