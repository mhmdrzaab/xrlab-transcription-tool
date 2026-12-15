"""Print Whisper segment scores (no_speech_prob, avg_logprob, compression) for noise vs speech files.
Used to tune the quality gate from data:  python -m tools.probe_scores"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime()
import numpy as np  # noqa: E402

from src import paths  # noqa: E402
from src.audio.wavio import load_wav_16k_mono  # noqa: E402
from src.engine.whisper import TIER2_DECODE, load_whisper  # noqa: E402


def main():
    m = load_whisper(paths.WHISPER_CANONICAL)
    rng = np.random.default_rng(5)
    rows = []
    groups = {"noise": [f for d in ("noise", "hallucination") for f in (paths.TEST_DATA / d).glob("*.wav")
                        if "trailing" not in f.name],
              "speech": list((paths.TEST_DATA / "synthetic").rglob("monologue_*_1.wav"))
              + list((paths.TEST_DATA / "synthetic").rglob("monologue_de_2.wav"))}
    for kind, files in groups.items():
        for f in files:
            lang = "en" if "_en" in f.name else "de"
            audio = load_wav_16k_mono(f)
            for _ in range(5 if kind == "noise" else 8):
                dur = rng.uniform(1.0, 7.0)
                s = int(rng.uniform(0, max(1, len(audio) / 16000 - dur)) * 16000)
                segs, _ = m.transcribe(audio[s:s + int(dur * 16000)], **TIER2_DECODE.kwargs(lang))
                for sg in segs:
                    rows.append((kind, f.name[:22], round(sg.no_speech_prob, 3), round(sg.avg_logprob, 3),
                                 round(sg.compression_ratio, 2), sg.text.strip()[:50]))
    for kind in ("noise", "speech"):
        r = [x for x in rows if x[0] == kind]
        nsp = np.array([x[2] for x in r])
        lp = np.array([x[3] for x in r])
        print(f"== {kind}: n={len(r)} no_speech_prob min/med/max {nsp.min():.3f}/{np.median(nsp):.3f}/{nsp.max():.3f}"
              f"  avg_logprob min/med/max {lp.min():.3f}/{np.median(lp):.3f}/{lp.max():.3f}")
        for x in sorted(r, key=lambda x: x[2])[:12]:
            print("   ", x[1:])


if __name__ == "__main__":
    main()
