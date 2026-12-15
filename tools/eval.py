"""Evaluation harness. Runs real audio through the REAL pipeline (GPU) and reports measured numbers.

    python -m tools.eval silence            noise beds -> must produce 0 accepted segments (per language)
    python -m tools.eval hallucination      trailing-off / speech-like noise -> no repeated-token output
    python -m tools.eval wer DIR --lang de  WER/CER + duplicate n-gram check for DIR/*.wav with .txt refs
    python -m tools.eval latency FILE --lang de [--target en]   real-time run: p50/p90/p99 latencies
    python -m tools.eval switch             language switch mid-session (de -> en), no reload
    python -m tools.eval all

Results are appended as JSON to docs/eval/. Accuracy numbers are only meaningful on REAL
recordings (tests/data/<lang>/); synthetic TTS results are labelled SYNTHETIC.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime(block_network=True)

import numpy as np  # noqa: E402

from src import languages, paths  # noqa: E402
from src.core.events import CANONICAL, PROVISIONAL, TranscriptEvent  # noqa: E402
from src.engine.text import duplicate_ngrams, has_char_loop, max_consecutive_repeat, normalize, tokens  # noqa: E402

DATA = paths.TEST_DATA
OUT = ROOT / "docs" / "eval"
_models = None


def models(tier1: bool = False):
    global _models
    from src.core.pipeline import Models
    from src.engine.whisper import load_whisper
    if _models is None:
        _models = Models.load(tier1=tier1)
    elif tier1 and _models.live is None:
        _models.live = load_whisper(paths.WHISPER_LIVE)
    return _models


def run(wav, lang, target=None, realtime=False, tier1=False, audio=None, save=False):
    from src.core.pipeline import run_file
    events: list[TranscriptEvent] = []
    lock = threading.Lock()

    from src.core.events import EventBus
    bus = EventBus()

    def grab(e):
        with lock:
            events.append(e)
    bus.subscribe(grab, TranscriptEvent)
    p, summary = run_file(models(tier1), wav, lang, target, realtime=realtime, enable_tier1=tier1, save=save,
                          audio=audio, bus=bus)
    finals = {}
    for e in events:
        if e.stage == CANONICAL:
            finals[e.id] = e
    canon = sorted(finals.values(), key=lambda e: e.start)
    prov = [e for e in events if e.stage == PROVISIONAL]
    return canon, prov, summary, p


def displayed_problems(evs) -> list[str]:
    probs = []
    for e in evs:
        t = e.source_text
        reps, n = max_consecutive_repeat(tokens(t))
        if reps > 3 or has_char_loop(t):
            probs.append(f"repetition x{reps} (n={n}): {t!r}")
        if e.translated_text:
            reps, n = max_consecutive_repeat(tokens(e.translated_text))
            if reps > 3:
                probs.append(f"translation repetition: {e.translated_text!r}")
    return probs


def rejected_reasons(summary) -> dict:
    return {k.replace("rejected.", ""): v for k, v in summary["counters"].items() if k.startswith("rejected.")}


# ---------------------------------------------------------------------------
def suite_silence(langs) -> dict:
    files = sorted((DATA / "noise").glob("*.wav")) + sorted((DATA / "hallucination").glob("*noise*.wav")) \
        + sorted((DATA / "hallucination").glob("borderline*.wav"))
    res = {"suite": "silence", "pass": True, "runs": []}
    for lang in langs:
        for f in files:
            t0 = time.time()
            canon, _, summary, _ = run(f, lang)
            r = {"file": f.name, "lang": lang, "audio_s": None, "accepted_segments": len(canon),
                 "accepted_text": [e.source_text for e in canon], "chunks_to_tier2": summary["counters"].get("tier2.chunks", 0),
                 "rejections": rejected_reasons(summary), "noise_floor_db": summary["noise_floor_db"],
                 "wall_s": round(time.time() - t0, 1)}
            res["runs"].append(r)
            ok = len(canon) == 0
            res["pass"] &= ok
            print(f"[{'PASS' if ok else 'FAIL'}] silence {lang} {f.name}: accepted={len(canon)} "
                  f"tier2_chunks={r['chunks_to_tier2']} rejected={r['rejections']}", flush=True)
            for e in canon:
                print(f"         ACCEPTED: {e.source_text!r}")
    return res


def suite_gate_stress(langs) -> dict:
    """Defense in depth: bypass VAD and feed noise chunks DIRECTLY to large-v3, then through the quality gate.

    mode 'real_vad': chunk carries the real Silero probabilities (as in production if the gate opened).
    mode 'vad_fooled': probabilities forced to 0.95 -> only Whisper-side checks can save us.
    """
    from src.audio.vad import SileroVAD
    from src.audio.wavio import load_wav_16k_mono
    from src.diagnostics.rejected_log import RejectedLog
    from src.engine.quality_gate import QualityGate
    from src.engine.segmenter import FRAME, Chunk
    from src.engine.whisper import TIER2_DECODE, decode
    m = models()
    files = [f for d in ("noise", "hallucination") for f in sorted((DATA / d).glob("*.wav"))
             if "trailing" not in f.name]
    rng = np.random.default_rng(5)
    res = {"suite": "gate_stress", "pass": None, "modes": {}}
    for mode in ("real_vad", "vad_fooled"):
        log = RejectedLog(None)
        gate = QualityGate(rejected_log=log)
        accepted, n_chunks, raw_texts = [], 0, 0
        for lang in langs:
            for f in files:
                audio = load_wav_16k_mono(f)
                vad = SileroVAD()
                for _ in range(6):
                    dur = rng.uniform(1.0, 7.0)
                    s = int(rng.uniform(0, max(1, len(audio) / 16000 - dur)) * 16000)
                    a = audio[s:s + int(dur * 16000)]
                    a = a[: len(a) // FRAME * FRAME]
                    vad.reset()
                    probs = vad.probs(a) if mode == "real_vad" else np.full(len(a) // FRAME, 0.95, np.float32)
                    ch = Chunk(0, 0, 0, s / 16000, a, probs, True, 0.0, lang)
                    segs = decode(m.canonical, a, ch.start, lang, TIER2_DECODE, gate, "stress", 0, ch)
                    n_chunks += 1
                    raw_texts += sum(1 for sg in segs if sg.text)
                    for sg in segs:
                        if sg.accepted:
                            accepted.append((lang, f.name, sg.text))
        reasons: dict = {}
        for e in log.entries:
            reasons[e["reason"]] = reasons.get(e["reason"], 0) + 1
        res["modes"][mode] = {"chunks": n_chunks, "whisper_produced_text": raw_texts, "accepted": accepted,
                              "rejected_by_reason": reasons,
                              "rejected_texts_sample": [e["text"] for e in log.entries if e["text"]][:15]}
        print(f"[{'PASS' if not accepted else 'FAIL'}] gate-stress {mode}: {n_chunks} noise chunks, whisper produced "
              f"text for {raw_texts} segments, accepted={len(accepted)}, rejected={reasons}", flush=True)
        for a in accepted[:10]:
            print(f"         ACCEPTED {a}")
        print(f"         sample of rejected hallucinations: {res['modes'][mode]['rejected_texts_sample'][:8]}")
    res["pass"] = not res["modes"]["real_vad"]["accepted"]
    return res


def suite_hallucination(langs, tier1=True) -> dict:
    res = {"suite": "hallucination", "pass": True, "runs": []}
    files = sorted((DATA / "hallucination").glob("*.wav"))
    for lang in langs:
        for f in files:
            if f.name.startswith("trailing_off_") and not f.stem.endswith(lang):
                continue
            canon, prov, summary, _ = run(f, lang, realtime=tier1, tier1=tier1)
            probs = displayed_problems(canon) + displayed_problems(prov)
            ok = not probs
            res["pass"] &= ok
            res["runs"].append({"file": f.name, "lang": lang, "canonical": len(canon), "provisional_events": len(prov),
                                "problems": probs, "last_texts": [e.source_text for e in canon[-3:]],
                                "rejections": rejected_reasons(summary)})
            print(f"[{'PASS' if ok else 'FAIL'}] hallucination {lang} {f.name}: canonical={len(canon)} "
                  f"provisional={len(prov)} problems={probs[:3]} rejected={rejected_reasons(summary)}", flush=True)
            for e in canon[-2:]:
                print(f"         tail: {e.source_text!r}")
    return res


def wer_cer(ref: str, hyp: str) -> tuple[float, float]:
    import jiwer
    r, h = normalize(ref), normalize(hyp)
    return jiwer.wer(r, h), jiwer.cer(r, h)


def suite_wer(directory: Path, lang: str, synthetic: bool) -> dict:
    res = {"suite": "wer", "dir": str(directory), "lang": lang, "synthetic": synthetic, "files": []}
    for wav in sorted(directory.glob("*.wav")):
        ref_p = wav.with_suffix(".txt")
        if not ref_p.exists():
            continue
        canon, _, summary, _ = run(wav, lang)
        hyp = " ".join(e.source_text for e in canon)
        w, c = wer_cer(ref_p.read_text(encoding="utf-8"), hyp)
        dups = duplicate_ngrams(tokens(hyp), 2) + duplicate_ngrams(tokens(hyp), 3)
        ref_dups = duplicate_ngrams(tokens(ref_p.read_text(encoding="utf-8")), 2)
        new_dups = [d for d in dups if d not in ref_dups]
        words = [w_ for e in canon for w_ in e.words]
        gaps = [round(b.start - a.end, 2) for a, b in zip(words, words[1:]) if b.start - a.end > 1.2]
        import jiwer
        al = jiwer.process_words(normalize(ref_p.read_text(encoding="utf-8")), normalize(hyp))
        errors = [ln for ln in jiwer.visualize_alignment(al, show_measures=False).splitlines()]
        res["files"].append({"file": wav.name, "hypothesis": hyp, "alignment": errors,
                             "wer": round(w, 4), "cer": round(c, 4), "segments": len(canon),
                             "duplicate_ngrams": new_dups, "gaps_over_1_2s": gaps,
                             "chunks": summary["counters"].get("tier2.chunks"),
                             "reconcile_dropped_words": summary["counters"].get("reconcile.dropped_words", 0),
                             "rejections": rejected_reasons(summary), "rtf_p50": summary["latency"].get("tier2_rtf", {}).get("p50")})
        tag = "SYNTHETIC " if synthetic else ""
        print(f"{tag}WER {lang} {wav.name}: WER {w:.2%} CER {c:.2%} segments={len(canon)} "
              f"dup_ngrams={new_dups} gaps>1.2s={gaps} chunks={summary['counters'].get('tier2.chunks')}", flush=True)
    return res


def suite_latency(wav: Path, lang: str, target: str | None) -> dict:
    canon, prov, summary, p = run(wav, lang, target, realtime=True, tier1=True)
    lat = summary["latency"]
    out = {"suite": "latency", "file": wav.name, "lang": lang, "target": target,
           "preview_latency_s": lat.get("preview_latency_s"), "final_latency_s": lat.get("final_latency_s"),
           "translation_latency_s": {k: v for k, v in lat.items() if k.startswith("translation_latency")},
           "tier1_decode_s": lat.get("tier1_decode_s"), "tier2_decode_s": lat.get("tier2_decode_s"),
           "counters": summary["counters"], "segments": len(canon), "provisional_events": len(prov),
           "translations": [(e.source_text, e.translated_text, e.translation_status) for e in canon[:6]]}
    print(json.dumps({k: out[k] for k in ("file", "preview_latency_s", "final_latency_s", "translation_latency_s",
                                          "tier1_decode_s", "tier2_decode_s")}, indent=1), flush=True)
    return out


def suite_switch() -> dict:
    """German paragraph, then switch the spoken language to English at a boundary, no model reload."""
    from src.audio.capture import FileSource
    from src.core.events import EventBus
    from src.core.pipeline import MicSpec, Pipeline, file_noise_floor
    from src.audio.wavio import load_wav_16k_mono
    m = models()
    ids_before = (id(m.canonical),)
    wav = DATA / "synthetic" / "switch_de_en.wav"
    src = FileSource(0, wav, realtime=False)
    bus, evs = EventBus(), []
    bus.subscribe(evs.append, TranscriptEvent)
    p = Pipeline(m, [MicSpec(0, src, "Speaker 1", "de", "en", floor_db=file_noise_floor(src.audio))],
                 save=True, enable_tier1=False, bus=bus)
    # the user presses "swap" during the 2 s pause between the German and the English paragraph
    de_s = len(load_wav_16k_mono(DATA / "synthetic" / "de" / "monologue_de_1.wav")) / 16000
    src.pause_at(de_s + 1.0)
    p.start()
    src.paused.wait()
    src.q.join()                       # everything fed so far has been processed by VAD/segmenter
    p.set_source_language(0, "en")     # applies at the next utterance boundary
    p.set_target_language(0, "de")
    src.resume()
    p.wait_sources_done()
    p.drain()
    summary = p.stop()
    finals = {}
    for e in evs:
        if e.stage == CANONICAL:
            finals[e.id] = e
    canon = sorted(finals.values(), key=lambda e: e.start)
    langs_seq = [e.source_language for e in canon]
    switch_ok = langs_seq == sorted(langs_seq, key=lambda l: l != "de") and "de" in langs_seq and "en" in langs_seq
    reloaded = (id(m.canonical),) != ids_before
    tr_ok = all(e.translation_status == "ok" for e in canon)
    texts = " ".join(e.source_text for e in canon)
    dups = duplicate_ngrams(tokens(texts), 2)
    ok = switch_ok and not reloaded and tr_ok and not dups
    print(f"[{'PASS' if ok else 'FAIL'}] switch: segments={len(canon)} languages={langs_seq} reloaded={reloaded} "
          f"translations_ok={tr_ok} dups={dups}", flush=True)
    for e in canon:
        print(f"   ({e.source_language}->{e.target_language}) {e.source_text[:70]!r} -> {str(e.translated_text)[:70]!r}")
    return {"suite": "switch", "pass": ok, "languages": langs_seq, "model_reloaded": reloaded,
            "translations_ok": tr_ok, "duplicates": dups, "session": summary["session_folder"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", choices=["silence", "gate_stress", "hallucination", "wer", "latency", "switch", "all"])
    ap.add_argument("path", nargs="?")
    ap.add_argument("--lang", default=None)
    ap.add_argument("--target", default=None)
    ap.add_argument("--no-tier1", action="store_true")
    args = ap.parse_args()
    langs = [args.lang] if args.lang else [l.code for l in languages.all_languages()]
    results = []
    if args.suite in ("silence", "all"):
        results.append(suite_silence(langs))
    if args.suite in ("gate_stress", "all"):
        results.append(suite_gate_stress(langs))
    if args.suite in ("hallucination", "all"):
        results.append(suite_hallucination(langs, tier1=not args.no_tier1))
    if args.suite == "wer":
        d = Path(args.path)
        results.append(suite_wer(d, args.lang, synthetic="synthetic" in d.parts))
    if args.suite == "all":
        for lang in langs:
            real = DATA / lang
            if real.is_dir() and any(real.glob("*.wav")):
                results.append(suite_wer(real, lang, synthetic=False))
            syn = DATA / "synthetic" / lang
            if syn.is_dir():
                results.append(suite_wer(syn, lang, synthetic=True))
    if args.suite == "latency":
        results.append(suite_latency(Path(args.path), args.lang or "de", args.target))
    if args.suite in ("switch", "all"):
        results.append(suite_switch())
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{time.strftime('%Y%m%d-%H%M%S')}_{args.suite}.json"
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"results -> {out.relative_to(ROOT)}")
    failed = [r["suite"] for r in results if r.get("pass") is False]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
