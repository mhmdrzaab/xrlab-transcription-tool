"""Non-blocking toasts (bottom-center, auto-dismiss, optional action). Only fatal errors use a modal dialog."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QPushButton, QWidget)

from src.gui.theme import icons
from src.gui.theme.manager import theme
from src.gui.theme.tokens import MOTION


class Toast(QWidget):
    closed = Signal(object)

    def __init__(self, parent, message: str, level: str = "info", action: str | None = None,
                 on_action=None, timeout_ms: int = 6000):
        super().__init__(parent)
        self.level = level
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(40, 8, 8 if action else 14, 8)
        lay.setSpacing(10)
        self.label = QLabel(message)
        self.label.setWordWrap(False)
        lay.addWidget(self.label)
        self.action_btn = None
        if action:
            self.action_btn = QPushButton(action)
            self.action_btn.setProperty("kind", "link")
            self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.action_btn.clicked.connect(lambda: (on_action and on_action(), self.dismiss()))
            lay.addWidget(self.action_btn)
        self.close_btn = QPushButton("✕")
        self.close_btn.setProperty("kind", "ghost")
        self.close_btn.setFixedSize(24, 24)
        self.close_btn.setToolTip("Dismiss")
        self.close_btn.setAccessibleName("Dismiss notification")
        self.close_btn.clicked.connect(self.dismiss)
        lay.addWidget(self.close_btn)
        self.setAccessibleName(f"{level}: {message}")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(theme().c("shadow"))
        self.setGraphicsEffect(shadow)
        self.adjustSize()
        if timeout_ms > 0:
            QTimer.singleShot(timeout_ms, self.dismiss)

    def paintEvent(self, _):
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(t.c("border-strong"), 1))
        p.setBrush(t.c("elevated"))
        p.drawRoundedRect(r, 10, 10)
        col = {"error": "danger", "fatal": "danger", "warning": "warning", "info": "accent",
               "success": "success"}.get(self.level, "accent")
        name = {"info": "check", "success": "check"}.get(self.level, "alert")
        icons.paint(p, name, t.hex(col), QRectF(14, (self.height() - 16) / 2, 16, 16))

    def dismiss(self):
        if not self.isVisible():
            return
        self.hide()
        self.closed.emit(self)
        self.deleteLater()


class ToastHost:
    """Stacks up to 3 toasts bottom-center above the bottom bar."""

    def __init__(self, window: QWidget, bottom_offset: int):
        self.window = window
        self.bottom_offset = bottom_offset
        self.toasts: list[Toast] = []

    def show(self, message: str, level: str = "info", action: str | None = None, on_action=None,
             timeout_ms: int = 6000) -> Toast:
        t = Toast(self.window, message, level, action, on_action, timeout_ms)
        t.closed.connect(self._closed)
        self.toasts.append(t)
        while len(self.toasts) > 3:
            self.toasts[0].dismiss()
        t.show()
        t.raise_()
        self.layout()
        return t

    def _closed(self, t):
        if t in self.toasts:
            self.toasts.remove(t)
        self.layout()

    def layout(self):
        y = self.window.height() - self.bottom_offset - 16
        for t in reversed(self.toasts):
            t.adjustSize()
            y -= t.height()
            t.move((self.window.width() - t.width()) // 2, y)
            y -= 8
