"""Snowfall (w-177) for the Festive and Frost looks: a transparent, click-through
layer over the Stage's art (desk Home) and over Theatre's content.

`snow_mode` is the gate (none / still / run). The flake model is plain
numbers (`flake_field`, `advance`, `dirty_rects`) so it tests without a
window. `SnowLayer` owns everything else: its timer (a child of the layer,
15 frames a second, only while mode is 'run'), the sprites, the dirty region
and its size. The window never reaches in: it computes whether the host is
awake and calls `set_mode`.
"""

from __future__ import annotations

import math
import random
import time

from PyQt6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QRadialGradient, QRegion
from PyQt6.QtWidgets import QWidget

from . import effects
from .theme import P, R

MAX_FLAKES = 90
AREA_PER_FLAKE = 18000          # px² of layer per flake
TICK_MS = 66                    # 15 frames a second, like the live ribbon
HALO = 1.8                      # the soft sprite's radius, in flake radii
BUCKETS = 4                     # sprite sizes cached per colour and dpr
R_MIN, R_MAX = 0.8, 3.2


def snow_mode(on: bool, awake: bool, *, motion: bool, glow: float, contrast: bool) -> str:
    """'none': hidden (snow off, Glow off, High contrast). 'still': painted
    once, no timer (reduced motion, or the host is not awake). 'run': falls.
    The shared gate of the effects engine (w-223), for snow."""
    return effects.effect_mode(on, awake, motion=motion, glow=glow, contrast=contrast)


class Flake:
    __slots__ = ('x', 'y', 'r', 'a', 'v', 'amp', 'ph', 'rate')

    def __init__(self, x, y, r, a, v, amp, ph, rate):
        self.x, self.y, self.r, self.a, self.v = x, y, r, a, v
        self.amp, self.ph, self.rate = amp, ph, rate


def _flake(rng: random.Random, w: float, y: float) -> Flake:
    depth = rng.random()                                  # 0 far, 1 near
    return Flake(rng.random() * w, y, R_MIN + depth * (R_MAX - R_MIN), 0.25 + depth * 0.5,
                 10 + depth * 30, 4 + rng.random() * 10, rng.random() * math.tau,
                 0.4 + rng.random() * 0.8)


def flake_field(w: int, h: int, seed: int = 11) -> list[Flake]:
    n = min(MAX_FLAKES, max(0, w * h // AREA_PER_FLAKE))
    rng = random.Random(seed)
    return [_flake(rng, w, rng.random() * h) for _ in range(n)]


def draw_x(f: Flake) -> float:
    return f.x + f.amp * math.sin(f.ph)


def positions(flakes) -> list[tuple[float, float]]:
    return [(draw_x(f), f.y) for f in flakes]


def advance(flakes, dt: float, w: int, h: int, rng: random.Random | None = None,
            floor: float | None = None):
    """Fall and sway; a flake past the floor (the bottom, by default) comes
    back above the top at a fresh x."""
    rng = rng or random
    floor = h if floor is None else floor
    for f in flakes:
        f.y += f.v * dt
        f.ph += f.rate * dt
        if f.y > floor:
            f.y = -f.r * HALO - rng.random() * 20
            f.x = rng.random() * w


def _box(x: float, y: float, r: float) -> QRect:
    m = r * HALO + 2
    return QRect(int(x - m), int(y - m), int(2 * m) + 1, int(2 * m) + 1)


def dirty_rects(old, flakes) -> list[QRect]:
    """What changed: per flake the old and new boxes united (one small rect),
    or both apart when it jumped back to the top. Add these to a QRegion;
    never take their bounding rect."""
    out = []
    for (ox, oy), f in zip(old, flakes):
        nx_, ny = draw_x(f), f.y
        r = _box(ox, oy, f.r).united(_box(nx_, ny, f.r))
        if r.height() > 120:                              # respawned: two spots
            out += [_box(ox, oy, f.r), _box(nx_, ny, f.r)]
        else:
            out.append(r)
    return out


class SnowLayer(QWidget):
    """Snow over its host (a child sized to it). Interface: `set_mode`."""

    def __init__(self, host: QWidget, fade: float = 0.0, clip: bool = False, seed: int = 11):
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._host, self._fade, self._clip, self._seed = host, fade, clip, seed
        self._mode = 'none'
        self._flakes: list[Flake] = []
        self._rng = random.Random(seed + 1)
        self._last = 0.0
        self._sprites: dict = {}
        self._sprite_key = None
        self._timer = QTimer(self)                        # runs only in 'run'
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.hide()

    # -- the one way in ---------------------------------------------------
    def set_mode(self, mode: str):
        if mode not in ('none', 'still', 'run'):
            mode = 'none'
        was = self._mode
        self._mode = mode
        if mode == 'none':
            self._timer.stop()
            self.hide()
            return
        if not self._flakes:
            self._rebuild()
        if not self.isVisible():                          # raised once, when it appears
            self.setGeometry(self._host.rect())
            self.show()
            self.raise_()
        if mode == 'run':
            if not self._timer.isActive():
                self._last = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()
            if was != 'still':
                self.update()

    # -- model -------------------------------------------------------------
    def _rebuild(self):
        self._flakes = flake_field(self.width(), self.height(), self._seed)

    def _floor(self) -> float:
        """Where flakes end: alpha is 0 there. The bottom, or on the Stage
        (fade) 60 % down, above the Continue row."""
        return self.height() * (1 - self._fade)

    def _resized(self):
        ow, oh = self.width(), self.height()
        self.setGeometry(self._host.rect())
        w, h = self.width(), self.height()
        n = min(MAX_FLAKES, max(0, w * h // AREA_PER_FLAKE))
        if n != len(self._flakes) or not ow or not oh:
            self._rebuild()
            return
        for f in self._flakes:                            # same flakes, scaled
            f.x *= w / ow
            f.y *= h / oh

    def eventFilter(self, obj, ev):
        if obj is self._host and ev.type() == QEvent.Type.Resize:
            self._resized()
        return False

    def _tick(self):
        if not self.isVisible() or self._mode != 'run':
            self._timer.stop()
            return
        now = time.monotonic()
        dt = min(0.5, now - self._last)
        self._last = now
        old = positions(self._flakes)
        advance(self._flakes, dt, self.width(), self.height(), self._rng, self._floor())
        reg = QRegion()
        for r in dirty_rects(old, self._flakes):
            reg += r
        self.update(reg)

    # -- paint -------------------------------------------------------------
    def _sprite(self, bucket: int) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = (P['snow'], dpr)
        if key != self._sprite_key:                       # the look changed: start over
            self._sprites, self._sprite_key = {}, key
        pm = self._sprites.get(bucket)
        if pm is None:
            r = (R_MIN + (bucket + 0.5) * (R_MAX - R_MIN) / BUCKETS) * HALO
            side = int(math.ceil(r * 2)) + 2
            pm = QPixmap(int(side * dpr), int(side * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            c = QColor(P['snow'])
            g = QRadialGradient(QPointF(side / 2, side / 2), r)
            g.setColorAt(0.0, c)
            c2 = QColor(c)
            c2.setAlphaF(0.0)
            g.setColorAt(1.0, c2)
            pt = QPainter(pm)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing)
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(g)
            pt.drawEllipse(QPointF(side / 2, side / 2), r, r)
            pt.end()
            self._sprites[bucket] = pm
        return pm

    def paintEvent(self, ev):
        pt = QPainter(self)
        if self._clip:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), R['panel'], R['panel'])
            pt.setClipPath(path)
        floor = self._floor()
        fade_from = floor * 0.5 if self._fade else None
        area = ev.rect()
        for f in self._flakes:
            x, y = draw_x(f), f.y
            if not area.intersects(_box(x, y, f.r)):
                continue
            alpha = f.a
            if y >= floor and self._fade:
                continue                                  # nothing below the floor
            if fade_from is not None and y > fade_from:
                alpha *= max(0.0, 1 - (y - fade_from) / (floor - fade_from))
            if alpha <= 0.01:
                continue
            b = min(BUCKETS - 1, int((f.r - R_MIN) / (R_MAX - R_MIN) * BUCKETS))
            pm = self._sprite(b)
            pt.setOpacity(alpha)
            pt.drawPixmap(QPointF(x - pm.width() / pm.devicePixelRatio() / 2,
                                  y - pm.height() / pm.devicePixelRatio() / 2), pm)
        pt.end()
