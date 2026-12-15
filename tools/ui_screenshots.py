"""Render the UI states into docs/ui/ (dark + light, 1440x900 and 1920x1080), deterministic.

    python -m tools.ui_screenshots                 # all states
    python -m tools.ui_screenshots --scale 1.5     # DPI check
    python -m tools.ui_screenshots --only input,display --themes dark --sizes 1440x900
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--only", default="")
    ap.add_argument("--themes", default="dark,light")
    ap.add_argument("--sizes", default="1440x900,1920x1080")
    args = ap.parse_args()
    os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"

    from src.runtime_env import prepare_runtime
    prepare_runtime()
    from PySide6.QtCore import QEvent, Qt
    import config
    from src.core.events import TR_FAILED, TR_OK, StatusEvent
    from src.gui.app_qt import make_app
    from src.gui.backend import CALIBRATING, LOADING, READY, RECORDING, TESTING, Metrics, Readiness
    from src.gui.main_window import MainWindow
    from tools.ui_simulator import SCRIPT, SIM_FINAL_S, SIM_GPU, SIM_LIVE_S, SIM_VRAM_GB, SimBackend, make_event

    app = make_app()
    out = ROOT / "docs" / "ui"
    out.mkdir(parents=True, exist_ok=True)
    T0 = time.mktime((2026, 11, 12, 11, 32, 40, 0, 0, -1))

    def pump(n=6):
        for _ in range(n):
            app.processEvents()

    def settings(theme_name, speakers=2, target="en", tab=0, view="both"):
        s = config.Settings()
        s.language.source_language, s.language.target_language = "de", target
        s.appearance.theme = theme_name
        sp = [config.SpeakerSettings(name="Anna", device="DJI Mic 3 Receiver", channel=0),
              config.SpeakerSettings(name="Ben", device="DJI Mic 3 Receiver", channel=1, language="en"),
              config.SpeakerSettings(name="Livestream", source="app", app_exe="chrome.exe", language="en"),
              config.SpeakerSettings(name="Clara", device="DJI Mic 3 Receiver", channel=2)]
        s.speakers = sp[:speakers]
        s.ui["tab"] = tab
        s.ui["view"] = view
        s.validate()
        return s

    def window(s, size):
        be = SimBackend(s)
        w = MainWindow(be, s, None)
        w.fullscreen_captions = False
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(*size)
        w.show()
        w.canvas.view.model().session_start_wall = T0
        pump()
        return w, be

    def ready(w, be, rec=False, state=RECORDING, fresh=False):
        be.mics_changed.emit(be.mic_infos())
        be.readiness.emit(Readiness(True, True, True, {"microphone": "DJI Mic 3 Receiver · 4 channels",
                                                       "gpu": "RTX 3070 Ti Laptop · CUDA float16",
                                                       "models": "large-v3-turbo · large-v3 · Opus-MT"}))
        busy = rec and not fresh
        be.metrics.emit(Metrics(SIM_GPU, SIM_VRAM_GB, "cuda", SIM_LIVE_S if busy else None,
                                SIM_FINAL_S if busy else None, T0 + 761 if busy else None, 128 if busy else 0,
                                None, {"rejected.tier2.no_speech": 3} if busy else {}))
        be.state_changed.emit(state if rec else READY)
        if rec:
            w.rec_started = time.time() - (1 if fresh else 761)
        be.levels.emit({i: (-26.0 if i == 0 else -50.0, -20.0 if i == 0 else -46.0)
                        for i in range(len(w.settings.speakers))})
        pump()

    def freeze(w):
        # finish the flow fade-in / glide (screenshots are taken milliseconds after the text arrives)
        m = w.audience_model
        for d in (m.seen, m.settled_at):
            for k in d:
                d[k] -= 30.0
        for v in [w.preview_view] + ([w.audience_window.view] if w.audience_window else []):
            if v.isVisible():
                v.grab()               # paint once so the newest sentence is registered (starts its glide) …
            v.settle_motion()          # … then jump to the resting position
        w.canvas.live._anim.stop()
        w.canvas.live._pulse = 0.5
        w.canvas.view._shimmer.stop()
        w.canvas.view.delegate.shimmer_phase = 0.55
        w.loading._anim.stop()
        w.loading._pulse = 0.2
        w.empty._anim.stop()
        w._tick_clock()

    def add(w, ev):
        w.backend.transcript.emit(ev)
        pump(2)
        w._flush()

    def conversation(w, lines, fail_idx=(), pending_idx=()):
        s, t = w.settings, 2.0
        for i, (mic, texts) in enumerate(lines):
            mic = mic if mic < len(s.speakers) else 0
            src, tgt = s.speaker_language(mic), s.speaker_target(mic)
            text = texts[src]
            ev = make_event(mic, s.speakers[mic].name, src, text, t, tgt)
            add(w, ev)
            if tgt and i not in pending_idx:
                add(w, ev.evolve(translation_status=TR_FAILED) if i in fail_idx
                    else ev.evolve(translation_status=TR_OK, translated_text=texts[tgt]))
            t += len(text.split()) * 0.38 + 1.4

    def live(w, mic, text, stable):
        s = w.settings
        add(w, make_event(mic, s.speakers[mic].name, s.speaker_language(mic), text, 60.0, None, "provisional",
                          stable=stable))

    # -------------------------------------------------------------- states
    def s01_loading(th, size):
        w, be = window(settings(th), size)
        be.state_changed.emit(LOADING)
        be.loading_step.emit("Loading accurate model…", 2, 5)
        return w

    def s02_ready(th, size):
        w, be = window(settings(th), size)
        ready(w, be)
        return w

    def s03_calibrating(th, size):
        w, be = window(settings(th), size)
        ready(w, be, rec=True, state=CALIBRATING, fresh=True)
        w.empty.calib_progress = 0.45
        return w

    def s04_conversation(th, size):
        w, be = window(settings(th), size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:6])
        live(w, 1, "And then we can write the report together", 5)
        return w

    def s05_pending_failed(th, size):
        w, be = window(settings(th), size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:5], fail_idx=(3,), pending_idx=(4,))
        return w

    def s06_translation_off(th, size):
        w, be = window(settings(th, speakers=1, target=None, view="transcript"), size)
        ready(w, be, rec=True)
        conversation(w, [l for l in SCRIPT if l[0] == 0])
        return w

    def s07_input_tab(th, size):
        w, be = window(settings(th, speakers=4, tab=0, view="preview"), size)
        ready(w, be)
        return w

    def s08_appearance_tab(th, size):
        w, be = window(settings(th, tab=2, view="preview"), size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:4])
        for sec in ("appearance.theme", "appearance.interface"):
            w.panels[2].sections[sec].set_open(True)
        return w

    def s09_display_tab(th, size):
        w, be = window(settings(th, tab=1, view="preview"), size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:5])
        live(w, 0, "Wir vermuten, dass die Steinwände die Wärme", 6)
        w.panels[1].sections["audience.layout"].set_open(True)
        return w

    def s10_translation_tab(th, size):
        w, be = window(settings(th, tab=3), size)
        ready(w, be)
        return w

    def s11_toasts(th, size):
        w, be = window(settings(th), size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:3])
        be.status.emit(StatusEvent("overflow", "Audio buffer overflow: 12 blocks dropped (counted in Diagnostics)",
                                   "warning"))
        be.demo_warnings()
        pump()
        return w

    def s12_cpu(th, size):
        w, be = window(settings(th), size)
        ready(w, be, rec=True)
        be.metrics.emit(Metrics(None, None, "cpu", 2.8, 9.4, T0 + 761, 42))
        conversation(w, SCRIPT[:2])
        be.status.emit(StatusEvent("cpu_fallback", "GPU unavailable: running on CPU, recognition is slow", "error"))
        pump()
        return w

    def s13_input_test(th, size):
        w, be = window(settings(th, speakers=3, tab=0, view="transcript"), size)
        ready(w, be)
        be.state_changed.emit(TESTING)
        be.levels.emit({0: (-22.0, -16.0), 1: (-58.0, -54.0), 2: (-35.0, -30.0)})
        pump()
        w._flush()
        return w

    def s15_four_speakers_plex(th, size):
        s = settings(th, speakers=4, view="preview", tab=1)
        s.appearance.caption_font = "IBM Plex Mono"
        s.appearance.caption_px = 48
        w, be = window(s, size)
        ready(w, be, rec=True)
        lines = [(0, SCRIPT[0][1]), (1, SCRIPT[2][1]), (3, SCRIPT[3][1]), (2, {"en": "On the livestream we can see "
                 "the projection on the back wall reacting to every movement.", "de": "Im Livestream sieht man, wie "
                 "die Projektion an der Rückwand auf jede Bewegung reagiert."}), (1, SCRIPT[4][1])]
        conversation(w, lines)
        return w

    def s16_forum12(th, size):
        s = settings(th, speakers=3, view="preview", tab=2)
        s.appearance.theme = "forum12"
        w, be = window(s, size)
        ready(w, be, rec=True)
        conversation(w, [SCRIPT[0], SCRIPT[2], SCRIPT[3], SCRIPT[4]])
        return w

    def s17_passages(th, size):
        s = settings(th, speakers=2, view="preview", tab=1)
        s.display.layout = "shared"
        w, be = window(s, size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:6])
        return w

    def s18_landscape(th, size):
        s = settings(th, speakers=3, view="preview", tab=1)
        s.display.orientation = "landscape"
        w, be = window(s, size)
        ready(w, be, rec=True)
        conversation(w, [SCRIPT[0], SCRIPT[2], SCRIPT[3], SCRIPT[4], SCRIPT[1]])
        return w

    def s19_arrival(th, size):
        """Mid-arrival: the newest sentence is half faded in, the previous one is dimming to its step."""
        s = settings(th, speakers=2, view="preview", tab=1)
        w, be = window(s, size)
        ready(w, be, rec=True)
        conversation(w, SCRIPT[:5])
        w._arrival_shot = True
        return w

    states = [s01_loading, s02_ready, s03_calibrating, s04_conversation, s05_pending_failed, s06_translation_off,
              s07_input_tab, s08_appearance_tab, s09_display_tab, s10_translation_tab, s11_toasts, s12_cpu,
              s13_input_test, s15_four_speakers_plex, s16_forum12, s17_passages, s18_landscape, s19_arrival]
    audience_shots = {"s09_display_tab", "s16_forum12", "s17_passages", "s18_landscape"}
    extra = []
    if args.only:
        states = [s for s in states if any(k in s.__name__ for k in args.only.split(","))]
    sizes = [tuple(int(v) for v in s.split("x")) for s in args.sizes.split(",")]
    written = []
    for th in args.themes.split(","):
        for size in sizes:
            for fn in states:
                w = fn(th, size)
                freeze(w)
                if getattr(w, "_arrival_shot", False):
                    m = w.audience_model
                    newest = m.passages[-1].id
                    for d in (m.seen, m.settled_at):
                        d[newest] = time.monotonic() - 0.4          # half way through the 0.8 s fade
                    w.preview_view.invalidate()
                pump()
                tag = "" if args.scale == 1.0 else f"_x{args.scale:g}"
                name = f"{fn.__name__[1:]}_{th}_{size[0]}x{size[1]}{tag}.png"
                w.grab().save(str(out / name))
                written.append(name)
                if fn.__name__ in audience_shots and size == sizes[0]:
                    # the audience window itself, in the chosen orientation, same model as the preview
                    w.toggle_audience()
                    aw = w.audience_window
                    aw.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                    aw.resize(*aw.SIZES[w.settings.display.orientation])
                    pump()
                    freeze(w)
                    pump()
                    aname = ("14_audience_window" if fn is s09_display_tab else
                             f"{fn.__name__[1:]}_audience") + f"_{th}_{aw.width()}x{aw.height()}{tag}.png"
                    aw.grab().save(str(out / aname))
                    written.append(aname)
                    aw.close()
                for t in list(w.toasts.toasts):
                    t.dismiss()
                w.close()
                w.deleteLater()
                # processEvents() does not run deferred deletes: without this every old window stays alive and
                # each theme change repaints all of them (render time grew to ~25 s per screenshot)
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                pump()
    print(f"{len(written)} screenshots -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
