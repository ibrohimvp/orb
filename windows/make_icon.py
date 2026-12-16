"""Renders the Orb icon from windows/orb.svg into orb.ico (16-256 px) and orb.png."""
import io
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

out = Path(sys.argv[1])
svg = out.with_suffix(".svg")
if not svg.exists():
    svg = Path(__file__).with_name("orb.svg")
app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
renderer = QSvgRenderer(str(svg))


def render(size):
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(data))).convert("RGBA")


sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
frames = [render(s) for s in sizes]
frames[-1].save(out, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
render(512).save(out.with_suffix(".png"))
print("icon:", out)
