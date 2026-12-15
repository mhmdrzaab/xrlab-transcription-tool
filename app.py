"""Entry point.

    python app.py                                       the app (real engine)
    python app.py --diagnostic                          verify GPU / models / mics / offline
    python app.py --file x.wav --lang de --target en    transcribe (+ translate) a WAV file headlessly
    python app.py --file x.wav --realtime               same, paced in real time (provisional + latency)
    python app.py --live --lang en --target de          headless live microphone (Ctrl+C to stop)
    python app.py --ui-demo                             the real UI driven by the scripted simulator
"""
from __future__ import annotations

import argparse
import logging
import sys

# Must run before any heavy import: offline flags, CUDA DLL dirs, network guard.
from src.runtime_env import prepare_runtime

prepare_runtime(block_network=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    ap = argparse.ArgumentParser(description="Local real-time speech-to-text and translation")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--diagnostic", action="store_true", help="run the full system diagnostic")
    mode.add_argument("--ui-demo", action="store_true", help="run the UI against the scripted simulator")
    mode.add_argument("--file", metavar="WAV", help="transcribe a WAV file headlessly")
    mode.add_argument("--live", action="store_true", help="headless live-microphone transcription")
    ap.add_argument("--lang", help="spoken language code from the registry (default: settings)")
    ap.add_argument("--target", help="translation target language code, or 'off' (default: settings)")
    ap.add_argument("--realtime", action="store_true", help="--file: feed audio at real-time speed (enables provisional + latency)")
    ap.add_argument("--no-tier1", action="store_true", help="disable provisional decoding")
    ap.add_argument("--no-save", action="store_true", help="do not create a session folder")
    ap.add_argument("--seconds", type=float, default=0, help="--live: stop after N seconds")
    ap.add_argument("--no-mic-probe", action="store_true", help="diagnostic: list mics but do not open one")
    args = ap.parse_args(argv)

    if args.diagnostic:
        from src.diagnostics.diagnostic import main as diag
        return diag(mic_probe=not args.no_mic_probe)
    if args.file or args.live:
        from src.cli import run
        return run(args)
    if args.ui_demo:
        from src.gui.app_qt import run_demo
        return run_demo()
    from src.gui.app_qt import run_app
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
