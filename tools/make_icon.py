"""Draw the app icon: voice becoming text.

A dark rounded tile with the app's red light (top-left) and the Forum12 violet light (bottom-right). On it,
sound-wave bars on the left flow into three lines of text on the right; the first text line is red, the
accent of the app. Every size is drawn as vector art at that size (crisp at 16 px), then packed into one
multi-size .ico (PNG entries, Windows Vista+).

    .venv\\Scripts\\python -m tools.make_icon      -> assets/icon/app.ico, app_256.png, app_1024.png
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QRadialGradient

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "icon"
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)

BG_TOP, BG_BOTTOM = QColor("#16101F"), QColor("#06050A")
RED, RED_HI = QColor("#E8243C"), QColor("#FF5A6B")
VIOLET = QColor("#5B3BD6")
WHITE = QColor("#F4F1F8")


def draw(n: int) -> QImage:
    img = QImage(n, n, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    u = n / 100.0                                     # design grid: 100 x 100
    small = n <= 24
    # tile (Windows-style rounded square, slightly inset so it breathes in the taskbar)
    inset = 3 * u if n >= 32 else 1 * u
    tile = QRectF(inset, inset, n - 2 * inset, n - 2 * inset)
    path = QPainterPath()
    path.addRoundedRect(tile, 22 * u, 22 * u)
    g = QLinearGradient(tile.topLeft(), tile.bottomLeft())
    g.setColorAt(0, BG_TOP)
    g.setColorAt(1, BG_BOTTOM)
    p.fillPath(path, g)
    p.save()
    p.setClipPath(path)
    for col, cx, cy, r, a in ((RED, 0.12, 0.08, 0.95, 0.55), (VIOLET, 0.95, 0.98, 0.85, 0.65)):
        rg = QRadialGradient(QPointF(n * cx, n * cy), n * r)
        c0 = QColor(col); c0.setAlphaF(a)
        c1 = QColor(col); c1.setAlphaF(0.0)
        rg.setColorAt(0, c0)
        rg.setColorAt(1, c1)
        p.fillRect(tile, rg)
    p.restore()
    if n >= 48:                                       # hairline rim: reads as glass on dark taskbars
        rim = QColor(255, 255, 255, 38)
        p.setPen(rim)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)

    def bar(x, h, w, color):
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x * u, (50 - h / 2) * u, w * u, h * u), w * u / 2, w * u / 2)

    def line(x, y, length, w, color):
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x * u, (y - w / 2) * u, length * u, w * u), w * u / 2, w * u / 2)

    if small:
        # 16-24 px: three bold bars + two lines, nothing finer than a pixel survives
        for x, h in ((17, 30), (30, 52), (43, 34)):
            bar(x, h, 9, WHITE)
        line(57, 40, 27, 10, RED_HI)
        line(57, 60, 20, 10, WHITE)
    else:
        # voice: five bars, brightest in the middle
        bars = ((16, 18), (25, 40), (34, 58), (43, 34), (52, 20))
        for i, (x, h) in enumerate(bars):
            c = QColor(WHITE)
            c.setAlphaF(1.0 if i == 2 else 0.88)
            bar(x, h, 6, c)
        # the bridge: small dots carrying the sound into the text
        for i, x in enumerate((61, 66)):
            c = QColor(WHITE); c.setAlphaF(0.55 + 0.2 * i)
            p.setBrush(c)
            p.drawEllipse(QPointF(x * u, 50 * u), 1.7 * u, 1.7 * u)
        # text: the newest line is red (the app's accent), the older lines step back like on the audience screen
        line(71, 36, 16, 6, RED_HI)
        c = QColor(WHITE); c.setAlphaF(0.92)
        line(71, 50, 13, 6, c)
        c = QColor(WHITE); c.setAlphaF(0.55)
        line(71, 64, 9, 6, c)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def write_ico(path: Path, images: dict[int, QImage]) -> None:
    """ICO with PNG-compressed entries (supported since Windows Vista)."""
    entries = [(n, png_bytes(img)) for n, img in sorted(images.items())]
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory, blobs = b"", b""
    for n, data in entries:
        directory += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset + len(blobs))
        blobs += data
    path.write_bytes(header + directory + blobs)


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    OUT.mkdir(parents=True, exist_ok=True)
    write_ico(OUT / "app.ico", {n: draw(n) for n in SIZES})
    draw(256).save(str(OUT / "app_256.png"))
    draw(1024).save(str(OUT / "app_1024.png"))
    print("icon ->", OUT)
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
