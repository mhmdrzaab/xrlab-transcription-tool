"""QApplication bootstrap: the real app (engine) and --ui-demo (simulator)."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QSlider


class WheelGuard(QObject):
    """The mouse wheel never changes a value: over a spin box, slider or dropdown it scrolls the panel instead.
    Values change only by clicking, dragging or the keyboard (an open dropdown list still scrolls normally)."""
    VALUE_WIDGETS = (QAbstractSpinBox, QComboBox, QSlider)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Wheel and isinstance(obj, self.VALUE_WIDGETS):
            w = obj.parentWidget()
            while w is not None and not isinstance(w, QAbstractScrollArea):
                w = w.parentWidget()
            if w is not None:
                QApplication.sendEvent(w.verticalScrollBar(), ev)
            return True
        return False


def make_app(argv=None) -> QApplication:
    app = QApplication.instance()
    if app is not None:
        return app
    # Qt draws glyphs larger than 64 px as vector paths on every frame; projector captions are 70-150 px.
    # Caching them like small text made a full audience repaint ~2.5x faster (measured: 47 -> 20 ms at 1080p).
    os.environ.setdefault("QT_MAX_CACHED_GLYPH_SIZE", "320")
    if sys.platform == "win32":
        # its own taskbar entry and icon, instead of being grouped under Python
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("XRLAB.TranscriptionTool")
        except Exception:
            pass
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv or sys.argv[:1])
    app.setApplicationName("XR+LAB Transcription Tool")
    app.setOrganizationName("XR+LAB")
    from src import paths
    icon = paths.ASSETS / "icon" / "app.ico"
    if icon.exists():
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(str(icon)))
    app._wheel_guard = WheelGuard(app)
    app.installEventFilter(app._wheel_guard)
    from src.gui.theme.manager import theme
    theme().load_fonts()
    theme().watch_system()
    return app


def demo_settings(path):
    """Demo starts as a two-speaker interpreter session (first two registry languages)."""
    import config
    from src import languages
    s = config.load(path)
    if not path.exists():
        a, b = [l.code for l in languages.all_languages()][:2]
        s.language.source_language, s.language.target_language = a, b
        s.speakers = [config.SpeakerSettings(name="Speaker 1", device="DJI Mic 3 Receiver", channel=0),
                      config.SpeakerSettings(name="Speaker 2", device="DJI Mic 3 Receiver", channel=1, language=b)]
        s.validate()
    return s


def run_demo() -> int:
    from src import paths
    from src.gui.main_window import MainWindow
    from tools.ui_simulator import SimBackend
    app = make_app()
    path = paths.ROOT / "settings_ui_demo.json"     # the demo never touches the real settings.json
    settings = demo_settings(path)
    be = SimBackend(settings)
    w = MainWindow(be, settings, path)
    w.show()
    be.startup()
    return app.exec()


def run_app() -> int:
    import config
    from src import paths
    from src.gui.engine_backend import EngineBackend
    from src.gui.main_window import MainWindow
    app = make_app()
    try:
        settings = config.load(paths.SETTINGS_FILE)
    except config.SettingsError as e:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "Settings", f"settings.json is invalid:\n{e}\n\nRename or delete it to start fresh.")
        return 1
    be = EngineBackend(settings)
    w = MainWindow(be, settings, paths.SETTINGS_FILE)
    w.show()
    be.startup()
    return app.exec()
