"""Translation engine benchmark: chrF (sacrebleu) + per-sentence latency p50/p90/p99 + VRAM, both directions.

    python -m tools.mt_bench

Engines are loaded one at a time to measure their VRAM delta. Writes docs/eval/<ts>_mt_bench.json.
"""
from __future__ import annotations

import csv
import gc
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime()

from sacrebleu.metrics import CHRF  # noqa: E402

from src import languages, paths  # noqa: E402
from src.core.stats import percentiles  # noqa: E402
from src.translation.ctranslate_engine import CTranslateEngine  # noqa: E402


def vram_mb():
    import pynvml
    pynvml.nvmlInit()
    return pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0)).used / 2**20


def main() -> int:
    rows = list(csv.DictReader(open(paths.TEST_DATA / "mt" / "pairs.tsv", encoding="utf-8"), delimiter="\t"))
    chrf = CHRF()
    results = []
    for src, tgt in languages.installed_pairs():
        for spec in languages.engines_for_pair(src, tgt):
            before = vram_mb()
            eng = CTranslateEngine(spec)
            vram = vram_mb() - before
            eng.translate([rows[0][src]], src, tgt)           # warm-up
            hyps, lat = [], []
            for r in rows:
                t0 = time.perf_counter()
                hyps.append(eng.translate([r[src]], src, tgt)[0].text)
                lat.append(time.perf_counter() - t0)
            refs = [r[tgt] for r in rows]
            score = chrf.corpus_score(hyps, [refs]).score
            by_cat = {}
            for cat in sorted({r["category"] for r in rows}):
                idx = [i for i, r in enumerate(rows) if r["category"] == cat]
                by_cat[cat] = round(chrf.corpus_score([hyps[i] for i in idx], [[refs[i] for i in idx]]).score, 1)
            res = {"pair": f"{src}>{tgt}", "engine": spec.dir_name, "chrF": round(score, 1), "chrF_by_category": by_cat,
                   "latency_s": percentiles(lat), "vram_gb": round(vram / 1024, 2),
                   "samples": [(rows[i][src], hyps[i]) for i in (0, 11, 16, 21)]}
            results.append(res)
            print(f"{src}->{tgt} {spec.dir_name:26s} chrF {score:5.1f}  latency p50 {res['latency_s']['p50'] * 1000:4.0f} ms "
                  f"p90 {res['latency_s']['p90'] * 1000:4.0f} ms p99 {res['latency_s']['p99'] * 1000:4.0f} ms  "
                  f"VRAM {res['vram_gb']:.2f} GB  by category {by_cat}", flush=True)
            for s, h in res["samples"]:
                print(f"      {s}\n   -> {h}")
            eng.close()
            del eng
            gc.collect()
    out = ROOT / "docs" / "eval" / f"{time.strftime('%Y%m%d-%H%M%S')}_mt_bench.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"results -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
