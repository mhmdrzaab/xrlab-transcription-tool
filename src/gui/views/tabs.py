"""The four settings panels of the right-hand column, grouped by what they affect:
Speakers (languages + inputs) · Audience (everything on the audience screen) · Appearance (the theme of the
whole app) · Session (files, phone control, engines, diagnostics).

Panels edit the shared config.Settings via `win.apply_setting(path, value)` and trigger commands via
`win.command(name)`. They never talk to the engine directly.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget)

import config
from src import languages
from src.gui.backend import source_label
from src.gui.theme.manager import theme
from src.gui.widgets.controls import IconButton, VUMeter
from src.gui.widgets.panel import (AccentSwatches, PanelHeader, Section, Segmented, SpeakerColors, StatusRule, Switch,
                                   field, help_text, label, switch_row)

LANGS = lambda: [(l.code, l.native_name) for l in languages.all_languages()]


def combo(items, value, name: str) -> QComboBox:
    b = QComboBox()
    b.setAccessibleName(name)
    b.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    b.setMinimumContentsLength(8)
    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    for data, text in items:
        b.addItem(text, data)
    i = b.findData(value)
    b.setCurrentIndex(max(0, i))
    b.setToolTip(b.currentText())
    b.currentTextChanged.connect(b.setToolTip)
    return b


def slider(lo, hi, val, name, unit="px"):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setValue(val)
    s.setAccessibleName(name)
    lab = QLabel(f"{val} {unit}".strip())
    lab.setProperty("role", "mono")
    lab.setFixedWidth(56)
    s.valueChanged.connect(lambda x: lab.setText(f"{x} {unit}".strip()))
    h.addWidget(s, 1)
    h.addWidget(lab)
    w.slider = s
    return w


def qr_pixmap(text: str, size: int):
    """QR code as a crisp black-on-white pixmap (white quiet zone, so phones read it on dark UIs)."""
    import qrcode
    from PySide6.QtGui import QColor, QPainter, QPixmap
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(text)
    q.make(fit=True)
    m = q.get_matrix()
    n = len(m)
    cell = max(2, size // n)
    pm = QPixmap(n * cell, n * cell)
    pm.fill(QColor("white"))
    p = QPainter(pm)
    for y, row in enumerate(m):
        for x, on in enumerate(row):
            if on:
                p.fillRect(x * cell, y * cell, cell, cell, QColor("black"))
    p.end()
    return pm


class Panel(QScrollArea):
    """Independently scrolling settings column."""

    def __init__(self, win, icon, title, chip, desc):
        super().__init__()
        self.win = win
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("PanelBody")
        self.v = QVBoxLayout(body)
        self.v.setContentsMargins(24, 20, 20, 32)
        self.v.setSpacing(4)
        self.header = PanelHeader(icon, title, chip, desc)
        self.v.addWidget(self.header)
        self.setWidget(body)
        self.sections: dict[str, Section] = {}

    def section(self, key: str, title: str, open_: bool = False) -> Section:
        remembered = self.win.settings.ui.get("sections", {}).get(key)
        s = Section(title, open_ if remembered is None else remembered)
        s.toggled.connect(lambda on, k=key: self.win.settings.ui.setdefault("sections", {}).__setitem__(k, on))
        self.sections[key] = s
        self.v.addWidget(s)
        return s

    def finish(self, footer: str = "Local speech recognition and translation"):
        self.v.addSpacing(10)
        self.v.addWidget(help_text(footer))
        self.v.addStretch(1)


# ---------------------------------------------------------------------------
class SpeakerCard(QWidget):
    removed = Signal(int)

    def __init__(self, win, index: int):
        super().__init__()
        self.win = win
        self.i = index
        self.setObjectName("SpeakerCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sp = win.settings.speakers[index]
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 10, 12)
        v.setSpacing(8)
        top = QHBoxLayout()
        self.dot = QLabel("●")
        theme().changed.connect(self._recolor)
        top.addWidget(self.dot)
        self.name = QLineEdit(sp.name)
        self.name.setAccessibleName(f"Speaker {index + 1} name")
        self.name.editingFinished.connect(lambda: win.apply_setting(f"speakers.{self.i}.name",
                                                                    self.name.text().strip() or f"Speaker {self.i + 1}"))
        top.addWidget(self.name, 1)
        self.rm = IconButton("x", f"Remove speaker {index + 1}")
        self.rm.clicked.connect(lambda: self.removed.emit(self.i))
        top.addWidget(self.rm)
        v.addLayout(top)
        self.colors = SpeakerColors(index, sp.color)
        self.colors.changed.connect(lambda c: win.apply_setting(f"speakers.{self.i}.color", c))
        v.addWidget(field("Text colour", self.colors))
        self.color_warn = label("", "warning", wrap=True)
        self.color_warn.hide()
        v.addWidget(self.color_warn)
        self.source = QComboBox()
        self.source.setAccessibleName(f"Speaker {index + 1} source")
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(10)
        self.source.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.source.currentIndexChanged.connect(self._source_changed)
        v.addWidget(field("Source", self.source))
        self.channel = QComboBox()
        self.channel.setAccessibleName(f"Speaker {index + 1} channel")
        self.channel.currentIndexChanged.connect(
            lambda: self.channel.isEnabled() and win.apply_setting(f"speakers.{self.i}.channel", self.channel.currentData()))
        self.channel_field = field("Channel", self.channel)
        v.addWidget(self.channel_field)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.lang = combo([("", "Default"), (config.LANG_AUTO, "Auto-detect")] + LANGS(), sp.language,
                          f"Speaker {index + 1} language")
        self.lang.setItemData(0, "The spoken language set above", Qt.ItemDataRole.ToolTipRole)
        self.lang.setItemData(1, "German or English, detected for every sentence; translated into the other",
                              Qt.ItemDataRole.ToolTipRole)
        self.lang.currentIndexChanged.connect(lambda: win.apply_setting(f"speakers.{self.i}.language", self.lang.currentData()))
        self.target = combo([(config.TARGET_AUTO, "Auto"), (None, "Off")] + LANGS(), sp.target,
                            f"Speaker {index + 1} translation")
        self.target.currentIndexChanged.connect(lambda: win.apply_setting(f"speakers.{self.i}.target", self.target.currentData()))
        row.addWidget(field("Speaks", self.lang), 1)
        row.addWidget(field("Translate to", self.target), 1)
        v.addLayout(row)
        self.meter = VUMeter()
        self.quieted = label("", "help")          # live: 'Quieted' while mic separation holds this mic
        self.quieted.setMinimumHeight(16)
        self.meter.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        v.addWidget(self.meter)
        v.addWidget(self.quieted)
        self.resolved = help_text("")
        v.addWidget(self.resolved)
        self.populate()
        self._recolor()

    def _recolor(self):
        from src.gui.theme.tokens import contrast
        col = theme().speaker(self.i).name()
        self.dot.setStyleSheet(f"color: {col}; font-size: 14px;")
        r = contrast(col, theme().hex("bg"))
        self.color_warn.setVisible(r < 4.5)
        self.color_warn.setText(f"This colour is hard to read on the current background ({r:.1f}:1, "
                                "4.5:1 recommended).")

    def populate(self):
        sp = self.win.settings.speakers[self.i]
        b = self.source
        b.blockSignals(True)
        b.clear()
        devs = self.win.devices
        for d in devs:
            b.addItem(f"{d['name']}  ({d['channels']} ch)", ("mic", d["name"]))
        if not any(sp.source == "mic" and sp.device == d["name"] for d in devs):
            b.addItem("System default microphone" if sp.device is None else f"{sp.device} (not connected)",
                      ("mic", sp.device))
        b.insertSeparator(b.count())
        b.addItem("System audio (everything except this app)", ("system", None))
        progs = self.win.programs
        if progs:
            b.insertSeparator(b.count())
        for pr in progs:
            title = pr["title"] if len(pr["title"]) < 48 else pr["title"][:46] + "…"
            b.addItem(f"{pr['exe']} · {title}", ("app", pr["exe"]))
        if sp.source == "app" and not any(pr["exe"].lower() == (sp.app_exe or "").lower() for pr in progs):
            b.addItem(f"{sp.app_exe} (not running)", ("app", sp.app_exe))
        key = (sp.source, sp.device if sp.source == "mic" else (sp.app_exe if sp.source == "app" else None))
        idx = next((i for i in range(b.count()) if b.itemData(i) == key), 0)
        b.setCurrentIndex(idx)
        b.setToolTip(b.currentText())
        b.blockSignals(False)
        self._fill_channels()
        self.update_resolved()
        self.rm.setEnabled(len(self.win.settings.speakers) > 1)

    def _fill_channels(self):
        sp = self.win.settings.speakers[self.i]
        n = next((d["channels"] for d in self.win.devices if d["name"] == sp.device), None)
        if sp.device is None and self.win.devices:
            n = next((d["channels"] for d in self.win.devices if d.get("default")), self.win.devices[0]["channels"])
        self.channel.blockSignals(True)
        self.channel.clear()
        self.channel.addItem("All channels (mixed)", None)
        for c in range(n or 2):
            self.channel.addItem(f"Channel {c + 1}", c)
        if sp.channel is not None and self.channel.findData(sp.channel) < 0:
            self.channel.addItem(f"Channel {sp.channel + 1} (not available)", sp.channel)
        self.channel.setCurrentIndex(max(0, self.channel.findData(sp.channel)))
        self.channel.blockSignals(False)
        self.channel_field.setVisible(sp.source == "mic")

    def _source_changed(self):
        data = self.source.currentData()
        if not data:
            return
        kind, ident = data
        w = self.win
        w.apply_setting(f"speakers.{self.i}.source", kind)
        if kind == "mic":
            w.apply_setting(f"speakers.{self.i}.device", ident)
        elif kind == "app":
            w.apply_setting(f"speakers.{self.i}.app_exe", ident)
            pr = next((p for p in w.programs if p["exe"] == ident), None)
            if pr:
                w.settings.speakers[self.i].app_title = pr["title"]
        self._fill_channels()
        self.update_resolved()

    def update_resolved(self):
        s = self.win.settings
        sp = s.speakers[self.i]
        from src.gui.backend import language_note
        note = f"{source_label(sp)} · {language_note(s, self.i)}"
        if sp.source == "app":
            note += ". Captures this program and its child processes (for a browser: all of its tabs)."
        self.resolved.setText(note)

    def set_editable(self, on: bool):
        for w in (self.source, self.channel, self.rm):
            w.setEnabled(on and (w is not self.rm or len(self.win.settings.speakers) > 1))


OTHER_FONT = "__other__"


def font_combo(value: str, default_label: str, name: str) -> QComboBox:
    t = theme()
    items = [("", default_label)]
    for fam in ("IBM Plex Mono", "JetBrains Mono"):
        if fam in t.bundled_families:
            items.append((fam, fam))
    items += [(f, f"{f} (custom)") for f in t.custom_families]
    if value and value not in [v for v, _ in items]:
        items.append((value, value))
    items.append((OTHER_FONT, "Other installed font…"))
    return combo(items, value, name)


def font_chosen(parent, box: QComboBox, path: str):
    v = box.currentData()
    if v == OTHER_FONT:
        from PySide6.QtWidgets import QFontDialog
        ok, font = QFontDialog.getFont(theme().font(), parent, "Choose a font")
        box.blockSignals(True)
        if not ok:
            box.setCurrentIndex(0)
            v = ""
        else:
            v = font.family()
            box.insertItem(box.count() - 1, v, v)
            box.setCurrentIndex(box.count() - 2)
        box.blockSignals(False)
    parent.win.apply_setting(path, v)


def set_slider(w, value, unit="px"):
    """Update a slider() from outside without emitting (remote control, migration)."""
    w.slider.blockSignals(True)
    w.slider.setValue(value)
    w.slider.blockSignals(False)
    w.findChild(QLabel).setText(f"{w.slider.value()} {unit}".strip())


# ---------------------------------------------------------------------------
class SpeakersPanel(Panel):
    """Tab 1. Who speaks, through which input, in which language - languages and speakers in one place."""

    def __init__(self, win):
        super().__init__(win, "user", "Speakers", "Before start",
                         "Set the conversation languages, then give each speaker an input.")
        s = win.settings
        sec = self.section("speakers.languages", "Conversation languages", True)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.src = combo(LANGS(), s.language.source_language, "Spoken language")
        self.src.currentIndexChanged.connect(lambda: win.apply_setting("language.source_language",
                                                                       self.src.currentData()))
        self.tgt = combo([], None, "Translate to")
        self.tgt.currentIndexChanged.connect(lambda: win.apply_setting("language.target_language",
                                                                       self.tgt.currentData()))
        self.swap = QPushButton("⇄")
        self.swap.setProperty("kind", "outline")
        self.swap.setFixedWidth(40)
        self.swap.setAccessibleName("Swap languages")
        self.swap.setToolTip("Swap the two languages  (Ctrl+Shift+L)")
        self.swap.clicked.connect(lambda: win.command("swap"))
        for b in (self.src, self.tgt):               # two per row: must fit the column without scrolling
            b.setMinimumContentsLength(4)
            b.setMinimumWidth(0)
        self.swap.setFixedHeight(self.src.sizeHint().height())
        row.addWidget(field("Spoken", self.src), 1)
        row.addWidget(self.swap, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(field("Translated to", self.tgt), 1)
        sec.add_layout(row)
        sec.add(help_text("Every speaker follows this pair unless you change it on their card. Someone speaking the "
                          "second language is translated back into the first (interpreter mode)."))
        sec = self.section("speakers.list", "Speakers and inputs", True)
        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(10)
        sec.add_layout(self.cards_box)
        row = QHBoxLayout()
        self.add_btn = QPushButton("+  Add speaker")
        self.add_btn.setProperty("kind", "outline")
        self.add_btn.clicked.connect(lambda: win.command("add_speaker"))
        self.test_btn = QPushButton("Test inputs")
        self.test_btn.setProperty("kind", "outline")
        self.test_btn.setCheckable(True)
        self.test_btn.setToolTip("Levels only: no transcription, nothing is saved. Speak into one microphone at a "
                                 "time to see which card moves.")
        self.test_btn.toggled.connect(lambda on: win.command("test_on" if on else "test_off"))
        self.refresh = QPushButton("Refresh")
        self.refresh.setProperty("kind", "link")
        self.refresh.setToolTip("Look for new microphones and programs")
        self.refresh.clicked.connect(lambda: win.command("refresh_inputs"))
        row.addWidget(self.add_btn)
        row.addWidget(self.test_btn)
        row.addWidget(self.refresh)
        row.addStretch(1)
        sec.add_layout(row)
        sec.add(help_text("A multi-channel receiver (e.g. DJI Mic 3) appears as one device with several channels: "
                          "give each transmitter its own speaker and channel. A program source captures that "
                          "program only (a browser: all of its tabs)."))
        sec = self.section("speakers.crosstalk", "Mic separation", True)
        self.xt = Switch(s.audio.crosstalk)
        self.xt.toggled.connect(lambda v: (win.apply_setting("audio.crosstalk", v), self._xt_state()))
        sec.add(switch_row("Separate mics that hear each other", self.xt,
                           "Clip-on mics pick up the person next to them, quieter. When one person talks, the "
                           "other mics on the same receiver are lowered, so the sentence is not written twice. "
                           "Two people talking at once both stay on. Recordings keep the original sound."))
        self.xt_strength = slider(1, 10, s.audio.crosstalk_strength, "Mic separation strength", "")
        self.xt_strength.slider.valueChanged.connect(lambda x: win.apply_setting("audio.crosstalk_strength", x))
        self.f_xt = field("Strength", self.xt_strength,
                          "Live. Raise it if a sentence still appears under two names; lower it if a quiet "
                          "speaker is cut while someone louder talks. Watch the cards: a mic that is held "
                          "down shows 'Quieted'.")
        sec.add(self.f_xt)
        self._xt_state()
        sec = self.section("speakers.amplify", "Amplify mics (sound system)", False)
        a = s.audio
        self.amp = Switch(a.amplify)
        self.amp.toggled.connect(lambda v: win.apply_setting("audio.amplify", v))
        sec.add(switch_row("Play the mics through the speakers", self.amp,
                           "Off by default. While listening or testing inputs, the mics are played live through "
                           "the output below - e.g. the headphone jack cabled to the mixer. Delay about 70 ms."))
        self.amp_out = QComboBox()
        self.amp_out.setAccessibleName("Amplification output")
        self.amp_out.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.amp_out.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.amp_out.setMinimumContentsLength(10)
        self._fill_outputs()
        self.amp_out.currentIndexChanged.connect(
            lambda: win.apply_setting("audio.amplify_device", self.amp_out.currentData()))
        sec.add(field("Output", self.amp_out))
        self.amp_vol = slider(0, 400, a.amplify_volume, "Amplification volume", "%")
        self.amp_vol.slider.setSingleStep(10)
        self.amp_vol.slider.setPageStep(25)
        self.amp_vol.slider.valueChanged.connect(lambda x: win.apply_setting("audio.amplify_volume", x))
        sec.add(field("Volume", self.amp_vol,
                      "Start low and raise it slowly: a clip-on mic close to a loudspeaker can howl (feedback). "
                      "Above 100 % the mics are boosted; a soft limiter prevents hard clipping."))
        self.amp_only = Switch(a.amplify_only_active)
        self.amp_only.toggled.connect(lambda v: win.apply_setting("audio.amplify_only_active", v))
        sec.add(switch_row("Only the person speaking", self.amp_only,
                           "Uses mic separation: the other mics stay down while someone talks. Less echo and "
                           "less feedback than opening every mic at once."))
        self.amp_status = help_text("")
        sec.add(self.amp_status)
        self.finish("Stop listening before changing inputs. Names, colours and languages can change at any time.")
        self.cards: list[SpeakerCard] = []
        self.rebuild()
        self.sync()
        self.sync_amplify()

    def sync(self):
        """Languages changed (here, by swap, or from the phone)."""
        s = self.win.settings
        self.src.blockSignals(True)
        self.src.setCurrentIndex(max(0, self.src.findData(s.language.source_language)))
        self.src.blockSignals(False)
        self.tgt.blockSignals(True)
        self.tgt.clear()
        self.tgt.addItem("Off", None)
        for code in languages.target_options(s.language.source_language):
            self.tgt.addItem(languages.get(code).native_name, code)
        self.tgt.setCurrentIndex(max(0, self.tgt.findData(s.language.target_language)))
        self.tgt.blockSignals(False)
        self.swap.setEnabled(s.language.target_language is not None)
        for c in self.cards:
            c.update_resolved()

    def _xt_state(self):
        self.f_xt.setEnabled(self.win.settings.audio.crosstalk)

    def _fill_outputs(self):
        from src.audio.monitor import output_devices
        cur = self.win.settings.audio.amplify_device
        self.amp_out.blockSignals(True)
        self.amp_out.clear()
        self.amp_out.addItem("Windows default output", None)
        try:
            outs = output_devices()
        except Exception:
            outs = []
        for o in outs:
            self.amp_out.addItem(o["name"], o["name"])
        if cur and self.amp_out.findData(cur) < 0:
            self.amp_out.addItem(f"{cur} (not connected)", cur)
        self.amp_out.setCurrentIndex(max(0, self.amp_out.findData(cur)))
        self.amp_out.setToolTip(self.amp_out.currentText())
        self.amp_out.blockSignals(False)

    def sync_amplify(self):
        """Refresh after a change (here or from the phone) and show what is happening."""
        from src.audio.monitor import MONITOR
        a = self.win.settings.audio
        for sw, v in ((self.amp, a.amplify), (self.amp_only, a.amplify_only_active)):
            sw.blockSignals(True)
            sw.setChecked(v)
            sw.blockSignals(False)
            sw.update()
        set_slider(self.amp_vol, a.amplify_volume, "%")
        for w in (self.amp_out, self.amp_vol, self.amp_only):
            w.setEnabled(a.amplify)
        if not a.amplify:
            self.amp_status.setText("")
        elif MONITOR.error:
            self.amp_status.setText(f"The output could not be opened: {MONITOR.error}")
        else:
            self.amp_status.setText(f"Ready: {a.amplify_device or 'Windows default output'}. Sound plays while "
                                    "listening or testing inputs.")

    def sync_crosstalk(self):
        """Refresh after a change from the phone."""
        a = self.win.settings.audio
        self.xt.blockSignals(True)
        self.xt.setChecked(a.crosstalk)
        self.xt.blockSignals(False)
        self.xt.update()
        set_slider(self.xt_strength, a.crosstalk_strength, "")
        self._xt_state()

    def rebuild(self):
        for c in self.cards:
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        for i in range(len(self.win.settings.speakers)):
            c = SpeakerCard(self.win, i)
            c.removed.connect(lambda idx: self.win.command(f"remove_speaker:{idx}"))
            self.cards_box.addWidget(c)
            self.cards.append(c)
        self.add_btn.setEnabled(len(self.win.settings.speakers) < config.MAX_SPEAKERS)

    def set_editable(self, on: bool):
        for c in self.cards:
            c.set_editable(on)
        self.add_btn.setEnabled(on and len(self.win.settings.speakers) < config.MAX_SPEAKERS)
        self.refresh.setEnabled(on)


# ---------------------------------------------------------------------------
FLOW_OPTIONS = (
    ("speaker_style", "Speaker changes",
     [("color", "Change colour, keep flowing"), ("color_newline", "Change colour and start a new line")],
     "The name (if shown) sits in front of the speaker's first word."),
    ("style", "Style",
     [("rolling", "Rolling paragraphs"), ("stream", "Reading-pace stream"),
      ("teleprompter", "Teleprompter scroll"), ("still", "Still (no motion)")],
     "Rolling: each sentence rises in, older lines glide up. Stream: words appear at reading pace and speed "
     "up when text is waiting. Teleprompter: the text scrolls continuously. Newest text is brightest; the "
     "rest of its paragraph stays readable, older paragraphs step back."),
    ("paragraphs", "New paragraph",
     [("pause_or_speaker", "After a pause or a speaker change"),
      ("pause_or_length", "After a pause, or when a paragraph gets long"), ("pause", "Only after a pause"),
      ("speaker", "At every speaker change"), ("never", "Never: one continuous text")],
     "Breaks always happen at the end of a sentence; long paragraphs also break."),
    ("timing", "Show a sentence",
     [("translated", "When its translation is ready (no jumps)"),
      ("immediate", "Immediately; the translation replaces it (faster, can jump)")],
     "The difference is about 0.1–0.6 s. The first option never rewrites text already on screen."),
)


class AudiencePanel(Panel):
    """Tab 2. Everything the audience sees, in the order it is set up: window, content, text, speakers,
    background, and (collapsed) the motion fine-tuning."""

    def __init__(self, win):
        super().__init__(win, "captions", "Audience", "Live",
                         "Changes apply immediately to the preview and the audience window.")
        d, a = win.settings.display, win.settings.appearance
        opts = {k: (t, items, h) for k, t, items, h in FLOW_OPTIONS}

        def option(key, add):
            title, items, help_ = opts[key]
            box = combo(items, getattr(d, key), title)
            box.currentIndexChanged.connect(lambda _=0, k=key, b=box: (
                win.apply_setting(f"display.{k}", b.currentData()), self._visible()))
            setattr(self, f"cb_{key}", box)
            f = field(title, box, help_)
            add(f)
            return f

        # window
        sec = self.section("audience.window", "Audience window", True)
        row = QHBoxLayout()
        self.open_btn = QPushButton("Open audience window")
        self.open_btn.setProperty("kind", "outline")
        self.open_btn.clicked.connect(lambda: win.command("audience_toggle"))
        self.fs_btn = QPushButton("Fullscreen  (F11)")
        self.fs_btn.setProperty("kind", "outline")
        self.fs_btn.clicked.connect(lambda: win.command("audience_fullscreen"))
        row.addWidget(self.open_btn)
        row.addWidget(self.fs_btn)
        row.addStretch(1)
        sec.add_layout(row)
        self.orient = Segmented([("portrait", "Portrait"), ("landscape", "Landscape")], d.orientation,
                                name="Orientation")
        self.orient.changed.connect(lambda v: win.apply_setting("display.orientation", v))
        sec.add(field("Orientation", self.orient,
                      "Drag the window to the projector, then press F (or F11) for fullscreen; Esc leaves it."))

        # content + text
        sec = self.section("audience.text", "Text", True)
        self.shows = combo([("translation_original", "Translation, original below"),
                            ("translation", "Translation only"), ("original", "Original only")],
                           d.shows, "Audience shows")
        self.shows.currentIndexChanged.connect(lambda: win.apply_setting("display.shows", self.shows.currentData()))
        sec.add(field("Show", self.shows,
                      "Only completed sentences reach the audience; drafts stay in your live monitor. If a "
                      "translation fails, the original is shown, never a blank line."))
        self.f_motion = option("style", sec.add)
        lo, hi = config.CAPTION_PX_RANGE
        self.cpx = slider(lo, hi, a.caption_px, "Caption text size")
        self.cpx.slider.valueChanged.connect(lambda x: win.apply_setting("appearance.caption_px", x))
        sec.add(field("Size (at full window height)", self.cpx))
        self.cap_font = font_combo(a.caption_font, "Same as interface", "Caption font")
        self.cap_font.currentIndexChanged.connect(lambda: font_chosen(self, self.cap_font, "appearance.caption_font"))
        sec.add(field("Font", self.cap_font,
                      "IBM Plex Mono and JetBrains Mono are close to the poster lettering. Your own .ttf/.otf "
                      "files in assets/fonts/custom appear here after a restart."))
        self.dtitle = QLineEdit(d.title)
        self.dtitle.setPlaceholderText(win.settings.appearance.title)
        self.dtitle.setAccessibleName("Audience title")
        self.dtitle.editingFinished.connect(lambda: win.apply_setting("display.title", self.dtitle.text().strip()))
        sec.add(field("Small title above the line", self.dtitle))

        # speakers
        sec = self.section("audience.layout", "Speakers on screen", True)
        self.layout_ = combo([("flow", "Continuous paragraph · colour per speaker"),
                              ("shared", "Passages · one block per sentence"),
                              ("side_by_side", "Side by side · one column per speaker")],
                             d.layout, "Arrange speakers")
        self.layout_.currentIndexChanged.connect(
            lambda: (win.apply_setting("display.layout", self.layout_.currentData()), self._visible()))
        sec.add(field("Layout", self.layout_,
                      "Each speaker keeps their own text colour (set it on their card in Speakers)."))
        self.names = Switch(d.speaker_names)
        self.names.toggled.connect(lambda v: win.apply_setting("display.speaker_names", v))
        sec.add(switch_row("Show speaker names", self.names,
                           "A small name at every speaker change, in every layout (when there are 2+ speakers)."))
        self.f_style = option("speaker_style", sec.add)
        self.hist = slider(1, 8, d.history, "Passages visible", "")
        self.hist.slider.valueChanged.connect(lambda x: win.apply_setting("display.history", x))
        self.f_hist = field("Passages visible", self.hist, "Older passages step back and fade out at the top.")
        sec.add(self.f_hist)

        # background
        sec = self.section("audience.background", "Background")
        self.glow = slider(0, 100, a.glow, "Background light", "%")
        self.glow.slider.valueChanged.connect(lambda x: win.apply_setting("appearance.glow", x))
        sec.add(field("Light intensity", self.glow, "0 % is plain black, the highest contrast. Colours follow "
                                                    "the theme (Appearance)."))
        self.glow_motion = Switch(a.glow_motion)
        self.glow_motion.toggled.connect(lambda v: win.apply_setting("appearance.glow_motion", v))
        sec.add(switch_row("Gentle movement", self.glow_motion,
                           "The light drifts very slowly. The text never moves with it."))

        # fine-tuning
        sec = self.section("audience.fine", "Paragraphs and timing", False)
        sec.add(help_text("The defaults suit most talks."))
        self.f_paragraphs = option("paragraphs", sec.add)
        self.f_timing = option("timing", sec.add)
        self.pause = slider(2, 20, int(d.paragraph_pause_s), "New paragraph after pause", "s")
        self.pause.slider.valueChanged.connect(lambda x: win.apply_setting("display.paragraph_pause_s", float(x)))
        self.f_pause = field("New paragraph after a pause of", self.pause)
        sec.add(self.f_pause)
        self.plen = slider(120, 800, d.paragraph_max_chars, "Paragraph length", "chars")
        self.plen.slider.setSingleStep(20)
        self.plen.slider.valueChanged.connect(lambda x: win.apply_setting("display.paragraph_max_chars", x))
        self.f_plen = field("Long paragraphs break after", self.plen,
                            "Always at the end of a sentence, never mid-sentence.")
        sec.add(self.f_plen)
        self.finish()
        self._visible()

    def _visible(self):
        """Show only the options that apply to the chosen layout."""
        d = self.win.settings.display
        flow = d.layout == "flow"
        text = d.layout in ("flow", "side_by_side")      # the text engine (styles, paragraphs)
        self.f_style.setVisible(flow)
        self.f_paragraphs.setVisible(text)
        self.f_hist.setVisible(d.layout == "shared")
        self.f_pause.setVisible(text and d.paragraphs in ("pause_or_speaker", "pause_or_length", "pause"))
        self.f_plen.setVisible(text and d.paragraphs in ("pause_or_speaker", "pause_or_length"))

    def sync(self):
        """Refresh after a change from elsewhere (phone remote)."""
        d = self.win.settings.display
        set_slider(self.cpx, self.win.settings.appearance.caption_px)
        self.orient.set_value(d.orientation)
        for box, val in ((self.shows, d.shows), (self.layout_, d.layout), (self.cb_style, d.style)):
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(val)))
            box.blockSignals(False)
        self.names.blockSignals(True)
        self.names.setChecked(d.speaker_names)
        self.names.blockSignals(False)
        self.names.update()
        self._visible()


# ---------------------------------------------------------------------------
class AppearancePanel(Panel):
    """Tab 3. The look of the whole app - control panel, audience screen and phone panel together."""

    def __init__(self, win):
        super().__init__(win, "settings", "Appearance", "Live",
                         "The theme colours this window, the audience screen and the phone panel together.")
        a = win.settings.appearance
        sec = self.section("appearance.theme", "Theme", True)
        self.theme = Segmented([("dark", "Dark"), ("light", "Light"), ("forum12", "Forum12"), ("custom", "Custom")],
                               a.theme, name="Theme")
        self.theme.changed.connect(lambda v: (win.apply_setting("appearance.theme", v), self._custom_state()))
        sec.add(self.theme)
        self.theme_note = help_text("")
        sec.add(self.theme_note)
        self.custom_box = QWidget()
        cv = QVBoxLayout(self.custom_box)
        cv.setContentsMargins(0, 4, 0, 0)
        cv.setSpacing(10)
        self.base = Segmented([("dark", "Dark base"), ("light", "Light base")], a.custom_base, name="Custom base")
        self.base.changed.connect(lambda v: win.apply_setting("appearance.custom_base", v))
        cv.addWidget(field("Background", self.base))
        self.swatches = AccentSwatches(a.accent)
        self.swatches.changed.connect(lambda v: win.apply_setting("appearance.accent", v))
        cv.addWidget(field("Accent colour", self.swatches,
                           "Buttons, the active tab, switches, the audience rule and the audience light. "
                           "“Custom…” takes any colour; text stays readable automatically."))
        sec.add(self.custom_box)
        self._custom_state()
        sec = self.section("appearance.interface", "Interface", True)
        self.ui_font = font_combo(a.ui_font, "Inter (default)", "Interface font")
        self.ui_font.currentIndexChanged.connect(lambda: font_chosen(self, self.ui_font, "appearance.ui_font"))
        sec.add(field("Font", self.ui_font))
        self.tpx = slider(16, 28, a.transcript_px, "Transcript text size")
        self.tpx.slider.valueChanged.connect(lambda x: win.apply_setting("appearance.transcript_px", x))
        sec.add(field("Transcript text size", self.tpx, "Your transcript only. The audience text size is in the "
                                                        "Audience tab."))
        self.lowc = Switch(a.low_conf_underline)
        self.lowc.toggled.connect(lambda v: win.apply_setting("appearance.low_conf_underline", v))
        sec.add(switch_row("Underline uncertain words", self.lowc, "Dotted underline where the model was unsure. "
                                                                    "Your transcript only."))
        self.reduce = Switch(a.reduce_motion)
        self.reduce.toggled.connect(lambda v: win.apply_setting("appearance.reduce_motion", v))
        sec.add(switch_row("Reduce motion", self.reduce,
                           "This window only: no pulses, shimmer or panel animations. The audience screen has its "
                           "own motion settings (Audience → Motion and paragraphs)."))
        sec = self.section("appearance.brand", "Name")
        self.brand = QLineEdit(a.brand)
        self.brand.setAccessibleName("Brand")
        self.brand.editingFinished.connect(lambda: win.apply_setting("appearance.brand", self.brand.text().strip()))
        sec.add(field("Wordmark", self.brand))
        self.title = QLineEdit(a.title)
        self.title.setAccessibleName("App title")
        self.title.editingFinished.connect(lambda: win.apply_setting("appearance.title", self.title.text().strip()))
        sec.add(field("Title", self.title))
        self.finish()

    NOTES = {"dark": "Black canvas with a red accent: the highest contrast for projection.",
             "light": "Light canvas with a red accent, for bright rooms.",
             "forum12": "The poster palette: violet-black surfaces, magenta accent, blue-violet light.",
             "custom": "Your own accent colour on a dark or light base."}

    def sync(self):
        """Refresh after a change from elsewhere (phone remote)."""
        self.theme.set_value(self.win.settings.appearance.theme)
        self._custom_state()

    def _custom_state(self):
        th = self.win.settings.appearance.theme
        self.custom_box.setVisible(th == "custom")
        self.theme_note.setText(self.NOTES.get(th, ""))


# ---------------------------------------------------------------------------
class SessionPanel(Panel):
    """Tab 4. Files, phone control, engines and diagnostics: set once, rarely touched during a talk."""
    # measured by tools/mt_bench.py on this project's 30-sentence set (docs/eval/*_mt_bench.json)
    MEASURED = {"opus-mt": "best measured quality here (chrF 77.6 de→en, 77.9 en→de) and fastest (~40 ms)",
                "nllb": "chrF 76.1 de→en, 74.9 en→de, ~130 ms, 1.2 GB VRAM; better with numbers"}

    def __init__(self, win):
        super().__init__(win, "activity", "Session", "Files & tools",
                         "Where sessions are saved, phone control, engines and diagnostics.")
        s = win.settings
        sec = self.section("session.files", "Recording & files", True)
        self.title_edit = QLineEdit(s.session_title)
        self.title_edit.setPlaceholderText("e.g. Forum12 Tag 1 – Fredrik Hellberg")
        self.title_edit.setAccessibleName("Session title")
        self.title_edit.editingFinished.connect(lambda: win.apply_setting("session_title",
                                                                          self.title_edit.text().strip()))
        sec.add(field("Session title", self.title_edit,
                      "Optional. Becomes part of the folder name: 2026-11-27_0915_Forum12-Tag-1 …"))
        self.new_btn = QPushButton("New session")
        self.new_btn.setProperty("kind", "outline")
        self.new_btn.setToolTip("Empty transcript and audience screen, ready for the next talk under the title "
                                "above. The folder is created when you start listening. Also on the phone panel.")
        self.new_btn.clicked.connect(lambda: win.new_session(self.title_edit.text()))
        row = QHBoxLayout()
        row.addWidget(self.new_btn)
        row.addStretch(1)
        sec.add_layout(row)
        self.raw = Switch(s.audio.save_raw_audio)
        self.raw.toggled.connect(lambda v: win.apply_setting("audio.save_raw_audio", v))
        sec.add(switch_row("Record audio", self.raw,
                           "One WAV per speaker (native rate, 24-bit), saved continuously; a crash loses at most "
                           "~2 s. About 500 MB per hour per speaker."))
        self.folder = help_text(str(s.sessions_path))
        sec.add(field("Saved in", self.folder,
                      "Each session folder has transcript/, audio/, data/ and a README.txt explaining every file."))
        b = QPushButton("Open session folder")
        b.setProperty("kind", "outline")
        b.clicked.connect(lambda: win.command("open_folder"))
        row = QHBoxLayout()
        row.addWidget(b)
        row.addStretch(1)
        sec.add_layout(row)

        sec = self.section("session.remote", "Phone / tablet control")
        self.remote = Switch(s.remote_enabled)
        self.remote.toggled.connect(lambda v: win.apply_setting("remote_enabled", v))
        sec.add(switch_row("Allow control from this network", self.remote,
                           "Off by default. Same Wi-Fi only; only devices with the key (in the link and QR code) "
                           "can connect. Nothing goes to the internet."))
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignLeft)
        sec.add(self.qr)
        self.remote_url = help_text("")
        sec.add(self.remote_url)
        row = QHBoxLayout()
        self.new_key = QPushButton("New key (disconnects old links)")
        self.new_key.setProperty("kind", "link")
        self.new_key.clicked.connect(lambda: win.command("remote_new_key"))
        row.addWidget(self.new_key)
        row.addStretch(1)
        sec.add_layout(row)
        self.remote_note = help_text("The first time, Windows may ask whether Python may accept connections: "
                                     "allow it for Private networks only.")
        sec.add(self.remote_note)
        self.show_remote([], None)

        sec = self.section("session.translation", "Translation engine")
        self.boxes = {}
        for src, tgt in languages.installed_pairs():
            key = f"{src}>{tgt}"
            engines = {m.engine for m in languages.engines_for_pair(src, tgt)}
            items = [(e, {"opus-mt": "Opus-MT (default)", "nllb": "NLLB-200 600M"}.get(e, e))
                     for e in ("opus-mt", "nllb") if e in engines]
            box = combo(items, s.language.translation_engine.get(key, "opus-mt"),
                        f"Engine {languages.get(src).native_name} to {languages.get(tgt).native_name}")
            box.currentIndexChanged.connect(lambda _=0, k=key, b=box: (
                win.apply_setting(f"language.translation_engine.{k}", b.currentData()), self._status()))
            self.boxes[key] = box
            sec.add(field(f"{languages.get(src).native_name} → {languages.get(tgt).native_name}", box))
        self.rule = StatusRule("")
        sec.add(self.rule)
        sec.add(help_text("Applies when you next start listening. Everything runs on this computer. If a "
                          "translation fails, the audience keeps seeing the original."))

        sec = self.section("session.recognition", "Recognition and voice detection")
        sec.add(help_text("Live: large-v3-turbo · Accurate: large-v3 · GPU float16. Room noise is measured for "
                          "two seconds at every start; the values below rarely need changing."))
        b = QPushButton("Measure room noise again")
        b.setProperty("kind", "outline")
        b.clicked.connect(lambda: win.command("recalibrate"))
        row = QHBoxLayout()
        row.addWidget(b)
        row.addStretch(1)
        sec.add_layout(row)
        v = s.vad
        for key, lab, lo, hi, step, val in (
                ("speech_threshold", "Speech threshold", 0.05, 0.95, 0.05, v.speech_threshold),
                ("end_silence_ms", "End of sentence after silence (ms)", 200, 3000, 50, v.end_silence_ms),
                ("max_utterance_s", "Longest chunk (s)", 2.0, 30.0, 0.5, v.max_utterance_s)):
            box = QDoubleSpinBox() if isinstance(val, float) else QSpinBox()
            box.setRange(lo, hi)
            box.setSingleStep(step)
            box.setValue(val)
            box.setAccessibleName(lab)
            box.valueChanged.connect(lambda x, k=key: win.apply_setting(f"vad.{k}", x))
            sec.add(field(lab, box))
        self.glossary = QLineEdit(s.language.glossary.get(s.language.source_language, ""))
        self.glossary.setPlaceholderText("Empty (recommended)")
        self.glossary.setAccessibleName("Glossary")
        self.glossary.editingFinished.connect(lambda: win.apply_setting(
            f"language.glossary.{win.settings.language.source_language}", self.glossary.text().strip()))
        sec.add(field("Glossary", self.glossary,
                      "Biasing toward words can make the model invent them on silence. Stored, but not used for "
                      "decoding until a test shows it helps."))

        sec = self.section("session.diagnostics", "Diagnostics")
        row = QHBoxLayout()
        for text, cmd in (("Run diagnostic", "run_diagnostic"), ("Rejected segments", "show_rejected")):
            bb = QPushButton(text)
            bb.setProperty("kind", "outline")
            bb.clicked.connect(lambda _=False, c=cmd: win.command(c))
            row.addWidget(bb)
        row.addStretch(1)
        sec.add_layout(row)
        self.counters = help_text("Overflows 0 · Rejected 0")
        sec.add(self.counters)
        self.finish()
        self._status()

    def show_remote(self, urls: list[str], error: str | None):
        on = bool(urls)
        for w in (self.qr, self.remote_url, self.new_key, self.remote_note):
            w.setVisible(on or (w is self.remote_url and bool(error)))
        if error:
            self.remote_url.setText(f"Remote control could not start: {error}")
            return
        if not on:
            return
        self.remote_url.setText("Open on the phone (same Wi-Fi):\n" + "\n".join(urls))
        self.qr.setPixmap(qr_pixmap(urls[0], 168))

    def _status(self):
        chosen = {b.currentData() for b in self.boxes.values()}
        if chosen == {"opus-mt"}:
            self.rule.set_text("Opus-MT: " + self.MEASURED["opus-mt"] + ".")
        elif chosen == {"nllb"}:
            self.rule.set_text("NLLB-200: " + self.MEASURED["nllb"] + ".")
        else:
            self.rule.set_text("Mixed engines selected per direction.")
