"""Phone / tablet remote control: key required, state JSON, commands reach the GUI thread."""
import json
import time
import urllib.error
import urllib.request

import pytest
from PySide6.QtWidgets import QApplication

import config
from src import languages
from src.gui.app_qt import make_app
from src.gui.backend import CALIBRATING, READY, RECORDING
from src.gui.theme import tokens
from src.gui.main_window import MainWindow
from tools.ui_simulator import SimBackend

A, B = [l.code for l in languages.all_languages()][:2]


def pump(sec=0.3):
    t0 = time.time()
    while time.time() - t0 < sec:
        QApplication.processEvents()
        time.sleep(0.02)


@pytest.fixture
def win():
    make_app()
    s = config.Settings()
    s.language.source_language, s.language.target_language = A, B
    s.remote_port = 0                         # any free port
    s.validate()
    be = SimBackend(s, speed=8)
    w = MainWindow(be, s, None)
    be._ready()
    w.apply_setting("remote_enabled", True)
    pump()
    yield w
    w.apply_setting("remote_enabled", False)
    be.stop()
    w.close()


def req(w, path, key=True, data=None):
    url = f"http://127.0.0.1:{w.remote_server.port}{path}"
    if key:
        url += ("&" if "?" in url else "?") + "k=" + w.settings.remote_key
    r = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                               headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(r, timeout=5)


def test_key_required(win):
    with pytest.raises(urllib.error.HTTPError) as e:
        req(win, "/api/state", key=False)
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(f"http://127.0.0.1:{win.remote_server.port}/api/state?k=wrong", timeout=5)


def test_page_and_state(win):
    r = req(win, "/")
    assert r.status == 200 and b"Start listening" in r.read() and "stt_key=" in r.headers["Set-Cookie"]
    st = json.loads(req(win, "/api/state").read())
    assert st["state"] == READY and st["source"] == A and st["target"] == B
    assert st["speakers"][0]["name"] == "Speaker 1"


def test_commands_reach_the_app(win):
    req(win, "/api/cmd", data={"cmd": "start"})
    pump(0.5)
    assert win.state in (CALIBRATING, RECORDING)
    req(win, "/api/cmd", data={"cmd": "swap"})
    pump()
    assert (win.settings.language.source_language, win.settings.language.target_language) == (B, A)
    px = win.settings.appearance.caption_px
    req(win, "/api/cmd", data={"cmd": "text_size", "delta": 4})
    pump()
    assert win.settings.appearance.caption_px == px + 4
    req(win, "/api/cmd", data={"cmd": "stop"})
    pump(0.5)
    assert win.state == READY


def test_phone_follows_theme_and_sets_audience_options(win):
    st = json.loads(req(win, "/api/state").read())
    assert st["palette"]["bg"] and len(st["themes"]) == 3 and st["settings"]["theme"] == "dark"
    req(win, "/api/cmd", data={"cmd": "set", "key": "theme", "value": "light"})
    req(win, "/api/cmd", data={"cmd": "set", "key": "orientation", "value": "landscape"})
    req(win, "/api/cmd", data={"cmd": "set", "key": "names", "value": False})
    req(win, "/api/cmd", data={"cmd": "set", "key": "layout", "value": "evil"})        # not an allowed value
    req(win, "/api/cmd", data={"cmd": "set", "key": "remote_key", "value": "x"})       # not an allowed key
    pump(0.6)
    s = win.settings
    assert (s.appearance.theme, s.display.orientation, s.display.speaker_names) == ("light", "landscape", False)
    assert s.display.layout == "flow" and s.remote_key != "x"
    assert win.appearance_panel.theme.buttons["light"].isChecked()                 # PC controls follow
    st = json.loads(req(win, "/api/state").read())
    assert st["palette"]["accent"].upper() == tokens.ACCENTS["red"][3]


def test_prepare_session_and_speakers_from_the_phone(win):
    from tools.ui_simulator import make_event
    win.backend.transcript.emit(make_event(0, "Speaker 1", A, "Alter Vortrag.", 1.0, None))
    pump()
    st = json.loads(req(win, "/api/state").read())
    assert st["can_edit_inputs"] and st["inputs"] and len(st["speaker_setup"]) == 1
    send = lambda **c: req(win, "/api/cmd", data=c)
    send(cmd="new_session", title="  Conference   Day 2 – Panel ")
    send(cmd="speaker_add")
    pump(0.5)
    s = win.settings
    assert s.session_title == "Conference Day 2 – Panel" and win.session_panel.title_edit.text() == s.session_title
    assert win.canvas.view.model().rowCount() == 0 and win.audience_model.passages == []
    assert len(s.speakers) == 2 and len(win.input_panel.cards) == 2
    send(cmd="speaker", index=1, field="name", value="Alex Example")
    send(cmd="speaker", index=1, field="language", value=B)
    send(cmd="speaker", index=1, field="target", value=None)
    send(cmd="speaker", index=1, field="color", value="pink")
    send(cmd="speaker", index=1, field="input", value="system")
    send(cmd="speaker", index=0, field="channel", value=1)
    send(cmd="speaker", index=1, field="name", value="")                 # ignored: empty
    send(cmd="speaker", index=9, field="name", value="Nobody")           # ignored: no such speaker
    send(cmd="speaker", index=1, field="language", value="xx")           # ignored: unknown language
    pump(0.6)
    sp = s.speakers[1]
    assert (sp.name, sp.language, sp.target, sp.color, sp.source) == ("Alex Example", B, None, "pink", "system")
    assert s.speakers[0].channel == 1
    assert win.input_panel.cards[1].name.text() == "Alex Example"   # the PC card follows
    st = json.loads(req(win, "/api/state").read())
    assert st["speaker_setup"][1]["name"] == "Alex Example" and st["speaker_setup"][1]["input"] == "system"
    # while listening: names may change, inputs and the speaker count may not, no new session
    send(cmd="start")
    pump(0.5)
    send(cmd="speaker", index=1, field="input", value=st["inputs"][0]["key"])
    send(cmd="speaker_remove", index=1)
    send(cmd="new_session", title="x")
    send(cmd="speaker", index=1, field="name", value="A. Example")
    pump(0.5)
    assert s.speakers[1].source == "system" and len(s.speakers) == 2 and s.session_title != "x"
    assert s.speakers[1].name == "A. Example"
    send(cmd="stop")
    pump(0.5)
    send(cmd="speaker_remove", index=1)
    pump(0.4)
    assert len(s.speakers) == 1


def test_mic_separation_from_the_phone(win):
    from src.audio.sources import CROSSTALK, strength_to_margin
    st = json.loads(req(win, "/api/state").read())
    assert st["settings"]["crosstalk"] is True and st["settings"]["crosstalk_strength"] == 7
    assert len(st["suppressed"]) == len(win.settings.speakers)
    req(win, "/api/cmd", data={"cmd": "set", "key": "crosstalk_strength", "value": 8})
    req(win, "/api/cmd", data={"cmd": "set", "key": "crosstalk_strength", "value": 99})    # not allowed
    pump(0.5)
    assert win.settings.audio.crosstalk_strength == 8 and CROSSTALK.margin_db == strength_to_margin(8)
    assert win.input_panel.xt_strength.slider.value() == 8                                 # PC follows
    req(win, "/api/cmd", data={"cmd": "set", "key": "crosstalk", "value": False})
    pump(0.4)
    assert CROSSTALK.enabled is False and not win.input_panel.xt.isChecked()
    win.apply_setting("audio.crosstalk", True)
    win.apply_setting("audio.crosstalk_strength", 7)


def test_unknown_command_rejected(win):
    with pytest.raises(urllib.error.HTTPError) as e:
        req(win, "/api/cmd", data={"cmd": "rm -rf"})
    assert e.value.code == 400


def test_urls_and_qr(win):
    urls = win.remote_server.urls()
    assert urls and all(u.startswith("http://") and f"k={win.settings.remote_key}" in u for u in urls)
    assert not win.session_panel.qr.pixmap().isNull()


def test_amplify_from_the_phone_and_the_pc(win):
    from src.audio.monitor import MONITOR
    st = json.loads(req(win, "/api/state").read())
    assert st["settings"]["amplify"] is False and st["settings"]["amplify_volume"] == 100
    req(win, "/api/cmd", data={"cmd": "set", "key": "amplify_volume", "value": 0})        # silent test
    req(win, "/api/cmd", data={"cmd": "set", "key": "amplify", "value": True})
    req(win, "/api/cmd", data={"cmd": "set", "key": "amplify_volume", "value": 1000})     # not allowed
    pump(0.6)
    a = win.settings.audio
    assert a.amplify is True and a.amplify_volume == 0 and MONITOR.enabled and MONITOR.gain == 0.0
    assert win.input_panel.amp.isChecked() and win.input_panel.amp_vol.slider.value() == 0   # PC follows
    assert MONITOR.running or MONITOR.error                       # real output opened (or reported why not)
    win.apply_setting("audio.amplify", False)
    assert not MONITOR.running and not win.input_panel.amp.isChecked()
    win.apply_setting("audio.amplify_volume", 100)
