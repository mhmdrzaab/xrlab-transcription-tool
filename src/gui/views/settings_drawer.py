"""Settings: right-side slide-over drawer (420 px, not a modal window). Advanced items collapsed by default.

The drawer only edits a `config.Settings` object and emits `changed(path, value)`; the main window applies.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QVBoxLayout,
                               QWidget)

from src import languages
from src.gui.theme.manager import theme
from src.gui.theme.tokens import DRAWER_W, MOTION
from src.gui.widgets.controls import IconButton, VUMeter


def _caption(text: str) -> QLabel:
    l = QLabel(text.upper())
    l.setProperty("role", "caption")
    return l


def _muted(text: str, wrap: bool = True) -> QLabel:
    l = QLabel(text)
    l.setProperty("role", "muted")
    l.setWordWrap(wrap)
    return l


def _divider() -> QFrame:
    f = QFrame()
    f.setObjectName("Divider")
    return f


class Scrim(QWidget):
    clicked = Signal()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), theme().c("scrim"))

    def mousePressEvent(self, e):
        self.clicked.emit()


class SettingsDrawer(QWidget):
    changed = Signal(str, object)          # dotted settings path, new value
    action = Signal(str)                   # recalibrate | open_folder | run_diagnostic | show_rejected | test_mic1/2
    closed = Signal()

    def __init__(self, parent, settings, devices: list[str], installed_pairs: list[tuple[str, str]]):
        super().__init__(parent)
        self.setObjectName("Drawer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.settings = settings
        self.devices = devices
        self.pairs = installed_pairs
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(24, 16, 16, 12)
        title = QLabel("Settings")
        title.setProperty("role", "title")
        hl.addWidget(title)
        hl.addStretch(1)
        self.close_btn = IconButton("x", "Close settings  (Esc)")
        self.close_btn.clicked.connect(self.close_drawer)
        hl.addWidget(self.close_btn)
        outer.addWidget(head)
        outer.addWidget(_divider())
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("DrawerBody")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(24, 16, 24, 32)
        self.body.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self._build()
        # long device names must not widen the drawer: combo boxes shrink and elide; full text in the dropdown
        for box in body.findChildren(QComboBox):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            box.view().setTextElideMode(Qt.TextElideMode.ElideNone)
            box.currentTextChanged.connect(lambda txt, b=box: b.setToolTip(txt))
            box.setToolTip(box.currentText())
        self.anim = QPropertyAnimation(self, b"geometry", self)
        self.anim.setDuration(MOTION["drawer_ms"])
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.scrim = Scrim(parent)
        self.scrim.clicked.connect(self.close_drawer)
        self.scrim.hide()
        self.hide()

    # ------------------------------------------------------------------ build
    def _section(self, name: str):
        if self.body.count():
            self.body.addSpacing(10)
            self.body.addWidget(_divider())
            self.body.addSpacing(6)
        self.body.addWidget(_caption(name))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.body.addLayout(form)
        return form

    def _label(self, text):
        l = QLabel(text)
        l.setProperty("role", "secondary")
        l.setFixedWidth(104)            # one label column for every section -> fields align across sections
        return l

    def _build(self):
        s = self.settings
        lang_items = [(l.code, l.native_name) for l in languages.all_languages()]

        # Audio ------------------------------------------------------------
        f = self._section("Audio")
        self.mic1 = QComboBox()
        self.mic1.addItem("System default", None)
        for d in self.devices:
            self.mic1.addItem(d, d)
        self._select(self.mic1, s.audio.mic1_device)
        self.mic1.currentIndexChanged.connect(lambda: self.changed.emit("audio.mic1_device", self.mic1.currentData()))
        self.mic1.setAccessibleName("Microphone 1")
        f.addRow(self._label("Microphone 1"), self.mic1)
        self.spk1 = QLineEdit(s.audio.speaker1_name)
        self.spk1.setAccessibleName("Speaker 1 name")
        self.spk1.editingFinished.connect(lambda: self.changed.emit("audio.speaker1_name", self.spk1.text().strip() or "Speaker 1"))
        f.addRow(self._label("Speaker name"), self.spk1)
        row = QHBoxLayout()
        self.test1 = QPushButton("Test")
        self.test1.setToolTip("Show the live level of microphone 1")
        self.test1.clicked.connect(lambda: self.action.emit("test_mic1"))
        self.test1.setFixedWidth(72)
        self.meter1 = VUMeter()
        self.meter1.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(self.test1)
        row.addWidget(self.meter1, 1)
        f.addRow(self._label(""), row)
        self.mic2 = QComboBox()
        self.mic2.addItem("Off", None)
        for d in self.devices:
            self.mic2.addItem(d, d)
        self._select(self.mic2, s.audio.mic2_device)
        self.mic2.setAccessibleName("Microphone 2")
        self.mic2.currentIndexChanged.connect(lambda: self.changed.emit("audio.mic2_device", self.mic2.currentData()))
        f.addRow(self._label("Microphone 2"), self.mic2)
        self.spk2 = QLineEdit(s.audio.speaker2_name)
        self.spk2.setAccessibleName("Speaker 2 name")
        self.spk2.editingFinished.connect(lambda: self.changed.emit("audio.speaker2_name", self.spk2.text().strip() or "Speaker 2"))
        f.addRow(self._label("Speaker name"), self.spk2)
        note = _muted("A second microphone, with its own spoken language, arrives in a later phase.")
        f.addRow(note)
        recal = QPushButton("Measure room noise again")
        recal.setToolTip("Stay quiet for two seconds while the noise floor is measured")
        recal.clicked.connect(lambda: self.action.emit("recalibrate"))
        f.addRow(self._label("Noise floor"), recal)

        # Recognition ---------------------------------------------------------
        f = self._section("Recognition")
        self.model_live = _muted("Live: large-v3-turbo")
        self.model_final = _muted("Accurate: large-v3")
        f.addRow(self._label("Models"), self.model_live)
        f.addRow(self._label(""), self.model_final)
        self.glossary = QLineEdit(s.language.glossary.get(s.language.source_language, ""))
        self.glossary.setPlaceholderText("Empty (recommended)")
        self.glossary.setAccessibleName("Glossary")
        self.glossary.setToolTip("Stored per spoken language. Not applied to decoding until an A/B test shows it helps.")
        self.glossary.editingFinished.connect(lambda: self.changed.emit(
            f"language.glossary.{self.settings.language.source_language}", self.glossary.text().strip()))
        f.addRow(self._label("Glossary"), self.glossary)
        warn = QLabel("Biasing toward words can make the model invent them on silence. Keep empty unless a "
                      "test shows it helps.")
        warn.setProperty("role", "warning")
        warn.setWordWrap(True)
        f.addRow(warn)

        # Languages & translation ---------------------------------------------
        f = self._section("Languages & translation")
        self.src = QComboBox()
        for code, name in lang_items:
            self.src.addItem(name, code)
        self._select(self.src, s.language.source_language)
        self.src.setAccessibleName("Spoken language")
        self.src.currentIndexChanged.connect(lambda: self.changed.emit("language.source_language", self.src.currentData()))
        f.addRow(self._label("Spoken"), self.src)
        self.tgt = QComboBox()
        self._fill_targets()
        self.tgt.setAccessibleName("Translate to")
        self.tgt.currentIndexChanged.connect(lambda: self.changed.emit("language.target_language", self.tgt.currentData()))
        f.addRow(self._label("Translate to"), self.tgt)
        swap = QPushButton("⇄  Swap languages")
        swap.setToolTip("Swap spoken and target language  (Ctrl+Shift+L)")
        swap.clicked.connect(lambda: self.action.emit("swap"))
        f.addRow(self._label(""), swap)
        self.engine = QComboBox()
        self.engine.addItem("Opus-MT (default, best measured)", "opus-mt")
        self.engine.addItem("NLLB-200 600M", "nllb")
        self.engine.setAccessibleName("Translation engine")
        self.engine.currentIndexChanged.connect(self._engine_changed)
        f.addRow(self._label("Engine"), self.engine)
        pairs = ", ".join(f"{languages.get(a).native_name} → {languages.get(b).native_name}" for a, b in self.pairs)
        f.addRow(self._label("Installed"), _muted(pairs or "none"))

        # Appearance ----------------------------------------------------------
        f = self._section("Appearance")
        self.theme_box = QComboBox()
        for v, n in (("dark", "Dark"), ("light", "Light"), ("system", "System")):
            self.theme_box.addItem(n, v)
        self._select(self.theme_box, s.appearance.theme)
        self.theme_box.setAccessibleName("Theme")
        self.theme_box.currentIndexChanged.connect(lambda: self.changed.emit("appearance.theme", self.theme_box.currentData()))
        f.addRow(self._label("Theme"), self.theme_box)
        self.size = self._slider(16, 28, s.appearance.transcript_px, "appearance.transcript_px", "Transcript text size")
        f.addRow(self._label("Text size"), self.size)
        self.csize = self._slider(48, 72, min(72, max(48, s.appearance.caption_px)), "appearance.caption_px",
                                  "Caption text size")
        f.addRow(self._label("Caption size"), self.csize)
        self.reduce = QCheckBox("Reduce motion")
        self.reduce.setChecked(s.appearance.reduce_motion)
        self.reduce.toggled.connect(lambda v: self.changed.emit("appearance.reduce_motion", v))
        f.addRow(self._label(""), self.reduce)
        self.lowconf = QCheckBox("Underline low-confidence words")
        self.lowconf.setChecked(s.appearance.low_conf_underline)
        self.lowconf.toggled.connect(lambda v: self.changed.emit("appearance.low_conf_underline", v))
        f.addRow(self._label(""), self.lowconf)

        # Files ---------------------------------------------------------------
        f = self._section("Files")
        self.folder_lbl = _muted(str(s.sessions_path))
        self.folder_lbl.setToolTip(str(s.sessions_path))
        f.addRow(self._label("Sessions"), self.folder_lbl)
        ob = QPushButton("Open folder")
        ob.clicked.connect(lambda: self.action.emit("open_folder"))
        f.addRow(self._label(""), ob)
        self.raw = QCheckBox("Save raw audio (session.wav)")
        self.raw.setChecked(s.audio.save_raw_audio)
        self.raw.setToolTip("Off by default. Uncompressed 16 kHz audio, about 115 MB per hour per microphone.")
        self.raw.toggled.connect(lambda v: self.changed.emit("audio.save_raw_audio", v))
        f.addRow(self._label(""), self.raw)
        f.addRow(_muted("Useful for later evaluation. About 115 MB per hour per microphone."))

        # Diagnostics ---------------------------------------------------------
        f = self._section("Diagnostics")
        db = QPushButton("Run diagnostic")
        db.clicked.connect(lambda: self.action.emit("run_diagnostic"))
        f.addRow(self._label(""), db)
        rb = QPushButton("View rejected segments")
        rb.setToolTip("Everything the quality gate filtered out, with the reason. Never shown in the transcript.")
        rb.clicked.connect(lambda: self.action.emit("show_rejected"))
        f.addRow(self._label(""), rb)
        self.counters = _muted("Overflows: 0 · Rejected: 0")
        f.addRow(self._label("Counters"), self.counters)

        # Advanced (collapsed) ------------------------------------------------
        self.body.addSpacing(10)
        self.body.addWidget(_divider())
        self.adv_btn = QPushButton("Advanced  ▸")
        self.adv_btn.setProperty("kind", "ghost")
        self.adv_btn.setCheckable(True)
        self.adv_btn.setToolTip("Voice detection and segmentation values")
        self.body.addWidget(self.adv_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.adv = QWidget()
        af = QFormLayout(self.adv)
        af.setContentsMargins(0, 0, 0, 0)
        af.setVerticalSpacing(8)
        v = s.vad
        for key, label, lo, hi, step, val in (
                ("speech_threshold", "Speech threshold", 0.05, 0.95, 0.05, v.speech_threshold),
                ("min_speech_ms", "Min speech (ms)", 50, 2000, 50, v.min_speech_ms),
                ("end_silence_ms", "End silence (ms)", 200, 3000, 50, v.end_silence_ms),
                ("pre_roll_ms", "Pre-roll (ms)", 0, 1000, 50, v.pre_roll_ms),
                ("post_pad_ms", "Post-pad (ms)", 0, 1000, 50, v.post_pad_ms),
                ("max_utterance_s", "Max chunk (s)", 2.0, 30.0, 0.5, v.max_utterance_s),
                ("overlap_s", "Overlap (s)", 0.0, 2.0, 0.05, v.overlap_s)):
            box = QDoubleSpinBox() if isinstance(val, float) else QSpinBox()
            box.setRange(lo, hi)
            box.setSingleStep(step)
            if isinstance(box, QDoubleSpinBox):
                box.setDecimals(2)
            box.setValue(val)
            box.setAccessibleName(label)
            box.valueChanged.connect(lambda x, k=key: self.changed.emit(f"vad.{k}", x))
            af.addRow(self._label(label), box)
        self.adv.setVisible(False)
        self.adv_btn.toggled.connect(lambda on: (self.adv.setVisible(on),
                                                 self.adv_btn.setText("Advanced  ▾" if on else "Advanced  ▸")))
        self.body.addWidget(self.adv)
        self.body.addStretch(1)

    def _slider(self, lo, hi, val, path, name):
        w = QWidget()
        l = QHBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(val)
        sl.setAccessibleName(name)
        lab = QLabel(f"{val} px")
        lab.setProperty("role", "mono")
        lab.setFixedWidth(48)
        sl.valueChanged.connect(lambda x: (lab.setText(f"{x} px"), self.changed.emit(path, x)))
        l.addWidget(sl, 1)
        l.addWidget(lab)
        w.slider = sl
        return w

    def _select(self, box: QComboBox, data):
        i = box.findData(data)
        box.setCurrentIndex(max(0, i))

    def _fill_targets(self):
        src = self.settings.language.source_language
        self.tgt.blockSignals(True)
        self.tgt.clear()
        self.tgt.addItem("Off", None)
        for code in languages.target_options(src):
            self.tgt.addItem(languages.get(code).native_name, code)
        self._select(self.tgt, self.settings.language.target_language)
        self.tgt.blockSignals(False)

    def _engine_changed(self):
        s = self.settings.language
        if s.target_language:
            self.changed.emit(f"language.translation_engine.{s.source_language}>{s.target_language}",
                              self.engine.currentData())

    def sync_languages(self):
        for box, val in ((self.src, self.settings.language.source_language),):
            box.blockSignals(True)
            self._select(box, val)
            box.blockSignals(False)
        self._fill_targets()

    # ------------------------------------------------------------------ open / close
    def open_drawer(self, animate: bool = True):
        par = self.parentWidget()
        top = self._top
        h = par.height() - top
        self.scrim.setGeometry(0, top, par.width(), h)
        self.scrim.show()
        self.scrim.raise_()
        end = QRect(par.width() - DRAWER_W, top, DRAWER_W, h)
        self.show()
        self.raise_()
        if animate and not theme().reduce_motion:
            self.anim.stop()
            self.anim.setStartValue(QRect(par.width(), top, DRAWER_W, h))
            self.anim.setEndValue(end)
            self.anim.start()
        else:
            self.setGeometry(end)
        self.close_btn.setFocus()

    def close_drawer(self):
        if not self.isVisible():
            return
        self.hide()
        self.scrim.hide()
        self.closed.emit()

    def reposition(self):
        if self.isVisible():
            par = self.parentWidget()
            self.scrim.setGeometry(0, self._top, par.width(), par.height() - self._top)
            self.setGeometry(par.width() - DRAWER_W, self._top, DRAWER_W, par.height() - self._top)

    _top = 0
