"""QSS generated from tokens. Custom-painted widgets read the same tokens via ThemeManager."""
from __future__ import annotations

from src.gui.theme.tokens import RADIUS, TYPE


def build(c: dict, family: str, mono: str, chevron_path: str = "") -> str:
    r_ctl, r_card = RADIUS["control"], RADIUS["card"]
    return f"""
* {{ font-family: "{family}"; font-size: {TYPE.label_px}px; color: {c['text']}; outline: none; }}
QMainWindow, QWidget#Root, QWidget#Workspace {{ background: {c['bg']}; }}
QWidget#TopBar, QWidget#BottomBar {{ background: {c['bg']}; }}
QWidget#TopBar {{ border-bottom: 1px solid {c['border']}; }}
QWidget#BottomBar {{ border-top: 1px solid {c['border']}; }}
QWidget#Canvas, QListView#Transcript {{ background: {c['bg']}; border: none; }}

QLabel {{ background: transparent; }}
QLabel[role="muted"] {{ color: {c['text-muted']}; }}
QLabel[role="secondary"] {{ color: {c['text-2']}; }}
QLabel[role="caption"] {{ color: {c['text-muted']}; font-size: {TYPE.caption_px}px; font-weight: 600;
    letter-spacing: {TYPE.caption_tracking}px; }}
QLabel[role="mono"] {{ font-family: "{mono}"; color: {c['text-2']}; font-size: {TYPE.small_px}px; }}
QLabel[role="timer"] {{ font-family: "{mono}"; color: {c['text']}; font-size: {TYPE.label_px}px; }}
QLabel[role="title"] {{ font-size: {TYPE.title_px}px; font-weight: 600; }}
QLabel[role="hero"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="warning"] {{ color: {c['warning']}; }}

QToolTip {{ background: {c['elevated']}; color: {c['text']}; border: 1px solid {c['border-strong']};
    border-radius: 6px; padding: 5px 8px; font-size: {TYPE.small_px}px; }}

QPushButton {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_ctl}px;
    padding: 6px 12px; color: {c['text']}; }}
QPushButton:hover {{ background: {c['elevated']}; border-color: {c['border-strong']}; }}
QPushButton:pressed {{ background: {c['border']}; }}
QPushButton:focus {{ border: 1px solid {c['accent']}; }}
QPushButton:disabled {{ color: {c['text-muted']}; }}
QPushButton[kind="primary"] {{ background: {c['accent']}; color: {c['accent-text']}; border: 1px solid {c['accent']};
    font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {c['accent-hover']}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[kind="ghost"]:hover {{ background: {c['elevated']}; }}
QPushButton[kind="ghost"]:focus {{ border: 1px solid {c['accent']}; }}
QPushButton[kind="link"] {{ background: transparent; border: none; color: {c['accent-fg']}; padding: 2px 4px; }}
QPushButton[kind="link"]:hover {{ text-decoration: underline; }}
QPushButton[kind="link"]:focus {{ text-decoration: underline; }}
QPushButton[kind="outline"] {{ background: transparent; border: 1px solid {c['border-strong']}; font-weight: 600; }}
QPushButton[kind="outline"]:hover {{ border-color: {c['text-2']}; background: {c['elevated']}; }}
QPushButton[kind="outline"]:focus {{ border-color: {c['accent']}; }}
QPushButton[kind="primary"] {{ padding: 9px 18px; }}
QPushButton[kind="primary"]:focus {{ border: 2px solid {c['text']}; }}
QPushButton[kind="primary"]:disabled {{ background: {c['border']}; border-color: {c['border']}; color: {c['text-muted']}; }}
QLabel[role="accent"] {{ color: {c['accent-fg']}; }}
QLabel[role="rec-timer"] {{ color: {c['accent-fg']}; font-family: "{mono}"; font-size: {TYPE.label_px}px; }}
QPushButton[kind="quiet"] {{ background: transparent; border: none; color: {c['text-2']}; padding: 2px 4px; }}
QPushButton[kind="quiet"]:hover {{ color: {c['text']}; text-decoration: underline; }}
QPushButton[kind="quiet"]:focus {{ text-decoration: underline; }}
QLabel[role="heading"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="panel-title"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="sub"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="help"] {{ color: {c['text-2']}; font-size: {TYPE.small_px}px; }}
QLabel[role="brand"] {{ color: {c['accent-fg']}; font-size: 19px; font-weight: 700; letter-spacing: 0.5px; }}
QLabel[role="app-title"] {{ font-size: 16px; font-weight: 600; }}
QWidget#Header, QWidget#Tabs {{ background: {c['bg']}; }}
QWidget#Header {{ border-top: 2px solid {c['accent']}; border-bottom: 1px solid {c['border']}; }}
QWidget#Tabs {{ border-bottom: 1px solid {c['border']}; }}
QWidget#Panel {{ background: {c['bg']}; border-left: 1px solid {c['border']}; }}
QWidget#PanelBody {{ background: {c['bg']}; }}
QWidget#ControlCard {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_card}px; }}
QWidget#SpeakerCard {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_card}px; }}
QPushButton[kind="pill"] {{ border-radius: 14px; padding: 4px 12px; }}

QLineEdit, QSpinBox, QDoubleSpinBox {{ background: {c['surface']}; border: 1px solid {c['border']};
    border-radius: {r_ctl}px; padding: 6px 8px; selection-background-color: {c['selection']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {c['accent']}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QComboBox {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_ctl}px;
    padding: 6px 10px; }}
QComboBox:hover {{ border-color: {c['border-strong']}; }}
QComboBox:focus {{ border: 1px solid {c['accent']}; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{chevron_path}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {c['elevated']}; border: 1px solid {c['border-strong']};
    selection-background-color: {c['accent-soft']}; selection-color: {c['text']}; padding: 4px; outline: none; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {c['border-strong']};
    background: {c['surface']}; }}
QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; }}
QCheckBox:focus {{ color: {c['text']}; }}
QCheckBox::indicator:focus {{ border: 1px solid {c['accent']}; }}

QSlider::groove:horizontal {{ height: 4px; background: {c['border']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c['text']}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QSlider::handle:horizontal:focus {{ background: {c['accent']}; }}

QMenu {{ background: {c['elevated']}; border: 1px solid {c['border-strong']}; border-radius: {r_card - 2}px; padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 6px; background: transparent; }}
QMenu::item:selected {{ background: {c['accent-soft']}; }}
QMenu::item:disabled {{ color: {c['text-muted']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 4px; }}
QMenu::indicator {{ width: 0; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border-strong']}; border-radius: 3px; min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {c['text-muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
QScrollBar:horizontal {{ height: 0; }}

QWidget#Drawer {{ background: {c['surface']}; border-left: 1px solid {c['border']}; }}
QWidget#DrawerBody {{ background: {c['surface']}; }}
QFrame#Divider {{ background: {c['border']}; max-height: 1px; min-height: 1px; border: none; }}
QWidget#Card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_card}px; }}
QPlainTextEdit {{ background: {c['bg']}; border: 1px solid {c['border']}; border-radius: {r_ctl}px;
    font-family: "{mono}"; font-size: {TYPE.small_px}px; color: {c['text-2']}; }}
"""
