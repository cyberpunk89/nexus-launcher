"""Theme event effects (w-223): one engine, thin adapters.

- `effect_mode`: the gate every effect goes through (none / still / run);
  `snow.snow_mode` is this, for snow.
- `screen_image`: the subtle cover screen, a 45° dot tile multiplied over
  the art (ArtCache's worker and the details hero apply it).
- `texture_tile`: the background textures (grain / dots / tint) as one small
  tile, baked once into GradientBackground's cached base.
- `record_image` / `record_place` (w-225): Theatre's "pressed record, setting
  sun" backdrop, the focused game's art pressed into grooves in two inks
  with a sun label; rendered on the worker, placed by RecordBackdrop.

Everything here works on QImage only, never QPixmap or a QObject, so it is
safe on a worker thread (Pitfalls - Qt and PyQt).
"""

from __future__ import annotations

import math
import random

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QPainter, QPen

TEXTURES = ('grain', 'dots', 'tint')
# Alpha of each texture at background_strength subtle / full. Quiet paper:
# the full value is still well under what would fight the text.
LEVELS = {'grain': (0.06, 0.11), 'dots': (0.07, 0.13), 'tint': (0.05, 0.09)}
SCREEN = {'off': None, 'subtle': 0.25}          # cover_screen knob -> strength
GRAIN_SIDE = 128                                # grain tile, logical px
DOT_STEP = 6                                    # dots tile: half its side, logical px


def effect_mode(on: bool, awake: bool, *, motion: bool, glow: float, contrast: bool) -> str:
    """'none': not shown (off, Glow off, High contrast). 'still': painted
    once, no timer (reduced or no motion, or the host is not awake). 'run':
    it may move."""
    if not on or glow <= 0 or contrast:
        return 'none'
    return 'run' if motion and awake else 'still'


# --- cover screen -------------------------------------------------------------

def _dot_lattice(pt: QPainter, a: float, r: float):
    """Dots on a 45° lattice in a 2a x 2a tile: the corners and the centre
    (a square grid turned 45°, spacing a·√2), so the tile repeats seamlessly."""
    for cx, cy in ((0, 0), (2 * a, 0), (0, 2 * a), (2 * a, 2 * a), (a, a)):
        pt.drawEllipse(QPointF(cx, cy), r, r)


def _screen_tile(strength: float, dot: int) -> QImage:
    side = 2 * dot
    tile = QImage(side, side, QImage.Format.Format_RGB32)
    tile.fill(QColor(255, 255, 255))
    v = max(0, min(255, round(255 * (1 - strength))))
    pt = QPainter(tile)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setPen(Qt.PenStyle.NoPen)
    pt.setBrush(QColor(v, v, v))
    _dot_lattice(pt, dot, dot / math.sqrt(math.pi))      # half the area inked
    pt.end()
    return tile


def screen_image(img: QImage, strength: float | None, dot: int = 4, angle: int = 45) -> QImage:
    """`img` with a halftone screen multiplied over it: dot cores darken by
    `strength` (0.25 = the subtle screen), the paper between them stays.
    Off (None or 0): `img` itself. A new QImage otherwise; worker-safe.
    `angle` is fixed at 45° (the lattice); kept in the signature for intent."""
    if not strength or strength <= 0 or img is None or img.isNull():
        return img
    out = img.convertToFormat(QImage.Format.Format_RGB32
                              if not img.hasAlphaChannel()
                              else QImage.Format.Format_ARGB32_Premultiplied)
    tile = _screen_tile(min(1.0, float(strength)), max(2, int(dot)))
    pt = QPainter(out)
    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    pt.fillRect(out.rect(), QBrush(tile))
    if out.hasAlphaChannel():                 # Multiply makes it opaque: the alpha back
        pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        pt.drawImage(0, 0, img)
    pt.end()
    return out


# --- background textures ------------------------------------------------------

def _level(preset: str, strength: str) -> float | None:
    levels = LEVELS.get(preset)
    if levels is None or strength not in ('subtle', 'full'):
        return None
    return levels[0] if strength == 'subtle' else levels[1]


def texture_tile(preset: str, strength: str, colours, dpr: float = 1.0,
                 seed: int = 7) -> QImage | None:
    """One repeating tile of a background texture, premultiplied ARGB, to be
    filled over the base once (GradientBackground bakes it). `colours`:
    (ink, accent, partner) as names Qt reads. None for 'off', 'none', snow
    (its own layer) or an unknown value. Worker-safe (QImage only).

    grain: seeded noise (randbytes into Alpha8) in the ink colour.
    dots:  a 45° dot lattice in the accent.
    tint:  a flat wash of the partner."""
    level = _level(preset, strength)
    if level is None:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    ink, accent, partner = (list(colours) + [None, None, None])[:3]
    accent = accent or ink
    partner = partner or accent
    if preset == 'grain':
        side = -(-round(GRAIN_SIDE * dpr) // 4) * 4    # Alpha8 rows 4-byte aligned (dpr 1.1)
        top = round(255 * level)
        raw = random.Random(seed).randbytes(side * side)
        alpha = raw.translate(bytes(b * top // 255 for b in range(256)))
        mask = QImage(alpha, side, side, side, QImage.Format.Format_Alpha8).copy()
        out = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(QColor(ink))
        pt = QPainter(out)
        pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        pt.drawImage(0, 0, mask)
        pt.end()
    elif preset == 'dots':
        a = DOT_STEP * dpr
        side = round(2 * a)
        out = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        c = QColor(accent)
        c.setAlphaF(level)
        pt = QPainter(out)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(c)
        _dot_lattice(pt, side / 2, 1.1 * dpr)
        pt.end()
    else:                                       # tint
        side = round(8 * dpr)
        out = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        c = QColor(partner)
        c.setAlpha(round(255 * level))
        out.fill(c)
    out.setDevicePixelRatio(dpr)
    return out


# --- the pressed record (w-225) -----------------------------------------------

RECORD_LABEL = 0.34          # the sun label's diameter, as a share of the record's
RECORD_GROOVES = 48          # grooves from the label's edge to the rim, about
RECORD_PRESS = 0.38          # how much a groove darkens the art before the threshold
RECORD_LEVEL = 0.6           # the art's mean is set to this: lands light, grooves dark


def _mean_grey(img: QImage) -> float:
    """The image's mean lightness, 0..1 (Qt averages it down to one pixel)."""
    one = img.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    return one.pixelColor(0, 0).lightnessF() if not one.isNull() else 0.5


def record_image(art: QImage | None, size: int, inks, field, label: float = RECORD_LABEL,
                 crop_h: int | None = None, dpr: float = 1.0) -> QImage:
    """The record, `size` device px across, premultiplied ARGB, clear outside
    the disc. Worker-safe (QImage only, no fonts).

    The art (cover-cropped; None: a flat grey) is levelled to its own mean,
    pressed into concentric grooves (each groove darkens it a little), then
    cut to two inks at the midpoint: light areas take the lighter of `inks`,
    dark ones the darker, and mid tones split into rings. The sun label
    (`label` x size across, in `field`) sits in the centre. `crop_h` keeps
    only the top rows (the part above the window's bottom edge)."""
    size = max(8, int(size))
    c1, c2 = QColor(inks[0]), QColor(inks[1])
    light, dark = (c1, c2) if c1.lightnessF() >= c2.lightnessF() else (c2, c1)
    canvas = QImage(size, size, QImage.Format.Format_RGB32)
    canvas.fill(QColor.fromRgbF(RECORD_LEVEL, RECORD_LEVEL, RECORD_LEVEL))
    pt = QPainter(canvas)
    if art is not None and not art.isNull():
        a = art.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                       Qt.TransformationMode.SmoothTransformation)
        pt.drawImage((size - a.width()) // 2, (size - a.height()) // 2, a)
        pt.end()
        # Level to the art's own mean, so a dark or a pale cover still splits
        # into both inks: Multiply pulls a light mean down, Screen lifts a dark one.
        m = min(0.98, max(0.02, _mean_grey(canvas)))
        pt = QPainter(canvas)
        t = RECORD_LEVEL
        if m > t:
            v = round(255 * t / m)
            pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        else:
            v = round(255 * (1 - (1 - t) / (1 - m)))
            pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        pt.fillRect(canvas.rect(), QColor(v, v, v))
        pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    # The grooves: dark rings between the lands, from the label to the rim.
    pitch = max(3.0, size * (0.5 - label / 2) / RECORD_GROOVES)
    groove = QColor(0, 0, 0, round(255 * RECORD_PRESS))
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(groove)
    pen.setWidthF(pitch * 0.5)
    pt.setPen(pen)
    c = QPointF(size / 2, size / 2)
    r = size * label / 2 + pitch / 2
    while r < size / 2:
        pt.drawEllipse(c, r, r)
        r += pitch
    pt.end()
    # Two inks: a hard cut at the midpoint (Mono's threshold: index 0 is the
    # light side, 1 the dark), then coloured through the table.
    mono = canvas.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(
        QImage.Format.Format_Mono, Qt.ImageConversionFlag.ThresholdDither)
    mono.setColorTable([light.rgba(), dark.rgba()])
    pressed = mono.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    out = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    pt = QPainter(out)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setPen(Qt.PenStyle.NoPen)
    pt.setBrush(QBrush(pressed))
    pt.drawEllipse(QRectF(0, 0, size, size))
    lr = size * label / 2
    if lr > 0:
        pt.setBrush(QColor(field))                                 # the sun label
        pt.drawEllipse(c, lr, lr)
        pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        pt.drawEllipse(c, max(1.0, size * 0.012), max(1.0, size * 0.012))   # the spindle hole
    pt.end()
    if crop_h is not None and 0 < crop_h < size:
        out = out.copy(0, 0, size, int(crop_h))
    out.setDevicePixelRatio(max(1.0, float(dpr or 1.0)))
    return out


def record_place(mode: str, w: int, h: int, horizon: int) -> QRect | None:
    """Where the record sits in a w x h window (logical px), as its square.

    'ribbon': the setting sun, centred, its centre on `horizon` (the hint
    bar's top), so the label is half set behind the bar.
    'tabs' (C Record): a large record to the right, its centre a little
    below the middle, cut by the right edge."""
    if w <= 0 or h <= 0:
        return None
    if mode == 'tabs':
        r = round(h * 0.46)
        cx, cy = round(w * 0.86), max(r, round(h * 0.56))
    else:
        r = round(min(w * 0.36, h * 0.62))
        cx, cy = w // 2, int(horizon)
    return QRect(cx - r, cy - r, 2 * r, 2 * r)
