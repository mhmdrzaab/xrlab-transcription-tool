"""Headless CLI: transcribe a WAV file or a live microphone, printing provisional and final text."""
from __future__ import annotations

import json
import signal
import sys
import threading
import time

from src import languages
from src.core.events import CANONICAL, PROVISIONAL, TR_FAILED, TR_OK, StatusEvent, TranscriptEvent
from src.core.writer import fmt_ts


class ConsolePrinter:
    def __init__(self, show_provisional: bool):
        self.show_provisional = show_provisional
        self._lock = threading.Lock()
        self._live_len = 0

    def _clear_live(self):
        if self._live_len:
            sys.stdout.write("\r" + " " * self._live_len + "\r")
            self._live_len = 0

    def __call__(self, ev) -> None:
        with self._lock:
            if isinstance(ev, StatusEvent):
                self._clear_live()
                print(f"  [{ev.level}] {ev.message}", flush=True)
                return
            if not isinstance(ev, TranscriptEvent):
                return
            if ev.stage == PROVISIONAL:
                if not self.show_provisional:
                    return
                self._clear_live()
                if not ev.words:
                    return
                words = [w.text for w in ev.words]
                stable = "".join(words[:ev.stable_words]).strip()
                tail = "".join(words[ev.stable_words:]).strip()
                line = f"  … {stable} [{tail}]" if tail else f"  … {stable}"
                line = line[-150:]
                sys.stdout.write(line)
                sys.stdout.flush()
                self._live_len = len(line)
                return
            if ev.stage == CANONICAL and ev.revision == 0:
                self._clear_live()
                print(f"[{fmt_ts(ev.start)}] {ev.speaker} ({ev.source_language}): {ev.source_text}", flush=True)
            elif ev.translation_status == TR_OK:
                self._clear_live()
                print(f"           -> ({ev.target_language}) {ev.translated_text}", flush=True)
            elif ev.translation_status == TR_FAILED:
                self._clear_live()
                print(f"           -> ({ev.target_language}) [translation failed]", flush=True)


def _target(args, lang):
    if args.target in (None, "off"):
        return None
    languages.get(args.target)
    if args.target == lang:
        raise SystemExit("target language must differ from the spoken language")
    return args.target


def run(args) -> int:
    import config
    from src.audio.capture import FileSource, MicCapture
    from src.core.pipeline import MicSpec, Models, Pipeline, file_noise_floor

    settings = config.load()
    lang = args.lang or settings.language.source_language
    languages.get(lang)
    tgt = _target(args, lang) if args.target is not None else settings.language.target_language
    tier1 = not args.no_tier1 and (args.live or args.realtime)
    print(f"Spoken: {languages.get(lang).native_name} | Translate to: "
          f"{languages.get(tgt).native_name if tgt else 'Off'} | provisional: {'on' if tier1 else 'off'}", flush=True)
    models = Models.load(tier1=tier1, progress=lambda m: print(m, flush=True))

    if args.file:
        src = FileSource(0, args.file, realtime=args.realtime)
        spec = MicSpec(0, src, settings.audio.speaker1_name, lang, tgt, floor_db=file_noise_floor(src.audio))
        print(f"File: {args.file} ({src.duration:.1f} s)", flush=True)
    else:
        src = MicCapture(0, settings.audio.mic1_device, stats=None)
        spec = MicSpec(0, src, settings.audio.speaker1_name, lang, tgt, calibrate_s=2.0)

    from src.engine.segmenter import SegmenterConfig
    p = Pipeline(models, [spec], save=not args.no_save, save_raw_audio=settings.audio.save_raw_audio,
                 enable_tier1=tier1, seg_cfg=SegmenterConfig.from_settings(settings.vad),
                 gate_margin_db=settings.vad.noise_gate_margin_db,
                 engine_prefs=settings.language.translation_engine)
    if isinstance(src, MicCapture):
        src.stats, src.bus = p.stats, p.bus
        print("Measuring room noise… (2 s, please stay quiet)", flush=True)
    p.bus.subscribe(ConsolePrinter(show_provisional=tier1))

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *a: stop.set())
    t0 = time.time()
    p.start()
    if args.file:
        while not p.wait_sources_done(timeout=0.2):
            if stop.is_set():
                break
        p.drain()
    else:
        print("Listening… (Ctrl+C to stop)", flush=True)
        while not stop.wait(0.2):
            if args.seconds and time.time() - t0 >= args.seconds:
                break
    summary = p.stop()
    print("-" * 70)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0
