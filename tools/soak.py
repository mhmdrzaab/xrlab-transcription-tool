"""Soak test: real-time feed for N minutes through the full pipeline (Tier 1 + Tier 2 + translation + writer).

Samples every `--every` seconds: process RSS, GPU VRAM, windowed final/preview latency, queue depths,
overflow counters. Reports linear trends (per hour) so latency creep / memory growth is visible.

    python -m tools.soak --minutes 30 --lang de --target en
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime()
import numpy as np  # noqa: E402

from src import paths  # noqa: E402
from src.audio.capture import FileSource  # noqa: E402
from src.audio.wavio import load_wav_16k_mono  # noqa: E402
from src.core.pipeline import MicSpec, Models, Pipeline, file_noise_floor  # noqa: E402
from src.core.stats import percentiles  # noqa: E402


class PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.wintypes.DWORD), ("PageFaultCount", ctypes.wintypes.DWORD)] + \
               [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                              "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                              "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]


def rss_mb() -> float:
    """Working set of this process. (First version passed a truncated pseudo-handle and read 0.0.)"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PMC), ctypes.wintypes.DWORD]
    k32.K32GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    c = PMC()
    c.cb = ctypes.sizeof(PMC)
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise OSError(ctypes.get_last_error(), "K32GetProcessMemoryInfo failed")
    return c.WorkingSetSize / 2**20


def vram_mb() -> float:
    import pynvml
    pynvml.nvmlInit()
    return pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0)).used / 2**20


def slope_per_hour(t, y):
    if len(t) < 3:
        return None
    return float(np.polyfit(np.asarray(t) / 3600.0, np.asarray(y), 1)[0])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--lang", default="de")
    ap.add_argument("--target", default="en")
    ap.add_argument("--every", type=float, default=30)
    args = ap.parse_args()

    base = load_wav_16k_mono(paths.TEST_DATA / "synthetic" / args.lang /
                             ("monologue_de_5min.wav" if args.lang == "de" else "monologue_en_1.wav"))
    noise = load_wav_16k_mono(paths.TEST_DATA / "noise" / "room_mix_10min.wav")[: 20 * 16000]
    unit = np.concatenate([base, noise])            # speech, then 20 s of room noise, repeated
    n = int(args.minutes * 60 * 16000)
    audio = np.tile(unit, int(np.ceil(n / len(unit))))[:n]

    models = Models.load(tier1=True)
    src = FileSource(0, None, realtime=True, audio=audio)
    p = Pipeline(models, [MicSpec(0, src, "Speaker 1", args.lang, args.target or None,
                                  floor_db=file_noise_floor(base))], enable_tier1=True)
    p.start()
    t0 = time.time()
    samples = []
    seen = {"final_latency_s": 0, "preview_latency_s": 0}
    print(f"soak {args.minutes} min, {args.lang}->{args.target}, session {p.session.folder.name}", flush=True)
    while not p.wait_sources_done(timeout=args.every):
        snap = p.stats
        with snap._lock:
            win = {k: list(snap.samples.get(k, []))[seen[k]:] for k in seen}
            for k in seen:
                seen[k] = len(snap.samples.get(k, []))
            counters = dict(snap.counters)
        s = {"t": round(time.time() - t0, 1), "rss_mb": round(rss_mb(), 1), "vram_mb": round(vram_mb(), 1),
             "final_p50": percentiles(win["final_latency_s"])["p50"],
             "final_p90": percentiles(win["final_latency_s"])["p90"],
             "preview_p50": percentiles(win["preview_latency_s"])["p50"],
             "q_audio": src.q.qsize(), "q_tier2": p.tier2.q.qsize(), "q_translate": p.translator.q.qsize(),
             "overflows": {k: v for k, v in counters.items() if "overflow" in k},
             "segments": counters.get("final.segments", 0)}
        samples.append(s)
        print(json.dumps(s), flush=True)
    p.drain()
    summary = p.stop()
    t = [s["t"] for s in samples]
    trend = {k: slope_per_hour([s["t"] for s in samples if s[k] is not None], [s[k] for s in samples if s[k] is not None])
             for k in ("rss_mb", "vram_mb", "final_p50", "final_p90", "preview_p50")}
    report = {"minutes": args.minutes, "lang": args.lang, "target": args.target, "trend_per_hour": trend,
              "latency_total": summary["latency"], "counters": summary["counters"],
              "rss_first_last": (samples[0]["rss_mb"], samples[-1]["rss_mb"]) if samples else None,
              "vram_first_last": (samples[0]["vram_mb"], samples[-1]["vram_mb"]) if samples else None,
              "samples": samples, "session": summary["session_folder"]}
    out = ROOT / "docs" / "eval" / f"{time.strftime('%Y%m%d-%H%M%S')}_soak_{int(args.minutes)}min.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("TREND per hour:", json.dumps(trend))
    print(f"results -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
