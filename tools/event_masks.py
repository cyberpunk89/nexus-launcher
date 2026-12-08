"""Rasterise a theme event's mask asset (w-238): an SVG, PNG or JPEG in, a
small grey mask out, in assets/masks/. Dev only: needs Pillow (Nexus itself
never imports it) and PyQt6's QtSvg for SVG sources.

A mask is one grey channel: white = full ink, black = none. effects.mask_tile
loads it once (QImage only, never QSvgRenderer, so it is safe on a worker),
fills a theme colour through it and anchors it to an edge or corner.

    python tools/event_masks.py SRC NAME [--size N] [--channel alpha|luma]
                                [--crop X0,Y0,X1,Y1] [--levels 16] [--jpg Q]
                                [--autocontrast] [--scale K] [--invert] [--out DIR]

- `--size`: the longer side in px (the crop keeps its aspect).
- `--channel`: alpha (default for SVG and RGBA: the shape) or luma
  (photos: the brightness).
- `--crop`: a part of the source, as fractions of its width and height.
- `--levels`: grey levels kept (16 = a 4-bit PNG, small; 256 = 8-bit).
- `--jpg Q`: a grey JPEG at quality Q instead (photographic tiles: stone).
- `--scale K`: every grey times K after the rest (a darker photo: quieter).

The bundled set (re-run after a source changes). $SRC is wherever the
sources were downloaded; docs/CREDITS.md names each source, its author and
licence. A drip border, once fetched, is one more line:
`... $SRC/border.svg drip-edge --size 512`.

    python tools/event_masks.py $SRC/wall-slates.jpg stone --size 320 \\
        --channel luma --autocontrast --scale 0.5 --jpg 72
    python tools/event_masks.py $SRC/crack-light.png crack-light --size 512
    python tools/event_masks.py $SRC/crack-dense.png crack-dense --size 512
    python tools/event_masks.py $SRC/dripping-goo.svg goo --size 256 --crop 0.17,0.53,0.83,1
    python tools/event_masks.py $SRC/dripping-goo.svg drop --size 128 --crop 0.153,0.57,0.313,0.885
    python tools/event_masks.py $SRC/raven.svg raven --size 160
    python tools/event_masks.py $SRC/lit-candelabra.svg candelabra --size 192
    python tools/event_masks.py $SRC/crown-of-thorns.svg crown --size 256
    python tools/event_masks.py $SRC/rose-window.svg rose-window --size 512 --channel luma
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'assets' / 'masks'
NAME_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}')


def _svg_rgba(src: Path, px: int):
    """The SVG drawn at px on its longer side, as a Pillow RGBA image (Qt
    renders it here, in the tool, never in Nexus at run time)."""
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PIL import Image
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
    from PyQt6.QtGui import QGuiApplication, QImage, QPainter
    from PyQt6.QtSvg import QSvgRenderer
    _app = QGuiApplication.instance() or QGuiApplication([])    # noqa: F841 (kept alive)
    r = QSvgRenderer(str(src))
    if not r.isValid():
        raise SystemExit(f"{src}: not a readable SVG")
    vb = r.viewBoxF()
    w, h = (px, max(1, round(px * vb.height() / vb.width()))) if vb.width() >= vb.height() \
        else (max(1, round(px * vb.width() / vb.height())), px)
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(0)
    pt = QPainter(img)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(pt, QRectF(0, 0, w, h))
    pt.end()
    buf = QByteArray()
    dev = QBuffer(buf)
    dev.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(dev, 'PNG')
    dev.close()
    return Image.open(io.BytesIO(bytes(buf))).convert('RGBA')


def grey(src: Path, size: int, channel: str | None = None, crop=None,
         autocontrast: bool = False, invert: bool = False, scale: float = 1.0):
    """The mask as a Pillow 'L' image, `size` px on its longer side."""
    from PIL import Image, ImageOps
    src = Path(src)
    if src.suffix.lower() == '.svg':
        # Drawn large enough that the crop still has `size` px to give.
        span = max(crop[2] - crop[0], crop[3] - crop[1]) if crop else 1.0
        img = _svg_rgba(src, min(4096, round(size / max(span, 0.05))))
    else:
        img = Image.open(src)
        img = img.convert('RGBA' if 'A' in img.getbands() else 'RGB')
    if channel is None:
        channel = 'alpha' if img.mode == 'RGBA' else 'luma'
    if crop:
        w, h = img.size
        img = img.crop((round(crop[0] * w), round(crop[1] * h),
                        round(crop[2] * w), round(crop[3] * h)))
    if channel == 'alpha':
        g = img.getchannel('A') if img.mode == 'RGBA' else Image.new('L', img.size, 255)
    else:
        g = img.convert('RGBA')
        bg = Image.new('RGBA', g.size, (0, 0, 0, 255))
        g = Image.alpha_composite(bg, g).convert('L')
    w, h = g.size
    k = size / max(w, h)
    g = g.resize((max(1, round(w * k)), max(1, round(h * k))), Image.Resampling.LANCZOS)
    if autocontrast:
        g = ImageOps.autocontrast(g, cutoff=1)
    if invert:
        g = ImageOps.invert(g)
    if scale != 1.0:
        g = g.point(lambda v: max(0, min(255, round(v * scale))))
    return g


def save(g, path: Path, levels: int = 16, jpg: int | None = None) -> int:
    """Write the grey image: a grey JPEG, or a palette PNG of `levels` greys
    (16 or fewer: 4 bits a pixel). The size in bytes."""
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    if jpg:
        g.save(path, 'JPEG', quality=int(jpg), optimize=True)
        return path.stat().st_size
    levels = max(2, min(256, int(levels)))
    if levels >= 256:
        g.save(path, 'PNG', optimize=True)
        return path.stat().st_size
    step = 255 / (levels - 1)
    idx = g.point(lambda v: round(v / step))
    p = Image.frombytes('P', g.size, idx.tobytes())
    pal = []
    for i in range(levels):
        v = round(i * step)
        pal += [v, v, v]
    p.putpalette(pal)
    p.save(path, 'PNG', optimize=True, bits=4 if levels <= 16 else 8)
    return path.stat().st_size


def _crop(text: str):
    try:
        v = tuple(float(x) for x in text.split(','))
    except ValueError:
        v = ()
    if len(v) != 4 or not (0 <= v[0] < v[2] <= 1 and 0 <= v[1] < v[3] <= 1):
        raise argparse.ArgumentTypeError("X0,Y0,X1,Y1 as fractions, X0 < X1 and Y0 < Y1")
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('src', type=Path)
    ap.add_argument('name', help="the mask's name: assets/masks/<name>.png (or .jpg)")
    ap.add_argument('--size', type=int, default=256)
    ap.add_argument('--channel', choices=('alpha', 'luma'))
    ap.add_argument('--crop', type=_crop)
    ap.add_argument('--levels', type=int, default=16)
    ap.add_argument('--jpg', type=int, metavar='QUALITY')
    ap.add_argument('--autocontrast', action='store_true')
    ap.add_argument('--invert', action='store_true')
    ap.add_argument('--scale', type=float, default=1.0)
    ap.add_argument('--out', type=Path, default=OUT)
    a = ap.parse_args(argv)
    if not NAME_RE.fullmatch(a.name):
        raise SystemExit("name: [a-z0-9-], up to 32 characters")
    g = grey(a.src, a.size, a.channel, a.crop, a.autocontrast, a.invert, a.scale)
    out = a.out / f"{a.name}.{'jpg' if a.jpg else 'png'}"
    other = a.out / f"{a.name}.{'png' if a.jpg else 'jpg'}"
    if other.exists():
        other.unlink()                          # one file per mask name
    n = save(g, out, a.levels, a.jpg)
    print(f"{out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}: "
          f"{g.size[0]}x{g.size[1]}, {n / 1024:.1f} KB", file=sys.stdout)


if __name__ == '__main__':
    main()
