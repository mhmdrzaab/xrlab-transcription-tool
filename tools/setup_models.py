"""One-time ONLINE setup: download / convert every model into ./models and the font into ./assets.

Run via setup.bat. This is the only code in the project that may touch the network.
Writes models/manifest.json (source, revision, file sizes, sha256) for verification.

    python -m tools.setup_models [--only whisper,vad,translation,fonts] [--keep-cache]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import paths  # noqa: E402

HF_CACHE = paths.MODELS / "_hf_cache"
os.environ["HF_HOME"] = str(HF_CACHE)
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
# Plain HTTP downloads proved more robust than the Xet backend on flaky connections.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
os.environ.pop("HF_HUB_OFFLINE", None)
os.environ.pop("TRANSFORMERS_OFFLINE", None)

WHISPER_REPOS = {
    paths.WHISPER_LIVE: "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    paths.WHISPER_CANONICAL: "Systran/faster-whisper-large-v3",
}
WHISPER_FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

SILERO_TAG = "v5.1.2"
SILERO_URL = f"https://github.com/snakers4/silero-vad/raw/{SILERO_TAG}/src/silero_vad/data/silero_vad.onnx"

INTER_VERSION = "4.0"
INTER_URL = f"https://github.com/rsms/inter/releases/download/v{INTER_VERSION}/Inter-{INTER_VERSION}.zip"
INTER_KEEP = {"InterVariable.ttf", "InterVariable-Italic.ttf", "Inter-Regular.ttf", "Inter-Medium.ttf",
              "Inter-SemiBold.ttf", "Inter-Bold.ttf", "LICENSE.txt"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def describe_dir(d: Path) -> dict:
    return {p.relative_to(d).as_posix(): {"bytes": p.stat().st_size, "sha256": sha256(p)}
            for p in sorted(d.rglob("*")) if p.is_file()}


def snapshot(repo: str, patterns: list[str], attempts: int = 8) -> tuple[Path, str]:
    """Download with one connection at a time and resume/retry on connection resets."""
    from huggingface_hub import snapshot_download
    for i in range(1, attempts + 1):
        try:
            local = Path(snapshot_download(repo_id=repo, allow_patterns=patterns, max_workers=1))
            return local, local.name  # snapshot folder name == commit hash
        except Exception as e:
            if i == attempts:
                raise
            wait = min(5 * i, 30)
            print(f"  download attempt {i}/{attempts} failed ({type(e).__name__}: {e}); retrying in {wait} s",
                  flush=True)
            time.sleep(wait)
    raise AssertionError("unreachable")


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "local-stt-setup"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


FORCE = False


def already(section: dict, key: str, model_file: Path) -> bool:
    if not FORCE and key in section and model_file.is_file():
        print(f"  {key}: already installed (use --force to redo)", flush=True)
        return True
    return False


def setup_whisper(manifest: dict) -> None:
    for name, repo in WHISPER_REPOS.items():
        out = paths.WHISPER_MODELS / name
        if already(manifest["whisper"], name, out / "model.bin"):
            continue
        print(f"[whisper] {name} <- {repo}", flush=True)
        src, rev = snapshot(repo, WHISPER_FILES)
        out.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            shutil.copy2(f.resolve(), out / f.name)
        manifest["whisper"][name] = {"source": f"hf:{repo}", "revision": rev, "files": describe_dir(out)}


def setup_vad(manifest: dict) -> None:
    print(f"[vad] silero {SILERO_TAG}", flush=True)
    if already(manifest["vad"], "silero", paths.SILERO_VAD_FILE):
        return
    data = fetch(SILERO_URL)
    paths.VAD_MODELS.mkdir(parents=True, exist_ok=True)
    paths.SILERO_VAD_FILE.write_bytes(data)
    manifest["vad"]["silero"] = {"source": SILERO_URL, "revision": SILERO_TAG,
                                 "files": describe_dir(paths.VAD_MODELS)}


def setup_translation(manifest: dict) -> None:
    import ctranslate2
    from transformers import AutoTokenizer
    from src import languages

    for spec in languages.translation_models():
        print(f"[translation] {spec.dir_name} <- {spec.hf_repo}", flush=True)
        if already(manifest["translation"], spec.dir_name, spec.path / "model.bin"):
            continue
        src, rev = snapshot(spec.hf_repo, ["*.json", "*.spm", "*.model", "*.txt",
                                           "pytorch_model.bin", "model.safetensors"])
        out = spec.path
        if out.exists():
            shutil.rmtree(out)
        conv = ctranslate2.converters.TransformersConverter(str(src))
        conv.convert(str(out), quantization="float16", force=True)
        AutoTokenizer.from_pretrained(str(src)).save_pretrained(str(out))
        manifest["translation"][spec.dir_name] = {
            "source": f"hf:{spec.hf_repo}", "revision": rev, "engine": spec.engine,
            "converted_with": f"ctranslate2 {ctranslate2.__version__}, float16",
            "files": describe_dir(out)}


def setup_fonts(manifest: dict) -> None:
    print(f"[fonts] Inter {INTER_VERSION}", flush=True)
    if already(manifest["fonts"], "inter", paths.FONTS / "InterVariable.ttf"):
        return
    data = fetch(INTER_URL)
    paths.FONTS.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            base = Path(info.filename).name
            if base in INTER_KEEP and ("extras/otf" not in info.filename):
                target = paths.FONTS / ("Inter-LICENSE.txt" if base == "LICENSE.txt" else base)
                target.write_bytes(z.read(info))
    manifest["fonts"]["inter"] = {"source": INTER_URL, "revision": INTER_VERSION,
                                  "files": describe_dir(paths.FONTS)}


# Free (SIL OFL) monospace faces close to the symposium poster lettering, from the Google Fonts repository.
GF = "https://raw.githubusercontent.com/google/fonts/main/"
EXTRA_FONTS = {
    "IBMPlexMono-Regular.ttf": "ofl/ibmplexmono/IBMPlexMono-Regular.ttf",
    "IBMPlexMono-Medium.ttf": "ofl/ibmplexmono/IBMPlexMono-Medium.ttf",
    "IBMPlexMono-SemiBold.ttf": "ofl/ibmplexmono/IBMPlexMono-SemiBold.ttf",
    "IBMPlexMono-OFL.txt": "ofl/ibmplexmono/OFL.txt",
    "JetBrainsMono[wght].ttf": "ofl/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
    "JetBrainsMono-OFL.txt": "ofl/jetbrainsmono/OFL.txt",
}


def setup_fonts_extra(manifest: dict) -> None:
    print("[fonts_extra] IBM Plex Mono, JetBrains Mono (OFL)", flush=True)
    if not FORCE and all((paths.FONTS / n).exists() for n in EXTRA_FONTS):
        print("  already installed (use --force to redo)", flush=True)
        return
    paths.FONTS.mkdir(parents=True, exist_ok=True)
    for name, rel in EXTRA_FONTS.items():
        (paths.FONTS / name).write_bytes(fetch(GF + rel))
    (paths.FONTS / "custom").mkdir(exist_ok=True)
    manifest["fonts"]["mono_extra"] = {"source": GF, "files": describe_dir(paths.FONTS)}


STEPS = {"whisper": setup_whisper, "vad": setup_vad, "translation": setup_translation, "fonts": setup_fonts,
         "fonts_extra": setup_fonts_extra}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=",".join(STEPS))
    ap.add_argument("--keep-cache", action="store_true", help="keep the HF download cache (~6 GB)")
    ap.add_argument("--force", action="store_true", help="re-download/convert even if installed")
    args = ap.parse_args()
    global FORCE
    FORCE = args.force

    paths.MODELS.mkdir(parents=True, exist_ok=True)
    manifest = {"whisper": {}, "vad": {}, "translation": {}, "fonts": {}}
    if paths.MODEL_MANIFEST.exists():
        manifest.update(json.loads(paths.MODEL_MANIFEST.read_text(encoding="utf-8")))

    failed = []
    for step in args.only.split(","):
        t0 = time.time()
        try:
            STEPS[step](manifest)
            print(f"[{step}] done in {time.time() - t0:.0f} s", flush=True)
        except Exception as e:  # report and continue with the other steps; exit code reflects failure
            print(f"[{step}] FAILED: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            failed.append(step)
        manifest["written"] = time.strftime("%Y-%m-%d %H:%M:%S")
        paths.MODEL_MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if not args.keep_cache and HF_CACHE.exists() and not failed:
        shutil.rmtree(HF_CACHE, ignore_errors=True)
    if failed:
        print(f"SETUP INCOMPLETE, failed steps: {failed}", file=sys.stderr)
        return 1
    print("All models installed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
