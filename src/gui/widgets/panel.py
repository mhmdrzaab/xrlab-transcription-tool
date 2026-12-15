"""Settings-column building blocks: collapsible sections, field rows (label / control / grey help),
switches, segmented controls, accent swatches and an accent status rule."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout, QWidget)

from src.gui.theme import icons
from src.gui.theme.manager import theme
from src.gui.theme.tokens import ACCENTS, TYPE


def label(text: str, role: str = "", wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if role:
        l.setProperty("role", role)
    l.setWordWrap(wrap)
    return l


def help_text(text: str) -> QLabel:
    l = label(text, "help", wrap=True)
    l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return l


def divider() -> QFrame:
    f = QFrame()
    f.setObjectName("Divider")
    return f


class _Themed:
    def _connect_theme(self):
        theme().changed.connect(self.update)


def _focus_ring(p: QPainter, rect: QRectF, radius: float):
    p.setPen(QPen(theme().c("accent-fg"), 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)


# ---------------------------------------------------------------------------
class SectionHeader(QAbstractButton, _Themed):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        self.setFixedHeight(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._connect_theme()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        open_ = self.isChecked()
        col = t.c("accent-fg") if open_ else t.c("text")
        if self.underMouse() and not open_:
            col = t.c("text")
        # small triangle
        cy = self.height() / 2
        path = QPainterPath()
        if open_:
            path.moveTo(2, cy - 3); path.lineTo(10, cy - 3); path.lineTo(6, cy + 3)
        else:
            path.moveTo(3, cy - 5); path.lineTo(9, cy); path.lineTo(3, cy + 5)
        path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawPath(path)
        p.setFont(t.font(15, QFont.Weight.DemiBold))
        p.setPen(col)
        p.drawText(QRectF(18, 0, self.width() - 18, self.height()), Qt.AlignmentFlag.AlignVCenter, self.title)
        if self.hasFocus():
            _focus_ring(p, QRectF(self.rect()), 6)


class Section(QWidget):
    """Collapsible section: header (▸ title, red when open), body, thin divider."""
    toggled = Signal(bool)

    def __init__(self, title: str, open_: bool = False, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 2)
        v.setSpacing(0)
        self.header = SectionHeader(title)
        self.body = QWidget()
        self.body_l = QVBoxLayout(self.body)
        self.body_l.setContentsMargins(0, 2, 0, 16)
        self.body_l.setSpacing(10)
        v.addWidget(self.header)
        v.addWidget(self.body)
        v.addWidget(divider())
        self.header.toggled.connect(self._toggle)
        self.header.setChecked(open_)
        self._toggle(open_)

    def _toggle(self, on: bool):
        self.body.setVisible(on)
        self.toggled.emit(on)

    def set_open(self, on: bool):
        self.header.setChecked(on)

    def add(self, w: QWidget):
        self.body_l.addWidget(w)
        return w

    def add_layout(self, l):
        self.body_l.addLayout(l)
        return l


def field(title: str, control: QWidget, help_: str = "") -> QWidget:
    """Label above, control, small grey explanation below (the settings pattern)."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(6)
    if title:
        v.addWidget(label(title, "secondary"))
    v.addWidget(control)
    if help_:
        v.addWidget(help_text(help_))
    return w


# ---------------------------------------------------------------------------
class Switch(QAbstractButton, _Themed):
    def __init__(self, checked: bool = False, parent=None, name: str = ""):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(name)
        self._connect_theme()
        self.toggled.connect(lambda _: self.update())

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(QPen(t.c("accent") if on else t.c("border-strong"), 1))
        p.setBrush(t.c("accent") if on else t.c("elevated"))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.right() - d - 3 if on else r.left() + 3
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF") if on else t.c("text-2"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))
        if self.hasFocus():
            p.setPen(QPen(t.c("text"), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 11, 11)


def switch_row(title: str, sw: Switch, help_: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(4)
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(label(title))
    h.addStretch(1)
    h.addWidget(sw)
    v.addLayout(h)
    if help_:
        v.addWidget(help_text(help_))
    sw.setAccessibleName(title)
    return w


class Segmented(QWidget):
    """Exclusive segmented control. options: [(value, label)]. Emits changed(value).
    The container paints the outer outline, separators and the selected fill; segments paint only text."""
    changed = Signal(object)

    def __init__(self, options, value, parent=None, name: str = ""):
        super().__init__(parent)
        self.setFixedHeight(32)
        theme().changed.connect(self.update)
        h = QHBoxLayout(self)
        h.setContentsMargins(1, 1, 1, 1)
        h.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        n = len(options)
        for i, (val, text) in enumerate(options):
            b = _SegButton(text, "first" if i == 0 else ("last" if i == n - 1 else "mid"))
            b.setChecked(val == value)
            b.setAccessibleName(f"{name} {text}".strip())
            self.group.addButton(b)
            self.buttons[val] = b
            h.addWidget(b)
            b.clicked.connect(lambda _=False, v=val: (self.changed.emit(v), self.update()))

    def set_value(self, v):
        if v in self.buttons:
            self.buttons[v].setChecked(True)
            self.update()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(t.c("border-strong"), 1))
        p.setBrush(t.c("surface"))
        p.drawRoundedRect(outer, 8, 8)
        btns = list(self.buttons.values())
        for i, b in enumerate(btns):
            g = QRectF(b.geometry())
            if b.isChecked():
                p.setPen(QPen(t.c("accent"), 1))
                p.setBrush(t.c("accent-soft"))
                p.drawRoundedRect(g.adjusted(1.5, 1.5, -1.5, -1.5), 6, 6)
            elif i > 0 and not btns[i - 1].isChecked():
                p.setPen(QPen(t.c("border"), 1))
                p.drawLine(QPointF(g.left(), g.top() + 7), QPointF(g.left(), g.bottom() - 7))


class _SegButton(QAbstractButton, _Themed):
    def __init__(self, text, pos):
        super().__init__()
        self.setText(text)
        self.pos_ = pos
        self.setCheckable(True)
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._connect_theme()
        self.toggled.connect(lambda _: self.parentWidget() and self.parentWidget().update())

    def sizeHint(self):
        return QSize(int(QFontMetricsF(theme().font()).horizontalAdvance(self.text()) + 28), 30)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        on = self.isChecked()
        if self.underMouse() and not on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("elevated"))
            p.drawRoundedRect(r.adjusted(2, 2, -2, -2), 6, 6)
        p.setFont(t.font(TYPE.label_px, QFont.Weight.DemiBold if on else QFont.Weight.Normal))
        p.setPen(t.c("text") if on else t.c("text-2"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        if self.hasFocus():
            _focus_ring(p, r.adjusted(1, 1, -1, -1), 6)


class AccentSwatches(QWidget):
    """Preset accents + one swatch for a custom colour + 'Custom…'. Emits changed(preset name | '#RRGGBB')."""
    changed = Signal(str)

    def __init__(self, value: str, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for name in ACCENTS:
            b = _Swatch(name)
            self.group.addButton(b)
            self.buttons[name] = b
            h.addWidget(b)
            b.clicked.connect(lambda _=False, n=name: self._set(n))
        self.custom_swatch = _Swatch(value if value.startswith("#") else "#888888")
        self.group.addButton(self.custom_swatch)
        self.custom_swatch.clicked.connect(lambda: self._set(self.custom_swatch.name))
        h.addWidget(self.custom_swatch)
        from PySide6.QtWidgets import QPushButton
        self.pick = QPushButton("Custom…")
        self.pick.setProperty("kind", "link")
        self.pick.setToolTip("Pick any colour")
        self.pick.clicked.connect(self._pick)
        h.addWidget(self.pick)
        h.addStretch(1)
        self.value = value
        self._sync()

    def _sync(self):
        self.custom_swatch.setVisible(self.custom_swatch.name.startswith("#") and
                                      (self.value.startswith("#") or self.custom_swatch.name != "#888888"))
        for n, b in self.buttons.items():
            b.setChecked(n == self.value)
        self.custom_swatch.setChecked(self.value.startswith("#"))

    def _set(self, v: str):
        self.value = v
        self._sync()
        self.changed.emit(v)

    def _pick(self):
        from PySide6.QtWidgets import QColorDialog
        start = QColor(self.value if self.value.startswith("#") else theme().hex("accent"))
        c = QColorDialog.getColor(start, self, "Accent colour")
        if c.isValid():
            self.custom_swatch.name = c.name().upper()
            self.custom_swatch.setToolTip(self.custom_swatch.name)
            self.custom_swatch.update()
            self._set(self.custom_swatch.name)


class _Swatch(QAbstractButton, _Themed):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.setCheckable(True)
        self.setFixedSize(28, 28)
        self.setToolTip(name if name.startswith("#") else name.capitalize())
        self.setAccessibleName(f"Accent {name}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._connect_theme()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = self.name if self.name.startswith("#") else ACCENTS[self.name][0 if t.resolved == "dark" else 3]
        c = QPointF(14, 14)
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(t.c("text"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(col))
        p.drawEllipse(c, 8.5, 8.5)


class SpeakerColors(QWidget):
    """Preset colour swatches for one speaker (+ Custom…). Emits changed('' | preset | '#RRGGBB')."""
    changed = Signal(str)

    def __init__(self, mic_id: int, value: str, parent=None):
        super().__init__(parent)
        from src.gui.theme.tokens import DEFAULT_SPEAKER_ORDER
        self.mic_id = mic_id
        self.value = value
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for name in DEFAULT_SPEAKER_ORDER:
            b = _ColorDot(name, mic_id)
            self.group.addButton(b)
            self.buttons[name] = b
            h.addWidget(b)
            b.clicked.connect(lambda _=False, n=name: self._set(n))
        from PySide6.QtWidgets import QPushButton
        self.custom = QPushButton("Custom…")
        self.custom.setProperty("kind", "link")
        self.custom.setToolTip("Pick any colour (a warning appears if it is hard to read)")
        self.custom.clicked.connect(self._pick)
        h.addWidget(self.custom)
        h.addStretch(1)
        self._sync()

    def _resolved_preset(self) -> str:
        from src.gui.theme.tokens import DEFAULT_SPEAKER_ORDER
        if self.value in self.buttons:
            return self.value
        if not self.value:
            return DEFAULT_SPEAKER_ORDER[self.mic_id % len(DEFAULT_SPEAKER_ORDER)]
        return ""

    def _sync(self):
        cur = self._resolved_preset()
        self.group.setExclusive(False)
        for n, b in self.buttons.items():
            b.setChecked(n == cur)
        self.group.setExclusive(True)

    def _set(self, v: str):
        self.value = v
        self._sync()
        self.changed.emit(v)

    def _pick(self):
        from PySide6.QtWidgets import QColorDialog
        start = theme().speaker(self.mic_id)
        c = QColorDialog.getColor(start, self, "Speaker colour")
        if c.isValid():
            self._set(c.name().upper())


class _ColorDot(QAbstractButton, _Themed):
    def __init__(self, preset, mic_id):
        super().__init__()
        self.preset = preset
        self.setCheckable(True)
        self.setFixedSize(24, 24)
        self.setToolTip(preset.capitalize())
        self.setAccessibleName(f"Colour {preset}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._connect_theme()

    def paintEvent(self, _):
        from src.gui.theme.tokens import SPEAKER_PRESETS
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(SPEAKER_PRESETS[self.preset][0 if t.resolved == "dark" else 1])
        c = QPointF(12, 12)
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(t.c("text"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 10.5, 10.5)
        p.setPen(QPen(t.c("border-strong"), 1))
        p.setBrush(col)
        p.drawEllipse(c, 7, 7)


class StatusRule(QWidget, _Themed):
    """Short status note with an accent rule on the left."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.lbl = label(text, wrap=True)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 8, 4, 8)
        h.addWidget(self.lbl)
        self._connect_theme()

    def set_text(self, s):
        self.lbl.setText(s)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(QRectF(0, 0, 3, self.height()), theme().c("accent"))


class PanelHeader(QWidget):
    """Icon + title + small outlined chip, description below."""

    def __init__(self, icon: str, title: str, chip: str, desc: str, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 6)
        v.setSpacing(6)
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self.icon = _Icon(icon)
        h.addWidget(self.icon)
        self.title = label(title, "panel-title")
        h.addWidget(self.title)
        h.addStretch(1)
        self.chip = _OutlineChip(chip)
        h.addWidget(self.chip)
        v.addLayout(h)
        self.desc = help_text(desc)
        v.addWidget(self.desc)


class _Icon(QWidget, _Themed):
    def __init__(self, name, size=18):
        super().__init__()
        self.name = name
        self.setFixedSize(size, size)
        self._connect_theme()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        icons.paint(p, self.name, theme().hex("text-2"), QRectF(self.rect()))


class _OutlineChip(QWidget, _Themed):
    def __init__(self, text):
        super().__init__()
        self.text = text
        f = theme().font(TYPE.small_px)
        self.setFixedSize(int(QFontMetricsF(f).horizontalAdvance(text) + 18), 24)
        self._connect_theme()

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(t.c("border-strong"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        p.setFont(t.font(TYPE.small_px))
        p.setPen(t.c("text-2"))
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self.text)
