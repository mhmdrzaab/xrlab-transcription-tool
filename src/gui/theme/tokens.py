"""Design tokens: the single source for colors, type, spacing, radii and motion. QSS is generated from these.

Visual language (Phase 3): black canvas, one accent (red by default), spacious audience surface with a soft
glow, compact settings column. Every text color is >= 4.5:1 on every surface (tests/test_ui.py measures it).
"""
from __future__ import annotations

from dataclasses import dataclass

DARK = {
    "bg": "#050506",
    "surface": "#0C0C0F",
    "elevated": "#15151A",
    "border": "#23232A",
    "border-strong": "#35353F",
    "text": "#F1F1F4",
    "text-2": "#A9A9B3",
    "text-muted": "#8A8A95",
    "accent": "#D7263A",            # fills: primary button, tab underline, switches, rules
    "accent-hover": "#E63549",
    "accent-fg": "#FF5A6B",         # accent used as TEXT / icons on dark surfaces
    "accent-soft": "rgba(215,38,58,0.16)",
    "accent-text": "#FFFFFF",       # text on an accent fill
    "glow-a": "#7A0C1C",            # audience background light (top-left)
    "glow-b": "#3B2440",            # audience background light (bottom-right)
    "rec": "#D7263A",
    "danger": "#FF5A6B",
    "success": "#4ADE80",
    "warning": "#F5B454",
    "speaker-1": "#7AA2FF",
    "speaker-2": "#F2A65A",
    "speaker-3": "#5FD3A1",
    "speaker-4": "#C99BFF",
    "scrim": "rgba(0,0,0,0.6)",
    "shadow": "rgba(0,0,0,0.6)",
    "selection": "rgba(215,38,58,0.22)",
}

LIGHT = {
    "bg": "#F6F6F8",
    "surface": "#FFFFFF",
    "elevated": "#EFEFF3",
    "border": "#E0E0E6",
    "border-strong": "#C9C9D2",
    "text": "#121216",
    "text-2": "#484853",
    "text-muted": "#5F5F6A",
    "accent": "#C41E31",
    "accent-hover": "#A9182A",
    "accent-fg": "#B01B2C",
    "accent-soft": "rgba(196,30,49,0.10)",
    "accent-text": "#FFFFFF",
    "glow-a": "#F4C9CF",
    "glow-b": "#E3D6EC",
    "rec": "#C41E31",
    "danger": "#B01B2C",
    "success": "#18763F",
    "warning": "#8F5A0E",
    "speaker-1": "#2F5BD3",
    "speaker-2": "#A3550B",
    "speaker-3": "#17774F",
    "speaker-4": "#7A43C9",
    "scrim": "rgba(18,18,22,0.28)",
    "shadow": "rgba(18,18,22,0.16)",
    "selection": "rgba(196,30,49,0.12)",
}

# accent presets: (dark accent, dark accent-fg, dark glow-a, light accent, light accent-fg, light glow-a)
ACCENTS = {
    "red":    ("#D7263A", "#FF5A6B", "#7A0C1C", "#C41E31", "#B01B2C", "#F4C9CF"),
    "blue":   ("#2F5FE0", "#7C9BFF", "#0F2A6E", "#2A52C9", "#2448B3", "#CCD8F7"),
    "green":  ("#13804A", "#4FD48A", "#0B4A2B", "#13744A", "#11683F", "#C9EBD7"),
    "violet": ("#7B3FE4", "#B58CFF", "#3A1A72", "#6A36C8", "#5E2FB3", "#DECDF6"),
    "magenta": ("#C2126A", "#FF5CB5", "#6E0B4A", "#B0125F", "#A0105A", "#F6C6DF"),
    "amber":  ("#B86E0E", "#F5B454", "#5A3508", "#A35F0A", "#8A4F07", "#F5DDB8"),
    "teal":   ("#0F8A85", "#4FD6CF", "#06403E", "#0E7C77", "#0B6A66", "#C2ECEA"),
}

# Forum12: the poster palette for the WHOLE interface - violet-black surfaces, magenta accent, blue-violet light
FORUM12 = dict(DARK)
FORUM12.update({
    "bg": "#08050D",
    "surface": "#110B1A",
    "elevated": "#1B1228",
    "border": "#2B1F3D",
    "border-strong": "#43315C",
    "text": "#F4EEFA",
    "text-2": "#B9ADC9",
    "text-muted": "#A091B6",
    "accent": "#C2126A",
    "accent-hover": "#D82A80",
    "accent-fg": "#FF5CB5",
    "accent-soft": "rgba(194,18,106,0.20)",
    "accent-text": "#FFFFFF",
    "glow-a": "#6E0B4A",
    "glow-b": "#2C2E96",
    "rec": "#C2126A",
    "danger": "#FF6B9A",
    "selection": "rgba(194,18,106,0.26)",
})
FORUM12_GLOW_B = FORUM12["glow-b"]

PALETTES = {"dark": DARK, "light": LIGHT}
THEME_BASE = {"dark": "dark", "light": "light", "forum12": "dark"}     # custom: chosen base


def base_of(theme_name: str, custom_base: str = "dark") -> str:
    """dark | light: which speaker colours, icons and title bar a theme uses."""
    return THEME_BASE.get(theme_name, custom_base if custom_base in PALETTES else "dark")


def _mix(a: str, b: str, k: float) -> str:
    ra, ga, ba, _ = rgba(a)
    rb, gb, bb, _ = rgba(b)
    return "#%02X%02X%02X" % (round(ra + (rb - ra) * k), round(ga + (gb - ga) * k), round(ba + (bb - ba) * k))


def accent_set(accent: str, base: str):
    """(fill, text-on-surface, audience light) for a preset name or any '#RRGGBB'."""
    if accent in ACCENTS:
        a = ACCENTS[accent]
        return (a[0], a[1], a[2]) if base == "dark" else (a[3], a[4], a[5])
    acc = accent.upper()
    surf = PALETTES[base]["elevated"]
    fg = acc
    for _ in range(12):                 # nudge toward white (dark) / black (light) until readable as text
        if contrast(fg, surf) >= 4.5:
            break
        fg = _mix(fg, "#FFFFFF" if base == "dark" else "#000000", 0.15)
    glow = _mix(acc, "#000000", 0.55) if base == "dark" else _mix(acc, "#FFFFFF", 0.72)
    return acc, fg, glow

# Speaker colour presets: (on dark, on light). Each is >= 4.5:1 on its background, so it can colour body text.
SPEAKER_PRESETS = {
    "blue":   ("#7AA2FF", "#2F5BD3"),
    "amber":  ("#F2A65A", "#A3550B"),
    "green":  ("#5FD3A1", "#17774F"),
    "violet": ("#C99BFF", "#7A43C9"),
    "pink":   ("#FF85BE", "#B0246A"),
    "cyan":   ("#5CD6E8", "#0F6F7E"),
    "yellow": ("#F2D45C", "#7A6206"),
    "white":  ("#F1F1F4", "#121216"),
}
DEFAULT_SPEAKER_ORDER = ("blue", "amber", "green", "violet", "pink", "cyan", "yellow", "white")


def speaker_hex(color: str, mic_id: int, theme_name: str) -> str:
    """color: '' (automatic by position), a preset name, or '#RRGGBB' (custom)."""
    if color and color.startswith("#") and len(color) == 7:
        return color.upper()
    name = color if color in SPEAKER_PRESETS else DEFAULT_SPEAKER_ORDER[mic_id % len(DEFAULT_SPEAKER_ORDER)]
    return SPEAKER_PRESETS[name][0 if theme_name == "dark" else 1]


def palette(theme_name: str, accent: str = "red", custom_base: str = "dark") -> dict:
    """Full palette for a theme. Dark and Light use the red accent; Custom takes `accent` (preset or hex)
    on the chosen base; Forum12 is fixed."""
    if theme_name == "forum12":
        return dict(FORUM12)
    base = base_of(theme_name, custom_base)
    p = dict(PALETTES[base])
    acc, fg, glow = accent_set(accent if theme_name == "custom" else "red", base)
    r, g, b, _ = rgba(acc)
    p.update({"accent": acc, "accent-fg": fg, "glow-a": glow, "rec": acc,
              # white on the accent fill, unless a (custom) colour is too light for it: then near-black
              "accent-text": "#FFFFFF" if (contrast("#FFFFFF", acc) >= 4.5 or
                                           contrast("#FFFFFF", acc) >= contrast("#121216", acc)) else "#121216",
              "accent-hover": _shift(acc, 18 if base == "dark" else -18),
              "accent-soft": f"rgba({r},{g},{b},{0.16 if base == 'dark' else 0.10})",
              "selection": f"rgba({r},{g},{b},{0.22 if base == 'dark' else 0.12})"})
    return p


def _shift(hex_color: str, d: int) -> str:
    r, g, b, _ = rgba(hex_color)
    return "#%02X%02X%02X" % tuple(max(0, min(255, v + d)) for v in (r, g, b))


@dataclass(frozen=True)
class Type:
    family: str = "Inter"
    fallback: str = "Segoe UI Variable Text"
    mono: str = "Cascadia Mono"
    mono_fallback: str = "Consolas"
    body_px: int = 19
    body_line: float = 1.55
    label_px: int = 13
    small_px: int = 12
    caption_px: int = 11
    caption_tracking: float = 0.8
    title_px: int = 15
    heading_px: int = 22


TYPE = Type()

SPACE = {"xs": 4, "s": 8, "m": 12, "l": 16, "xl": 24, "xxl": 32, "xxxl": 48}
RADIUS = {"card": 12, "control": 8, "pill": 999}
MOTION = {"state_ms": 180, "text_ms": 110, "pulse_ms": 1600, "drawer_ms": 200}

HEADER_H = 60
TABS_H = 46
TOP_BAR_H = HEADER_H + TABS_H        # kept for code that positions overlays below the chrome
BOTTOM_BAR_H = 112                   # control card + footer
PANEL_W = 388
DRAWER_W = PANEL_W
READING_MAX_W = 880
MIN_W, MIN_H = 1100, 680
N_SPEAKER_COLORS = 4


def speaker_token(mic_id: int) -> str:
    return f"speaker-{mic_id % N_SPEAKER_COLORS + 1}"


def rgba(hex_or_rgba: str):
    s = hex_or_rgba.strip()
    if s.startswith("#"):
        return int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16), 255
    inner = s[s.index("(") + 1: s.index(")")].split(",")
    r, g, b = (int(float(v)) for v in inner[:3])
    a = float(inner[3]) if len(inner) > 3 else 1.0
    return r, g, b, round(a * 255)


def _lin(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    r, g, b, _ = rgba(color)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)
