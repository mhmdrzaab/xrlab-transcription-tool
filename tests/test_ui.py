"""UI tests on the real widgets driven by the simulator backend (no engine)."""
import time

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

import config
from src import languages
from src.core.events import TR_FAILED, TR_OK, TR_PENDING
from src.gui.app_qt import make_app
from src.gui.backend import CALIBRATING, READY, RECORDING, TESTING
from src.gui.main_window import MainWindow
from src.gui.theme import tokens
from src.gui.theme.manager import theme
from tools.ui_simulator import SCRIPT, SimBackend, make_event

A, B = [l.code for l in languages.all_languages()][:2]


@pytest.fixture(scope="module")
def app():
    return make_app()


def make_settings(n=2):
    s = config.Settings()
    s.language.source_language, s.language.target_language = A, B
    s.speakers = [config.SpeakerSettings(name="Anna", device="DJI Mic 3 Receiver", channel=0),
                  config.SpeakerSettings(name="Ben", device="DJI Mic 3 Receiver", channel=1, language=B)][:n]
    s.validate()
    return s


@pytest.fixture
def win(app):
    s = make_settings()
    be = SimBackend(s, speed=8.0)
    w = MainWindow(be, s, None)
    w.fullscreen_captions = False
    w.resize(1440, 900)
    w.show()
    w.raise_()
    w.activateWindow()
    QTest.qWaitForWindowExposed(w)
    QTest.qWaitForWindowActive(w, 2000)       # window shortcuts need the window to be active
    be._ready()
    QTest.qWait(50)
    yield w
    w.backend.stop()
    if w.audience_window:
        w.audience_window.close()
    w.close()
    w.deleteLater()
    QTest.qWait(20)


def pump(ms=80):
    QTest.qWait(ms)


def key(w, k, mod=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(w.windowHandle(), k, mod)
    pump()


# ---------------------------------------------------------------- accessibility
@pytest.mark.parametrize("th", ["dark", "light", "forum12", "custom:dark", "custom:light"])
@pytest.mark.parametrize("accent", list(tokens.ACCENTS) + ["#FFEE00", "#0000FF", "#FF00FF", "#777777", "#101010"])
def test_wcag_aa_contrast(th, accent):
    """Every theme, every preset accent and some awkward custom colours stay readable."""
    th, _, base = th.partition(":")
    pal = tokens.palette(th, accent, base or "dark")
    for fg in ("text", "text-2", "text-muted", "accent-fg", "danger", "warning", "success"):
        for bg in ("bg", "surface", "elevated"):
            assert tokens.contrast(pal[fg], pal[bg]) >= 4.5, f"{th}/{accent}: {fg} on {bg}"
    assert tokens.contrast(pal["accent-text"], pal["accent"]) >= 4.4      # button text on the accent fill
    for i in range(1, tokens.N_SPEAKER_COLORS + 1):
        assert tokens.contrast(pal[f"speaker-{i}"], pal["bg"]) >= 3.0


# ---------------------------------------------------------------- shortcuts
def test_f8_starts_and_stops(win):
    key(win, Qt.Key.Key_F8)
    assert win.state in (CALIBRATING, RECORDING) and win.start_btn.recording
    key(win, Qt.Key.Key_F8)
    assert win.state == READY and not win.start_btn.recording


def test_ctrl_comma_toggles_settings_column(win):
    assert win.panel_host.isVisible()
    key(win, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)
    assert not win.panel_host.isVisible()
    key(win, Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier)
    assert win.panel_host.isVisible()


@pytest.mark.parametrize("k,mod", [(Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier),
                                   (Qt.Key.Key_F2, Qt.KeyboardModifier.NoModifier)])
def test_mic_shortcuts_open_input_tab(win, k, mod):
    win.select_tab(3)
    key(win, k, mod)
    assert win.stack.currentIndex() == 0
    assert win.input_panel.cards[0].source.hasFocus()


def test_tab_shortcuts(win):
    for i, k in enumerate((Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4)):
        key(win, k, Qt.KeyboardModifier.ControlModifier)
        assert win.stack.currentIndex() == i and win.tab_buttons[i].isChecked()


def test_f11_opens_audience_window_and_escape(win):
    key(win, Qt.Key.Key_F11)
    assert win.audience_window is not None and win.audience_window.isVisible()
    win.activateWindow()
    key(win, Qt.Key.Key_Escape)                      # not fullscreen in tests -> no-op, must not crash
    win.toggle_audience()
    assert not win.audience_window.isVisible()


def test_swap_shortcut(win):
    key(win, Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    s = win.settings
    assert (s.language.source_language, s.language.target_language) == (B, A)
    assert win.input_panel.src.currentData() == B and win.input_panel.tgt.currentData() == A


def test_copy_and_save_shortcuts(win, tmp_path, monkeypatch):
    win.backend.transcript.emit(make_event(0, "Anna", A, "Hallo zusammen.", 1.0, None))
    pump()
    key(win, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert "Hallo zusammen." in QGuiApplication.clipboard().text()
    out = tmp_path / "t.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    key(win, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert "Hallo zusammen." in out.read_text(encoding="utf-8")


def test_shortcuts_in_tooltips(win):
    assert "F8" in win.start_btn.toolTip()
    assert "Ctrl+1" in win.tab_buttons[0].toolTip()
    assert "Ctrl+Shift+L" in win.input_panel.swap.toolTip()
    assert "F11" in win.audience_btn.toolTip()
    assert "Ctrl+S" in win.save_btn.toolTip()


# ---------------------------------------------------------------- speakers / languages
def test_interpreter_mode_targets(win):
    s = win.settings
    assert s.speaker_target(0) == B and s.speaker_target(1) == A
    assert "→" in win.input_panel.cards[1].resolved.text()


def test_add_and_remove_speakers(win):
    win.command("add_speaker")
    assert len(win.settings.speakers) == 3 and len(win.input_panel.cards) == 3 and len(win.meters) == 3
    assert win.settings.speakers[2].channel == 2           # next DJI channel
    win.command("remove_speaker:2")
    assert len(win.settings.speakers) == 2 and len(win.input_panel.cards) == 2


def test_sources_locked_while_listening(win):
    card = win.input_panel.cards[0]
    assert card.source.isEnabled()
    win.backend.start()
    pump()
    assert not card.source.isEnabled() and card.name.isEnabled()   # names/languages stay editable
    win.backend.stop()
    pump()
    assert card.source.isEnabled()


def test_input_test_state(win):
    win.input_panel.test_btn.click()
    pump()
    assert win.state == TESTING
    win.input_panel.test_btn.click()
    pump()
    assert win.state == READY


# ---------------------------------------------------------------- transcript / audience
def test_translation_states_and_retry(win):
    view = win.canvas.view
    ev = make_event(0, "Anna", A, "Erster Satz.", 1.0, B)
    win.backend.transcript.emit(ev)
    pump()
    assert view.model().rows[-1].ev.translation_status == TR_PENDING
    # audience never shows a blank line: original while the translation is pending
    assert win.preview_view._main_text(view.model().rows[-1].ev)[0] == "Erster Satz."
    win.backend.transcript.emit(ev.evolve(translation_status=TR_FAILED))
    pump()
    assert view.model().rowCount() == 1
    got = []
    view.retry.connect(got.append)
    pump()
    row = view.model().rows[0]
    rr = row.cache["retry_rect"]
    pos = view.visualRect(view.model().index(0)).topLeft() + QPoint(int(rr.center().x()), int(rr.center().y()))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
    pump()
    assert got == [ev.id]


def test_audience_shows_translation_with_original(win):
    ev = make_event(1, "Ben", B, "Sounds good.", 1.0, A)
    win.backend.transcript.emit(ev.evolve(translation_status=TR_OK, translated_text="Klingt gut."))
    pump()
    p = win.audience_model.passages[-1]
    assert win.preview_view._main_text(p) == ("Klingt gut.", "Sounds good.")
    win.apply_setting("display.shows", "original")
    assert win.preview_view._main_text(p) == ("Sounds good.", None)


@pytest.mark.parametrize("mode,expected", [("pause_or_speaker", 3), ("pause_or_length", 2), ("pause", 2),
                                           ("speaker", 3), ("never", 1)])
def test_flow_paragraph_modes(win, mode, expected):
    """Anna, Ben (same breath), then Anna after a 10 s pause."""
    d = win.settings.display
    d.paragraphs = mode
    evs = [make_event(0, "Anna", A, "Erster Satz.", 0.0, None), make_event(1, "Ben", B, "Second one.", 2.0, None),
           make_event(0, "Anna", A, "Nach der Pause.", 15.0, None)]
    paras = win.preview_view._flow_paragraphs(evs)
    assert len(paras) == expected


def test_paragraph_aware_dimming():
    from src.gui.views.audience import AudienceView, PARA_OLDEST, PARA_PREV, PARA_SAME
    a = AudienceView._para_alphas([0, 0, 1, 1, 1], 4)          # 2 paragraphs, newest = last
    assert a[4] == 1.0 and a[3] == a[2] == PARA_SAME           # the current thought stays readable
    assert a[0] == a[1] == PARA_PREV                           # the previous paragraph steps back as a block
    old = AudienceView._para_alphas([0, 1, 2, 3, 4, 5, 6], 6)
    assert old[0] == PARA_OLDEST and old == sorted(old)        # older = dimmer, never below the floor


def _sentences(win, n=6, long=False):
    words = "und dann haben wir die Werte aus der letzten Woche noch einmal genau verglichen"
    for i in range(n):
        win.backend.transcript.emit(make_event(i % 2, "Anna" if i % 2 == 0 else "Ben", A,
                                               f"Satz {i} {words if long else 'kurz'}.", i * 2.0, None))
    pump()


@pytest.mark.parametrize("layout", ["flow", "side_by_side", "shared"])
@pytest.mark.parametrize("style", ["rolling", "stream", "teleprompter", "still"])
def test_every_style_in_every_layout(win, layout, style):
    win.apply_setting("display.layout", layout)
    win.apply_setting("display.style", style)
    v = win.preview_view
    _sentences(win, 4)
    for _ in range(4):                                           # first frames and a later one paint cleanly
        v.grab()
        pump(40)
    v.settle_motion()
    v.grab()


def test_stream_reveals_at_reading_pace(win):
    win.apply_setting("display.style", "stream")
    v = win.preview_view
    v.grab()
    _sentences(win, 1, long=True)
    e = win.audience_model.passages[-1]
    n = len(win.preview_view._main_text(e)[0].split())
    v.grab()
    pump(300)
    v.grab()
    r1 = v._cols["all"].rev.get(e.id, 0)
    pump(600)
    v.grab()
    r2 = v._cols["all"].rev.get(e.id, 0)
    assert 0 < r1 < r2 < n                                       # words keep appearing, not all at once
    assert v._hidden_ranges([(0, e, v._main_text(e)[0])], v._cols["all"], v._cols["all"].geo)


def test_teleprompter_scrolls_continuously(win):
    win.apply_setting("display.style", "teleprompter")
    v = win.preview_view
    _sentences(win, 3)
    v.grab()
    _sentences(win, 3, long=True)
    v.grab()
    lag1 = v._cols["all"].lag
    pump(250)
    v.grab()
    lag2 = v._cols["all"].lag
    assert lag1 > 0 and 0 <= lag2 < lag1                         # moving up, smoothly, not in one jump


def test_all_flow_options_render(win):
    for key, _, items, _ in __import__("src.gui.views.tabs", fromlist=["x"]).FLOW_OPTIONS:
        for value, _label in items:
            win.apply_setting(f"display.{key}", value)
            win.backend.transcript.emit(make_event(len(value) % 2, "Anna" if len(value) % 2 == 0 else "Ben", A,
                                                   f"Option {key} = {value}.", time.time() % 100, None))
            pump(30)
            win.preview_view.grab()            # must paint without errors


def test_forum12_themes_the_whole_app_and_only_colours(win):
    a, d = win.settings.appearance, win.settings.display
    win.apply_setting("appearance.theme", "forum12")
    pump()
    assert theme().resolved == "dark" and theme().hex("glow-b") == tokens.FORUM12_GLOW_B
    assert theme().hex("accent") == tokens.ACCENTS["magenta"][0]
    sheet = QApplication.instance().styleSheet()
    assert tokens.FORUM12["surface"] in sheet and tokens.FORUM12["bg"] in sheet   # control panel too
    assert (a.accent, a.caption_font, d.title) == ("red", "", "")           # nothing else touched
    win.select_tab(2)
    assert not win.appearance_panel.custom_box.isVisible()                    # accent choice only in Custom
    win.apply_setting("appearance.theme", "dark")
    pump()
    assert theme().hex("accent") == tokens.DARK["accent"]


def test_custom_theme_any_colour_on_either_base(win):
    win.select_tab(2)
    win.apply_setting("appearance.theme", "custom")
    win.appearance_panel.theme.set_value("custom")
    win.appearance_panel._custom_state()
    assert win.appearance_panel.custom_box.isVisible()
    win.apply_setting("appearance.accent", "#33CC99")
    win.apply_setting("appearance.custom_base", "light")
    pump()
    assert theme().resolved == "light" and theme().hex("accent") == "#33CC99"
    assert tokens.contrast(theme().hex("accent-fg"), theme().hex("elevated")) >= 4.5   # readable as text
    assert tokens.LIGHT["bg"] in QApplication.instance().styleSheet()
    win.apply_setting("appearance.theme", "dark")
    pump()


def test_reduce_motion_does_not_silence_the_audience(win):
    """Reported: text popped in during real use. Cause: 'Reduce motion' (operator setting) also switched
    off every audience animation. The audience now follows only its own 'New sentences appear' option."""
    win.apply_setting("appearance.reduce_motion", True)
    v = win.preview_view
    ev = make_event(0, "Anna", A, "Neuer Satz.", 1.0, None)
    win.backend.transcript.emit(ev)
    pump()
    e = win.audience_model.passages[-1]
    win.audience_model.seen[e.id] = win.audience_model.settled_at[e.id] = __import__("time").monotonic()
    import time as _t
    assert v._progress(e, _t.monotonic()) < 1.0                 # still fading / rising in
    win.apply_setting("display.style", "still")
    assert v._progress(e, _t.monotonic()) == 1.0                # the audience's own switch turns it off
    win.apply_setting("display.style", "rolling")
    win.apply_setting("appearance.reduce_motion", False)


def test_old_settings_migrate():
    s = config.Settings.from_dict({"appearance": {"theme": "system", "accent": "red"},
                                   "display": {"speaker_style": "color_name"}})
    assert s.appearance.theme == "dark" and s.display.speaker_style == "color"
    s = config.Settings.from_dict({"appearance": {"theme": "light", "accent": "blue"}})
    assert (s.appearance.theme, s.appearance.custom_base, s.appearance.accent) == ("custom", "light", "blue")
    for old, style in (({"appear": "words"}, "stream"), ({"appear": "instant"}, "still"),
                       ({"overflow": "lines"}, "still"), ({"appear": "fade", "overflow": "page"}, "rolling")):
        assert config.Settings.from_dict({"display": dict(old)}).display.style == style


def test_speaker_colour_shows_with_one_speaker_talking(win):
    """Reported: changing a speaker's colour had no visible effect (text stayed white until a second speaker
    had spoken, and always in Passages)."""
    v = win.preview_view
    win.backend.transcript.emit(make_event(0, "Anna", A, "Nur Anna spricht.", 1.0, None))
    pump()
    for layout in ("flow", "shared"):
        win.apply_setting("display.layout", layout)
        win.apply_setting("speakers.0.color", "pink")
        assert v._text_color(0).name().upper() == tokens.SPEAKER_PRESETS["pink"][0]
        win.apply_setting("speakers.0.color", "#12AB34")
        assert v._text_color(0).name().upper() == "#12AB34"
        v.grab()


def test_flow_paragraph_breaks_are_stable_when_old_text_scrolls_out(win):
    """Reported jumps: dropping the oldest sentence used to regroup every paragraph (all text re-wrapped)."""
    v = win.preview_view
    win.settings.display.paragraphs = "pause_or_length"
    evs = [make_event(i % 2, "Anna", A, f"Satz {i} mit etwas mehr Text, damit es zählt.", i * 2.0, None)
           for i in range(30)]
    full = [[e.id for e, _ in p] for p in v._flow_paragraphs(evs)]
    later = [[e.id for e, _ in p] for p in v._flow_paragraphs(evs[5:])]
    # the paragraphs after the trimmed part are identical
    assert later[-3:] == full[-3:]


def test_size_and_light_sliders_do_not_rebuild_the_theme(win):
    """Measured cause of the slider lag: every tick regenerated the whole style sheet."""
    emitted = []
    theme().changed.connect(lambda: emitted.append(1))
    sheet = QApplication.instance().styleSheet()
    t0 = time.perf_counter()
    for px in range(32, 97):
        win.apply_setting("appearance.caption_px", px)
    for g in range(0, 101, 2):
        win.apply_setting("appearance.glow", g)
    for px in range(16, 29):
        win.apply_setting("appearance.transcript_px", px)
    ms = (time.perf_counter() - t0) * 1000 / (65 + 51 + 13)
    print(f"\nslider tick: {ms:.2f} ms")
    assert not emitted and QApplication.instance().styleSheet() == sheet and ms < 5


def test_wheel_never_changes_a_value(win):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent
    win.select_tab(1)
    panel = win.audience_panel
    box, sl = panel.layout_, panel.cpx.slider
    for w in (box, sl):
        w.setFocus()                                    # even a focused control ignores the wheel
        before = w.currentIndex() if w is box else w.value()
        for delta in (-120, 120, -120):
            ev = QWheelEvent(QPointF(5, 5), QPointF(w.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, delta),
                             Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                             False)
            QApplication.sendEvent(w, ev)
        assert (w.currentIndex() if w is box else w.value()) == before


def test_audience_window_follows_orientation(win):
    win.apply_setting("display.orientation", "portrait")
    win.toggle_audience()
    QTest.qWaitForWindowExposed(win.audience_window)
    aw = win.audience_window
    assert aw.height() > aw.width()
    win.apply_setting("display.orientation", "landscape")
    pump()
    assert aw.width() > aw.height()
    win.apply_setting("display.orientation", "portrait")
    pump()
    assert aw.height() > aw.width()


def test_recency_dims_older_text_smoothly():
    from src.gui.views.audience import RECENCY, AudienceView
    assert AudienceView._dim(0, 0.0) == 1.0 and AudienceView._dim(1, 1.0) == RECENCY[1]
    assert AudienceView._dim(1, 0.0) == 1.0                    # the previous newest starts at full brightness
    assert RECENCY[2] < AudienceView._dim(2, 0.5) < RECENCY[1]
    assert AudienceView._dim(30, 1.0) == RECENCY[-1] >= 0.3    # old text steps far back, still visible
    assert RECENCY[1] <= 0.6                                   # the newest clearly stands out (reported)


@pytest.mark.parametrize("layout", ["flow", "shared", "side_by_side"])
def test_audience_text_is_cached_while_the_light_moves(win, layout):
    win.apply_setting("display.layout", layout)
    win.apply_setting("appearance.glow_motion", True)
    for i in range(6):
        win.backend.transcript.emit(make_event(i % 2, "Anna" if i % 2 == 0 else "Ben", A, f"Satz {i}.", i * 2.0,
                                               None))
    v = win.preview_view
    pump(1200)                       # arrivals finished
    v.grab()
    key = v._cache_key
    assert key is not None
    calls = []
    orig = v._paint_content
    v._paint_content = lambda p: (calls.append(1), orig(p))
    for _ in range(5):               # light ticks: background only
        v._glow_tick()
        v.grab()
    v._paint_content = orig
    assert not calls and v._cache_key == key


def test_clear_display_keeps_transcript(win):
    win.backend.transcript.emit(make_event(0, "Anna", A, "Bleibt im Protokoll.", 1.0, None))
    pump()
    win.clear_btn.click()
    pump()
    assert win.audience_model.passages == [] and win.canvas.view.model().rowCount() == 1


def test_translation_off_is_single_column(win):
    win.apply_setting("language.target_language", None)
    pump()
    assert not win.canvas.view.bilingual


def test_event_batching_coalesces_provisional(win):
    applied = []
    orig = win.canvas.on_event
    win.canvas.on_event = lambda ev: (applied.append(ev), orig(ev))
    for n in range(1, 301):
        win.backend.transcript.emit(make_event(0, "Anna", A, " ".join(["wort"] * (n % 20 + 1)), 1.0, None,
                                               "provisional"))
    pump(120)
    assert len(applied) <= 5


def test_jump_to_live(win):
    for i in range(60):
        win.backend.transcript.emit(make_event(0, "Anna", A, f"Satz Nummer {i} mit etwas Text.", i * 3.0, None))
    pump(150)
    view = win.canvas.view
    sb = view.verticalScrollBar()
    assert sb.value() == sb.maximum()
    sb.setValue(0)
    pump()
    assert view.jump.isVisible() and not view.follow
    QTest.mouseClick(view.jump, Qt.MouseButton.LeftButton)
    pump()
    assert view.follow and sb.value() == sb.maximum()


def test_live_theme_and_accent_switch(win):
    win.apply_setting("appearance.theme", "light")
    pump()
    assert theme().resolved == "light" and tokens.LIGHT["bg"] in QApplication.instance().styleSheet()
    win.apply_setting("appearance.theme", "custom")
    win.apply_setting("appearance.custom_base", "light")
    win.apply_setting("appearance.accent", "blue")
    pump()
    assert theme().hex("accent") == tokens.ACCENTS["blue"][3]
    win.apply_setting("appearance.theme", "dark")
    win.apply_setting("appearance.accent", "red")
    win.apply_setting("appearance.custom_base", "dark")
    pump()
    assert theme().resolved == "dark" and theme().hex("accent") == tokens.DARK["accent"]


def test_text_scaling_reflows(win):
    win.backend.transcript.emit(make_event(0, "Anna", A, SCRIPT[1][1][A] if A in SCRIPT[1][1] else "x " * 30, 1.0, None))
    pump()
    view = win.canvas.view
    h19 = view.sizeHintForIndex(view.model().index(0)).height()
    win.apply_setting("appearance.transcript_px", 28)
    pump()
    assert view.sizeHintForIndex(view.model().index(0)).height() > h19
    win.apply_setting("appearance.transcript_px", 19)


def test_gui_stall_during_simulated_session(win):
    win.max_stall_ms = 0.0
    win.backend.start()
    t0 = time.time()
    while time.time() - t0 < 6:
        QTest.qWait(50)
    win.backend.stop()
    rows = win.canvas.view.model().rowCount()
    print(f"\nGUI max stall: {win.max_stall_ms:.1f} ms over 6 s, {rows} segments")
    assert rows >= 3 and win.max_stall_ms < 100


def test_auto_detect_language_per_speaker(win):
    """Speaker language 'Auto-detect': German or English per sentence, translated into the other."""
    card = win.input_panel.cards[0]
    assert card.lang.findData(config.LANG_AUTO) == 1
    win.apply_setting("speakers.0.language", config.LANG_AUTO)
    pump()
    note = card.resolved.text()
    assert "Auto-detect" in note and "⇄" in note
    assert win.settings.speaker_target(0) == config.TARGET_AUTO
    assert win._speaker_resolved(0).startswith("Auto-detect")          # phone panel text
    win.apply_setting("speakers.0.language", "")
