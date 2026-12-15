"""Phase 3 integration: the REAL engine behind the real window.

A separate process plays a WAV; the speaker's source is "System audio" (process loopback, this app
excluded). The words must appear in the transcript, translated, and in the session files.
Plays ~7 s of audio through the speakers.
"""
import json
import subprocess
import sys
import time

import pytest
from PySide6.QtTest import QTest

import config
from src import languages, paths
from src.core.events import TR_OK
from src.gui.app_qt import make_app
from src.gui.backend import READY, RECORDING
from src.gui.engine_backend import EngineBackend
from src.gui.main_window import MainWindow

pytestmark = pytest.mark.gpu
A, B = [l.code for l in languages.all_languages()][:2]


def wait_for(cond, timeout, step=0.03):
    """Pump Qt events and SLEEP (releases the GIL) so engine worker threads make progress."""
    from PySide6.QtWidgets import QApplication
    t0 = time.time()
    while time.time() - t0 < timeout:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(step)
    return False


def test_real_engine_in_gui_system_audio(tmp_path):
    """Runs with the gently moving audience light on (the default) to show it does not slow recognition."""
    app = make_app()
    s = config.Settings()
    s.language.source_language, s.language.target_language = A, B
    s.speakers = [config.SpeakerSettings(name="Lautsprecher", source="system")]
    s.sessions_dir = str(tmp_path)
    s.validate()
    be = EngineBackend(s)
    w = MainWindow(be, s, None)
    w.resize(1440, 900)
    w.show()
    be.startup()
    assert wait_for(lambda: w.state == READY, 180), f"engine did not become ready (state {w.state})"
    w.max_stall_ms = 0.0
    w.toggle_recording()
    assert wait_for(lambda: w.state == RECORDING, 10)
    wav = paths.TEST_DATA / "smoke" / f"{A}_smoke.wav"
    player = subprocess.Popen([sys.executable, "-c",
                               f"import time, winsound; time.sleep(0.5); winsound.PlaySound(r'{wav}', winsound.SND_FILENAME)"])
    assert wait_for(lambda: player.poll() is not None, 30)    # never block the GUI thread while waiting
    rows = lambda: w.canvas.view.model().rows
    assert wait_for(lambda: len(rows()) >= 2 and all(r.ev.translation_status == TR_OK for r in rows()), 25), \
        [r.ev.source_text for r in rows()]
    text = " ".join(r.ev.source_text for r in rows())
    print("\nGUI transcript:", text)
    print("translations:", [r.ev.translated_text for r in rows()])
    print(f"GUI max stall with the real engine: {w.max_stall_ms:.1f} ms, "
          f"final latency (median) {w.metrics.final_latency_s}, live {w.metrics.live_latency_s}")
    assert "Untersuchung" in text or "Messung" in text
    assert w.audience_model.passages, "audience got nothing"
    assert w.metrics.final_latency_s is not None and w.metrics.gpu_name
    folder = w.metrics.session_folder
    w.toggle_recording()
    assert wait_for(lambda: w.state == READY, 30)
    lines = (tmp_path / folder.split("\\")[-1] / "data" / "session.jsonl").read_text(encoding="utf-8").splitlines()
    assert sum(json.loads(l)["type"] == "segment" for l in lines) >= 2
    assert w.max_stall_ms < 150
    w.close()
