"""ThemeManager: current palette (dark / light / system), fonts, QSS, Windows dark title bar.

Custom-painted widgets call `theme().c("token")` and repaint on `changed`.
"""
from __future__ import annotations

import ctypes
import logging
import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from src import paths
from src.gui.theme import qss, tokens
from src.gui.theme.tokens import TYPE

log = logging.getLogger(__name__)


class ThemeManager(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.mode = "dark"                # user setting: dark | light | system
        self.resolved = "dark"            # actual palette in use
        self.reduce_motion = False
        self.transcript_px = TYPE.body_px
        self.caption_px = 56
        self.low_conf_underline = False
        self.accent = "red"
        self.custom_base = "dark"
        self.glow = 70
        self.speaker_colors: dict[int, str] = {}     # mic_id -> '' | preset name | '#RRGGBB'
        self.caption_family = ""                     # audience font ('' = UI font)
        self.pal = tokens.palette("dark", "red")
        self.family = TYPE.fallback
        self.mono = TYPE.mono_fallback
        self._fonts_loaded = False

    # ------------------------------------------------------------------
    def load_fonts(self) -> None:
        if self._fonts_loaded:
            return
        families = set()
        self.custom_families: list[str] = []
        files = sorted(paths.FONTS.glob("*.ttf"))
        custom = sorted(list((paths.FONTS / "custom").glob("*.ttf")) + list((paths.FONTS / "custom").glob("*.otf")))
        for f in files + custom:
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid >= 0:
                fams = QFontDatabase.applicationFontFamilies(fid)
                families.update(fams)
                if f in custom:
                    self.custom_families += [x for x in fams if x not in self.custom_families]
            else:
                log.warning("font could not be loaded: %s", f.name)
        self.bundled_families = sorted(families)
        all_fams = set(QFontDatabase.families())
        if "Inter" in families or "Inter" in all_fams:
            self.family = "Inter"
        elif "Segoe UI Variable Text" in all_fams:
            self.family = "Segoe UI Variable Text"
        else:
            self.family = "Segoe UI"
        self.mono = TYPE.mono if TYPE.mono in all_fams else TYPE.mono_fallback
        self.default_family = self.family
        log.info("fonts: ui=%s mono=%s (bundled: %s, custom: %s)", self.family, self.mono, sorted(families),
                 self.custom_families)
        self._fonts_loaded = True

    def set_fonts(self, ui_font: str, caption_font: str) -> None:
        """'' = default. Unknown families fall back silently to the default (logged)."""
        self.load_fonts()
        fams = set(QFontDatabase.families())
        if ui_font and ui_font not in fams:
            log.warning("interface font %r not installed; using %s", ui_font, self.default_family)
        if caption_font and caption_font not in fams:
            log.warning("caption font %r not installed; using the interface font", caption_font)
        self.family = ui_font if ui_font in fams else self.default_family
        self.caption_family = caption_font if caption_font in fams else ""

    def c(self, token: str) -> QColor:
        r, g, b, a = tokens.rgba(self.pal[token])
        return QColor(r, g, b, a)

    def hex(self, token: str) -> str:
        return self.pal[token]

    def speaker(self, mic_id: int) -> QColor:
        """Speaker colour: the user's choice per speaker (settings), else the automatic order."""
        return QColor(tokens.speaker_hex(self.speaker_colors.get(mic_id, ""), mic_id, self.resolved))

    def font(self, px: int | None = None, weight: QFont.Weight = QFont.Weight.Normal, mono: bool = False) -> QFont:
        f = QFont(self.mono if mono else self.family)
        f.setPixelSize(px or TYPE.label_px)
        f.setWeight(weight)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return f

    # ------------------------------------------------------------------
    def _system_scheme(self) -> str:
        try:
            scheme = QGuiApplication.styleHints().colorScheme()
            return "light" if scheme == Qt.ColorScheme.Light else "dark"
        except Exception:
            return "dark"

    def apply(self, mode: str | None = None, accent: str | None = None, custom_base: str | None = None) -> None:
        """Re-theme the WHOLE app: control panel (style sheet), custom-painted widgets and audience views."""
        if mode:
            self.mode = mode
        if accent:
            self.accent = accent
        if custom_base:
            self.custom_base = custom_base
        self.resolved = tokens.base_of(self.mode, getattr(self, "custom_base", "dark"))
        self.pal = tokens.palette(self.mode, self.accent, getattr(self, "custom_base", "dark"))
        app = QApplication.instance()
        self.load_fonts()
        app.setFont(self.font())
        # QSS sub-control arrows need image files: write token-colored chevrons once per theme
        from src.gui.theme import icons
        gen = paths.ASSETS / "generated"
        gen.mkdir(parents=True, exist_ok=True)
        chevron = gen / f"chevron_{self.mode}_{self.resolved}.svg"
        chevron.write_text(icons.svg("chevron-down", self.hex("text-muted"), 2.0), encoding="utf-8")
        app.setStyleSheet(qss.build(self.pal, self.family, self.mono, chevron.as_posix()))
        for w in app.topLevelWidgets():
            set_dark_title_bar(w, self.resolved == "dark")
        self.changed.emit()

    def watch_system(self) -> None:
        """No 'system' theme any more (projection needs a fixed look); kept as a no-op for callers."""


def set_dark_title_bar(w: QWidget, dark: bool) -> None:
    """Windows 11 immersive dark title bar (DWMWA_USE_IMMERSIVE_DARK_MODE = 20)."""
    if sys.platform != "win32" or not w.isWindow():
        return
    try:
        hwnd = int(w.winId())
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception as e:  # cosmetic only; log, never crash
        log.warning("dark title bar not applied: %s", e)


_THEME: ThemeManager | None = None


def theme() -> ThemeManager:
    global _THEME
    if _THEME is None:
        _THEME = ThemeManager()
    return _THEME
