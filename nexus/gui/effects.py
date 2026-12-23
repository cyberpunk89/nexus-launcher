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
- `mask_tile` (w-238): a bundled grey mask (assets/masks: cracks, drips,
  the stone) filled with a theme colour, anchored to an edge or a corner,
  cached per size. Covers, the hero, Theatre's focus card, the drip edge,
  the plaque, Play and the wordmark all draw through it; `texture_tile`'s
  'stone' is the same mask as a tile. `nave_image`: Theatre's nave.

Everything here works on QImage only, never QPixmap or a QObject, so it is
safe on a worker thread (Pitfalls - Qt and PyQt).
"""

from __future__ import annotations

import functools
import json
import math
import random
import threading
from collections import OrderedDict
from pathlib import Path

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPen, QRadialGradient

TEXTURES = ('grain', 'dots', 'tint', 'stone')
# Alpha of each texture at background_strength subtle / full. Quiet paper:
# the full value is still well under what would fight the text.
LEVELS = {'grain': (0.06, 0.11), 'dots': (0.07, 0.13), 'tint': (0.05, 0.09),
          'stone': (0.08, 0.12)}
STONE_SIDE = 320                                # the stone tile, logical px (the mask's own size)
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
    tint:  a flat wash of the partner.
    stone: the grey stone mask (w-238) in the ink; None if it is missing."""
    level = _level(preset, strength)
    if level is None:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    ink, accent, partner = (list(colours) + [None, None, None])[:3]
    accent = accent or ink
    partner = partner or accent
    if preset == 'stone':
        return mask_tile('stone', STONE_SIDE, STONE_SIDE, ink, alpha=level, anchor='fill',
                         dpr=dpr)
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


# --- masks (w-238) -------------------------------------------------------------
# A mask is a grey file in assets/masks (tools/event_masks.py makes them):
# white is full ink. It is read once into Alpha8 and drawn from there, QImage
# only, so a worker may draw it too. A name without a file falls back
# (FALLBACK) or draws nothing: the drip edge is goo's drips until the FreeSVG
# border is dropped in as drip-edge.png; the smoke has no file yet (Theatre's
# fog is painted).

MASK_DIR = Path(__file__).resolve().parents[2] / 'assets' / 'masks'
FALLBACK = {'drip-edge': 'goo', 'smoke': None}
ANCHORS = ('top', 'bottom', 'fill', 'centre', 'top-left', 'top-right', 'bottom-left',
           'bottom-right')
TILE_CAP = 48                                   # drawn tiles kept (LRU)
TILE_BYTES = 24 << 20                           # and at most this many bytes of them
_MASKS: dict = {}                               # name -> Alpha8 QImage, or None (tried)
_TILES: OrderedDict = OrderedDict()
_LOCK = threading.Lock()


def _load_mask(name: str) -> QImage | None:
    for ext in ('png', 'jpg'):
        path = MASK_DIR / f"{name}.{ext}"
        if path.is_file():
            img = QImage(str(path))
            if img.isNull():
                return None
            g = img.convertToFormat(QImage.Format.Format_Grayscale8)
            ptr = g.constBits()
            ptr.setsize(g.sizeInBytes())
            return QImage(bytes(ptr), g.width(), g.height(), g.bytesPerLine(),
                          QImage.Format.Format_Alpha8).copy()
    return None


def _mask(name: str) -> QImage | None:
    """The mask `name` as Alpha8, read once; its fallback's when it has no
    file; None when neither has one."""
    seen = set()
    while name is not None and name not in seen:
        seen.add(name)
        with _LOCK:
            if name not in _MASKS:
                _MASKS[name] = _load_mask(name)
            m = _MASKS[name]
        if m is not None:
            return m
        name = FALLBACK.get(name)
    return None


# --- event pictures (w-283) ------------------------------------------------------
# Finished colour renders in assets/events/<event>/<name>.webp (tools/event_art.py
# makes them). WebP needs Qt's image-formats plugin, which a Linux distro may not
# have installed: None then, and the caller draws its plain piece.

ART_DIR = Path(__file__).resolve().parents[2] / 'assets' / 'events'


@functools.lru_cache(maxsize=16)
def art_image(event: str, name: str, height: int) -> QImage | None:
    """An event's picture, `height` device px high (never enlarged), or None
    when the file or the plugin is missing."""
    img = QImage(str(ART_DIR / event / f'{name}.webp'))
    if img.isNull() or height <= 0:
        return None
    if height < img.height():
        img = img.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


@functools.lru_cache(maxsize=8)
def art_place(event: str, name: str) -> dict | None:
    """What the render tool wrote beside a picture (where its record lies)."""
    try:
        return json.loads((ART_DIR / event / f'{name}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def blood(accent) -> QColor:
    """Dried blood: the accent, darker (the drips' lower end, w-238)."""
    return QColor(accent).darker(157)


def mask_tile(name: str, w: int, h: int, colour, *, alpha: float = 1.0,
              anchor: str = 'top-left', share: float = 1.0, dpr: float = 1.0,
              fade_to: float | None = None, ramp: tuple | None = None) -> QImage | None:
    """The mask `name` filled with `colour` at `alpha`, in a w x h (logical
    px) premultiplied image at `dpr`, clear where the mask isn't. `colour`
    may be a (top, bottom) pair: a vertical gradient (crimson to dried blood). None when the
    mask has no file (and no fallback) or the size is empty. Cached (LRU,
    TILE_CAP tiles and TILE_BYTES); worker-safe.

    anchor  'top' / 'bottom': the mask `share` x h high, repeated along that
            edge (drip edges). 'fill': stretched over the whole tile (the
            stone). 'centre': `share` x the shorter side, centred. A corner
            ('top-right', ...): the mask's centre (the crack's impact) on that
            corner, `share` x the longer side across.
    fade_to radial fade from the anchor point: full to 0.3 x fade_to, gone
            at fade_to (logical px).
    ramp    (start, end) as shares of the width: clear before start, full
            from end (a drip edge that fades in from the middle)."""
    m = _mask(name)
    if m is None or w <= 0 or h <= 0 or anchor not in ANCHORS:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    pair = tuple(QColor(x) for x in colour) if isinstance(colour, (tuple, list)) else None
    c = pair[0] if pair else QColor(colour)
    key = (name, int(w), int(h), tuple(x.rgba() for x in pair) if pair else c.rgba(),
           round(float(alpha), 3), anchor,
           round(float(share), 3), dpr, fade_to, ramp, m.cacheKey())
    with _LOCK:
        hit = _TILES.get(key)
        if hit is not None:
            _TILES.move_to_end(key)
            return hit
    out = QImage(math.ceil(w * dpr), math.ceil(h * dpr),
                 QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    pt = QPainter(out)
    pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.scale(dpr, dpr)
    ratio = m.width() / max(1, m.height())
    if anchor in ('top', 'bottom'):
        mh = max(1.0, h * share)
        mw = mh * ratio
        y = 0.0 if anchor == 'top' else h - mh
        x = 0.0
        while x < w:
            pt.drawImage(QRectF(x, y, mw, mh), m)
            x += mw
        focus = QPointF(w / 2, y)
    elif anchor == 'fill':
        pt.drawImage(QRectF(0, 0, w, h), m)
        focus = QPointF(w / 2, h / 2)
    else:
        side = share * (min(w, h) if anchor == 'centre' else max(w, h))
        if anchor == 'centre':
            focus = QPointF(w / 2, h / 2)
        else:
            focus = QPointF(w if 'right' in anchor else 0, h if 'bottom' in anchor else 0)
        sw, sh = (side, side / ratio) if ratio >= 1 else (side * ratio, side)
        pt.drawImage(QRectF(focus.x() - sw / 2, focus.y() - sh / 2, sw, sh), m)
    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    if fade_to:
        g = QRadialGradient(focus, float(fade_to))
        g.setColorAt(0.0, QColor(0, 0, 0, 255))
        g.setColorAt(0.3, QColor(0, 0, 0, 255))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        pt.fillRect(QRectF(0, 0, w, h), QBrush(g))
    if ramp:
        g = QLinearGradient(w * ramp[0], 0.0, w * max(ramp[1], ramp[0] + 1e-3), 0.0)
        g.setColorAt(0.0, QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QColor(0, 0, 0, 255))
        pt.fillRect(QRectF(0, 0, w, h), QBrush(g))
    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    k = max(0.0, min(1.0, float(alpha)))
    if pair:
        g = QLinearGradient(0.0, 0.0, 0.0, float(h))
        for at, col in ((0.0, pair[0]), (1.0, pair[1])):
            col = QColor(col)
            col.setAlphaF(k * col.alphaF())
            g.setColorAt(at, col)
        pt.fillRect(QRectF(0, 0, w, h), QBrush(g))
    else:
        ink = QColor(c)
        ink.setAlphaF(k * c.alphaF())
        pt.fillRect(QRectF(0, 0, w, h), ink)
    pt.end()
    out.setDevicePixelRatio(dpr)
    with _LOCK:
        _TILES[key] = out
        total = sum(t.sizeInBytes() for t in _TILES.values())
        while len(_TILES) > 1 and (len(_TILES) > TILE_CAP or total > TILE_BYTES):
            total -= _TILES.popitem(last=False)[1].sizeInBytes()
    return out


# --- the nave (Vespers' Theatre backdrop, w-238) --------------------------------
# One still image, baked on the worker and drawn through GradientBackground's
# record layer (at its RECORD_ALPHA, so the strengths below are about 2.5x
# what shows): a faded rose window with lit cracks top right, candelabras with
# a candle glow in the bottom corners, a raven high at each side, one band of
# painted fog low down (the Kenney smoke, when it lands as masks/smoke.png, is
# for a moving fog later), and the middle left clear for the titles and cards.

NAVE = {'rose': 0.34, 'cracks': 0.34, 'candle': 0.62, 'raven': 0.5, 'glow': 0.30, 'fog': 0.11}
NAVE_CANDLE_H, NAVE_RAVEN_H = 0.10, 0.075     # shares of the height
NAVE_HINT = 0.05                              # the hint bar's share of the height, kept clear
NAVE_RAVEN_Y = 0.12                           # under the top bar, above the nav row


def nave_image(w: int, h: int, colours, dpr: float = 1.0, seed: int = 11) -> QImage | None:
    """The nave, w x h logical px at `dpr`, premultiplied ARGB, clear where
    nothing is drawn. `colours`: (ink, accent) as names Qt reads. None for an
    empty size. Worker-safe (QImage only, masks through mask_tile)."""
    if w <= 0 or h <= 0:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    ink, accent = QColor(colours[0]), QColor(colours[1])
    out = QImage(math.ceil(w * dpr), math.ceil(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    pt = QPainter(out)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    pt.scale(dpr, dpr)

    def glow(cx, cy, r, colour, a):
        g = QRadialGradient(QPointF(cx, cy), r)
        c0, c1 = QColor(colour), QColor(colour)
        c0.setAlphaF(a)
        c1.setAlphaF(0.0)
        g.setColorAt(0.0, c0)
        g.setColorAt(1.0, c1)
        pt.fillRect(QRectF(cx - r, cy - r, 2 * r, 2 * r), QBrush(g))

    # The rose window, high on the right, half out of the top edge.
    side = round(h * 0.66)
    rx, ry = round(w * 0.74 - side / 2), round(-h * 0.10)
    rose = mask_tile('rose-window', side, side, ink, alpha=NAVE['rose'], anchor='centre',
                     fade_to=side * 0.56, dpr=dpr)
    if rose is not None:
        pt.drawImage(QPointF(rx, ry), rose)
    cracks = mask_tile('crack-dense', side, side, accent, alpha=NAVE['cracks'], anchor='centre',
                       share=1.25, fade_to=side * 0.5, dpr=dpr)
    if cracks is not None:
        pt.drawImage(QPointF(rx, ry), cracks)
    glow(rx + side * 0.5, ry + side * 0.5, side * 0.42, accent, NAVE['glow'] * 0.5)
    # Candelabras low in the bottom corners, just above the hint bar, a
    # candle glow behind each; a raven high at each side edge, under the top
    # bar and above the nav row, facing in. Both stay out of the nav, its
    # labels and the focused row (Ribbon and Tabs, 1280 x 800 to 1920 x 1080).
    ch = round(h * NAVE_CANDLE_H)
    rv = round(h * NAVE_RAVEN_H)
    for side_, flip in ((0, False), (1, True)):
        x = w * 0.012 if not side_ else w * 0.988 - ch
        y = h * (1 - NAVE_HINT) - ch
        glow(x + ch * 0.5, y + ch * 0.18, ch * 1.1, accent, NAVE['glow'])
        cand = mask_tile('candelabra', ch, ch, ink, alpha=NAVE['candle'], anchor='fill', dpr=dpr)
        if cand is not None:
            pt.drawImage(QPointF(x, y), cand)
        raven = mask_tile('raven', rv, rv, ink, alpha=NAVE['raven'], anchor='fill', dpr=dpr)
        if raven is not None:
            px, py = (w * 0.02 if not flip else w * 0.98 - rv), h * NAVE_RAVEN_Y
            pt.save()
            if flip:                                   # facing in, towards the middle
                pt.translate(px + rv, py)
                pt.scale(-1, 1)
                pt.drawImage(QPointF(0, 0), raven)
            else:
                pt.drawImage(QPointF(px, py), raven)
            pt.restore()
    # One band of fog, low down, baked (it doesn't drift).
    rnd = random.Random(seed)
    for _ in range(9):
        rw, rh = rnd.uniform(w * 0.15, w * 0.32), rnd.uniform(h * 0.05, h * 0.11)
        cx, cy = rnd.uniform(0, w), rnd.uniform(h * 0.62, h * 0.95)
        g = QRadialGradient(QPointF(cx, cy), rw)
        c0, c1 = QColor(ink), QColor(ink)
        c0.setAlphaF(NAVE['fog'])
        c1.setAlphaF(0.0)
        g.setColorAt(0.0, c0)
        g.setColorAt(1.0, c1)
        pt.save()
        pt.translate(cx, cy)
        pt.scale(1.0, rh / rw)
        pt.translate(-cx, -cy)
        pt.fillRect(QRectF(cx - rw, cy - rw, 2 * rw, 2 * rw), QBrush(g))
        pt.restore()
    # The middle stays clear: the titles and the cards sit there.
    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    hole = QRadialGradient(QPointF(w * 0.42, h * 0.5), max(w, h) * 0.30)
    hole.setColorAt(0.0, QColor(0, 0, 0, 255))
    hole.setColorAt(0.55, QColor(0, 0, 0, 200))
    hole.setColorAt(1.0, QColor(0, 0, 0, 0))
    pt.fillRect(QRectF(0, 0, w, h), QBrush(hole))
    pt.end()
    out.setDevicePixelRatio(dpr)
    return out
