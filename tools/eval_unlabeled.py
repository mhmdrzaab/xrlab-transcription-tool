"""Real audio WITHOUT a reference transcript: what does the pipeline keep vs. reject?

For each channel of a (multi-channel) WAV:
  - run the full pipeline (VAD + gate + reconcile + finalizer + translation)
  - run a plain, unfiltered large-v3 pass (vad_filter=False, no gate) as a recall proxy
  - list every rejection with its reason and text, so a human can judge false rejections

This gives NO accuracy number. It answers: "is the gate throwing away real speech?"

    python -m tools.eval_unlabeled FILE.wav --lang de [--target en]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime()
import numpy as np  # noqa: E402

from src import languages, paths  # noqa: E402
from src.core.events import CANONICAL, EventBus, TranscriptEvent  # noqa: E402
from src.core.pipeline import Models, run_file  # noqa: E402
from src.engine.text import duplicate_ngrams, tokens  # noqa: E402
from src.engine.whisper import DecodeConfig  # noqa: E402


def load_channels(path: Path) -> list[np.ndarray]:
    import soxr
    with wave.open(str(path), "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32) / 32768.0
    x = x.reshape(-1, ch)
    return [soxr.resample(x[:, c], sr, 16000, quality="HQ").astype(np.float32) for c in range(ch)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    ap.add_argument("--lang", default="de")
    ap.add_argument("--target", default=None)
    args = ap.parse_args()
    lang = languages.get(args.lang)
    models = Models.load(tier1=False)
    out = {"file": str(args.wav), "lang": args.lang, "channels": []}
    for ci, audio in enumerate(load_channels(Path(args.wav))):
        bus, evs = EventBus(), []
        bus.subscribe(evs.append, TranscriptEvent)
        p, summary = run_file(models, None, args.lang, args.target, audio=audio, bus=bus, save=True,
                              speaker=f"Channel {ci + 1}")
        finals = {}
        for e in evs:
            if e.stage == CANONICAL:
                finals[e.id] = e
        canon = sorted(finals.values(), key=lambda e: e.start)
        kept = " ".join(e.source_text for e in canon)
        rejected = [r for r in p.rejected.entries]
        # recall proxy: plain large-v3 over the whole channel, no VAD, no gate
        cfg = DecodeConfig()
        kw = cfg.kwargs(lang.whisper_code)
        kw["no_speech_threshold"] = 0.6          # faster-whisper default behaviour
        segs, _ = models.canonical.transcribe(audio, **kw)
        plain = [s.text.strip() for s in segs]
        plain_txt = " ".join(plain)
        ch = {"channel": ci + 1, "duration_s": round(len(audio) / 16000, 1),
              "pipeline_words": len(tokens(kept)), "plain_whisper_words": len(tokens(plain_txt)),
              "pipeline_segments": len(canon), "duplicate_ngrams": duplicate_ngrams(tokens(kept), 2),
              "rejections": summary["counters"], "rejected": rejected,
              "pipeline_text": [(round(e.start, 1), e.source_text, e.translated_text) for e in canon],
              "plain_whisper_text": plain, "session": summary["session_folder"]}
        out["channels"].append(ch)
        print(f"\n=== channel {ci + 1}: pipeline {ch['pipeline_words']} words in {len(canon)} segments | "
              f"plain large-v3 {ch['plain_whisper_words']} words | dup n-grams {ch['duplicate_ngrams']}")
        reasons = {}
        for r in rejected:
            reasons[(r['stage'], r['reason'])] = reasons.get((r['stage'], r['reason']), 0) + 1
        print("   rejections:", reasons)
        for r in rejected:
            if r["text"]:
                print(f"   REJECTED [{r['stage']}/{r['reason']}] @{r['stream_start']}s: {r['text']!r} "
                      f"(nsp={r.get('no_speech_prob')}, lp={r.get('avg_logprob')}, vad={r.get('vad_mean')})")
        for t, s, tr in ch["pipeline_text"][:12]:
            print(f"   [{t:6.1f}] {s}")
    dest = ROOT / "docs" / "eval" / f"{time.strftime('%Y%m%d-%H%M%S')}_unlabeled_{Path(args.wav).stem}.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nresults -> {dest.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
