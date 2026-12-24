"""Small reusable widgets and helpers: labels, flow layout, toasts, banners."""

import json
import re
import shlex
import shutil
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import (pyqtSignal, QEasingCurve, QEvent, QObject, QPoint, QPointF, QProcess,
    QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation)
from PyQt6.QtGui import (QBrush, QColor, QFont, QIcon, QImage, QLinearGradient, QPainter, QPen,
    QPixmap, QRadialGradient)
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QBoxLayout, QCheckBox, QComboBox, QFrame,
    QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from nexus import paths as NX, platform

from .common import alive, ICON_PATH
from .grid_flow import Card, flow
from .jobs import in_thread
from . import effects, motion
from .theme import FONTS, G, GLYPHS, GRAD, LOOK, MS, P, PAL, pill, pill_qss, SP


class PopupRounder(QObject):
    """Menus and combo drop-downs are top-level windows; their QSS
    radius only shows if the window itself is translucent (otherwise the
    square window background paints the corners). Set that as each one is
    polished, before its native surface exists; on Windows also drop the
    system's square shadow, which would frame the rounded corners."""
    # Not tooltips: a translucent QTipLabel can come up as its own black window
    # under niri/Wayland instead of a popup.
    POPUPS = ('QComboBoxPrivateContainer',)

    def eventFilter(self, obj, ev):
        if ev.type() != QEvent.Type.Polish:     # every event in the app passes here
            return False
        self._round(obj)
        return False

    def _round(self, obj):
        if isinstance(obj, QWidget) and obj.isWindow() \
                and (isinstance(obj, QMenu) or obj.metaObject().className() in self.POPUPS) \
                and not obj.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            obj.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            if platform.SQUARE_POPUP_SHADOW:
                obj.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)

    def install(self, app: QApplication):
        """Start filtering, catching up on popups already polished (none is
        on screen yet). Installed once the main window is built: every event
        passes an app-wide filter, and building the window is ~100k of them."""
        for w in app.topLevelWidgets():
            if w.testAttribute(Qt.WidgetAttribute.WA_WState_Polished) \
                    and not w.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
                self._round(w)
        app.installEventFilter(self)


class GradientBackground(QWidget):
    paints_backdrop = True              # motion.settle_in paints this behind a new page
    """Paints `effect.gradient.bg`: soft radial glows over the base colour.

    QSS carries only one background per widget, so the layered gradient is
    painted directly. Everything above it uses transparent backgrounds so this
    shows through, which is also how the translucent-card look is achieved
    without a real backdrop blur (Qt has no `backdrop-filter`).

    The main glow takes on a tint (the featured game's dominant colour) and
    cross-fades when it changes — an event-driven animation, never a
    per-frame loop, since repainting this repaints the whole window.

    Theatre adds a wash (`set_wash`, w-65): a low, wide pool of the same tint
    along the bottom. Light themes get a fainter, less saturated one so Dawn
    stays cream. Glow Off paints neither.

    Theatre's Ribbon layout adds the ribbon (`set_ribbon`, w-108): a sheet of
    light in the tint across the lower part of the window. It moves only
    when you move (`ribbon_step`): a child timer runs for that one glide and
    updates only the band (the lower 70%; the Theatre widgets over it
    repaint inside that rect too), then stops. Still under reduced motion, Glow Off
    and High contrast, or when asked for.

    Classic colours (`classic`, w-110) swap the ribbon's colour for the
    month's hue at the hour's brightness, and `ribbon_marks` drifts a few
    outlined marks over the band for MARKS_MS: one child timer, band only,
    stopped when the time is up.

    'live' (w-110) drifts the waves on its own: `_live_timer` (LIVE_TICK) runs
    only while `_live_runs()`: the mode is live, the window says it is awake
    (`set_ribbon_awake`: Theatre's Ribbon shown, app active, no game, no
    screensaver, no page over it), motion is on, Glow is on and High
    contrast is off. Otherwise it is stopped, not skipping, and the ribbon
    is still. Each tick updates the band only.

    A theme event's texture (`set_layer`, w-223: grain, dots or a tint) is
    baked into the cached base with the fixed glows, so it costs nothing
    per frame; the plain and the textured base are both kept, so going
    from Home to another page and back does not bake again.

    Theatre's pressed record (`set_record`, w-225) is a placed image over
    the glows: RecordBackdrop renders it on the worker; here it is only
    drawn, and cross-fades (one QVariantAnimation, no timer of its own)
    from the old one: two cached draws per paint while it fades, one after.
    """

    WASH_SIZE = (64, 36)          # painted this small and scaled up: it's all blur anyway
    RIBBON_TOP = 0.30             # the ribbon's band: this far down to the bottom
    RIBBON_MS = 600               # one glide
    RIBBON_TICK = 33              # ms between its frames
    RIBBON_STEP = 0.35            # phase moved per step
    MARKS_MS = 4000               # how long the marks drift
    LIVE_TICK = 66                # 'live': 15 frames a second
    LIVE_SPEED = 0.25             # phase per second
    RECORD_ALPHA = (0.40, 0.30)   # the record over the base: dark, light themes

    def __init__(self):
        super().__init__()
        self._tint = QColor(P['accent'])
        self._from = QColor(self._tint)
        self._to = QColor(self._tint)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim.valueChanged.connect(self._step)
        self._base: tuple | None = None          # (key, pixmap): the layers that don't fade
        self._bases: dict = {}                   # the last two bases (plain and textured)
        self.layer: tuple | None = None          # (texture, strength) or None (w-223)
        self.wash = False
        self._wash_pm: tuple | None = None       # (key, small pixmap)
        self.ribbon = 'off'                      # 'off', 'still' or 'input' (w-108)
        self._phase = 1.3                        # where the ribbon's waves are
        self._glide = (1.3, 1.3, 0.0)            # from, to, started (monotonic s)
        self._ribbon_img: tuple | None = None    # (key, half-size image)
        self._ribbon_timer = QTimer(self)        # runs only during a glide
        self._ribbon_timer.setInterval(self.RIBBON_TICK)
        self._ribbon_timer.timeout.connect(self._ribbon_tick)
        self.classic = False                     # Classic colours (w-110)
        self._marks: list | None = None          # the marks drifting now (specs)
        self._marks_t0 = 0.0
        self._marks_timer = QTimer(self)         # runs only while they drift
        self._marks_timer.setInterval(self.RIBBON_TICK)
        self._marks_timer.timeout.connect(self._marks_tick)
        self._awake = False                      # the window's say-so for 'live'
        self._live_last = 0.0
        self._live_timer = QTimer(self)          # runs only while _live_runs()
        self._live_timer.setInterval(self.LIVE_TICK)
        self._live_timer.timeout.connect(self._live_tick)
        self.record: tuple | None = None         # (QImage, QRect): the record shown (w-225)
        self._rec_old: tuple | None = None       # the one fading out under it
        self._rec_t = 1.0
        self._rec_anim = QVariantAnimation(self)
        self._rec_anim.setStartValue(0.0)
        self._rec_anim.setEndValue(1.0)
        self._rec_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._rec_anim.valueChanged.connect(self._rec_step)
        self._rec_anim.finished.connect(lambda: self._rec_step(1.0))

    def set_record(self, img: QImage | None, rect: QRect | None, fade_ms: int = 0):
        """Theatre's record (w-225): `img` at `rect` (logical px; the image
        may be cut short at the bottom), or None. With `fade_ms` the old one
        cross-fades out under it; 0 switches at once."""
        new = (img, QRect(rect)) if img is not None and rect is not None else None
        old = self.record
        if new is None and old is None:
            return
        if new is not None and old is not None and new[1] == old[1] \
                and new[0].cacheKey() == old[0].cacheKey():
            return                               # the same record: nothing to fade
        self._rec_anim.stop()
        self.record = new
        self._rec_old = old if fade_ms > 0 and old is not None and old is not new else None
        dirty = QRect()
        for r in (old, new):
            if r is not None:
                dirty = dirty.united(r[1])
        if fade_ms > 0:
            self._rec_t = 0.0
            ms = int(fade_ms)                    # already anim_ms(MS['record'], 'fade') from the caller
            self._rec_anim.setDuration(ms)
            self._rec_anim.start()
        else:
            self._rec_t = 1.0
        self.update(dirty.intersected(self.rect()))

    def _rec_step(self, t):
        self._rec_t = float(t)
        if self._rec_t >= 1.0:
            self._rec_old = None
        dirty = QRect()
        for r in (self._rec_old, self.record):
            if r is not None:
                dirty = dirty.united(r[1])
        if not dirty.isNull():
            self.update(dirty.intersected(self.rect()))

    def _paint_record(self, pt: QPainter, clip: QRect):
        """The kept images, nothing rendered: the old one fading out, the
        new one fading in."""
        a = self.RECORD_ALPHA[1 if LOOK['light'] else 0]
        for rec, k in ((self._rec_old, 1.0 - self._rec_t), (self.record, self._rec_t)):
            if rec is None or k <= 0 or not rec[1].intersects(clip):
                continue
            pt.setOpacity(a * k)
            pt.drawImage(QPointF(rec[1].topLeft()), rec[0])
        pt.setOpacity(1.0)

    def set_ribbon(self, mode: str, classic: bool = False):
        """Theatre's Ribbon layout: 'off' (none), 'still', 'input' (it
        glides a little with each move) or 'live'; with Classic colours or
        without."""
        mode = mode if mode in ('still', 'input', 'live') else 'off'
        if mode != self.ribbon or classic != self.classic:
            self.ribbon = mode
            self.classic = classic
            self._ribbon_timer.stop()
            if mode == 'off' or not classic:
                self._stop_marks()
            self.update()
        self._sync_live()

    def set_ribbon_awake(self, on: bool):
        """Whether the window is in a state where 'live' may move: see the
        class docstring."""
        self._awake = bool(on)
        self._sync_live()

    def _live_runs(self) -> bool:
        return self.ribbon == 'live' and self._awake and anim_ms(1) > 0 \
            and LOOK['glow'] > 0 and not LOOK['contrast']

    def _sync_live(self):
        if self._live_runs():
            if not self._live_timer.isActive():
                self._live_last = time.monotonic()
                self._live_timer.start()
        else:
            self._live_timer.stop()

    def _live_tick(self):
        if not self._live_runs():
            self._live_timer.stop()
            return
        now = time.monotonic()
        self._phase += self.LIVE_SPEED * min(0.5, now - self._live_last)
        self._live_last = now
        self.update(self._ribbon_band().toAlignedRect())

    def ribbon_marks(self):
        """A few outlined marks drift over the band for a moment (Classic
        colours just turned on). Not under reduced motion, Glow Off or High
        contrast."""
        if self.ribbon == 'off' or not self.classic or not self._marks_ok():
            return
        self._marks = mark_specs(time.time_ns())
        self._marks_t0 = time.monotonic()
        self._marks_timer.start()
        self.update(self._ribbon_band().toAlignedRect())

    def _marks_ok(self) -> bool:
        return anim_ms(1) > 0 and LOOK['glow'] > 0 and not LOOK['contrast']

    def _stop_marks(self):
        self._marks_timer.stop()
        if self._marks is not None:
            self._marks = None
            self.update(self._ribbon_band().toAlignedRect())

    def _marks_t(self) -> float:
        return (time.monotonic() - self._marks_t0) * 1000 / self.MARKS_MS

    def _marks_tick(self):
        if self._marks is None or self._marks_t() >= 1.0 or not self._marks_ok():
            self._stop_marks()
            return
        self.update(self._ribbon_band().toAlignedRect())

    def _ribbon_color(self) -> QColor:
        """The ribbon's colour: the tint's, or with Classic colours the
        month's hue at the hour's brightness."""
        light = LOOK['light']
        return classic_color(datetime.now(), light) if self.classic \
            else ribbon_color(self._tint, light)

    def ribbon_moves(self) -> bool:
        """Whether a move glides the ribbon: 'input', with motion on, a glow,
        and not High contrast."""
        return self.ribbon == 'input' and anim_ms(1) > 0 and LOOK['glow'] > 0 \
            and not LOOK['contrast']

    def ribbon_step(self, d: int = 1):
        """A move in the Ribbon: the waves glide a step in that direction. A
        step during a glide carries on from where it is (a held key)."""
        if not self.ribbon_moves():
            return
        self._glide = (self._phase, self._glide[1] + self.RIBBON_STEP * (1 if d >= 0 else -1),
                       time.monotonic())
        if not self._ribbon_timer.isActive():
            self._ribbon_timer.start()

    def _ribbon_tick(self):
        a, b, t0 = self._glide
        t = min(1.0, (time.monotonic() - t0) * 1000 / max(1, anim_ms(self.RIBBON_MS)))
        self._phase = a + (b - a) * QEasingCurve(QEasingCurve.Type.OutCubic).valueForProgress(t)
        if t >= 1.0:
            self._phase = b
            self._ribbon_timer.stop()
        self.update(self._ribbon_band().toAlignedRect())

    def _ribbon_band(self) -> QRectF:
        top = self.height() * self.RIBBON_TOP
        return QRectF(0, top, self.width(), self.height() - top)

    def _ribbon_image(self, band: QRectF) -> QImage:
        """The ribbon at half size, for this size, tint and phase (kept)."""
        light = LOOK['light']
        c = self._ribbon_color()
        key = (int(band.width()) // 2, int(band.height()) // 2, c.rgb(),
               round(self._phase * 64), light)
        if self._ribbon_img is None or self._ribbon_img[0] != key:
            self._ribbon_img = (key, ribbon_image(int(band.width()), int(band.height()),
                                                  round(self._phase * 64) / 64, c, light, 2))
        return self._ribbon_img[1]

    def set_layer(self, layer):
        """A theme event's background texture: (preset, strength), e.g.
        ('grain', 'subtle'), or None. Anything texture_tile can't draw
        ('off', snow, unknown) paints plain."""
        layer = tuple(layer) if layer else None
        if layer is not None and (layer[0] not in effects.TEXTURES or len(layer) < 2
                                  or layer[1] not in ('subtle', 'full')):
            layer = None
        if layer != self.layer:
            self.layer = layer
            self.update()

    def set_wash(self, on: bool):
        """Theatre's low, wide wash of the tint (w-65)."""
        if on != self.wash:
            self.wash = on
            self.update()

    @staticmethod
    def wash_color(tint: QColor, light: bool) -> QColor:
        """The wash's colour and alpha: dark themes 0.30 x glow (at most
        0.40), light themes 0.10 with the saturation capped at 0.35."""
        k = LOOK['glow']
        c = QColor(tint)
        if light:
            h, s, v, _ = c.getHsvF()
            if h >= 0:                           # -1 for greys (Pitfalls - Qt §3)
                c = QColor.fromHsvF(h, min(s, 0.35), v)
            c.setAlphaF(0.10 if k > 0 else 0.0)
        else:
            c.setAlphaF(max(0.0, min(0.40, 0.30 * k)))
        return c

    def set_tint(self, color: QColor | None):
        if not LOOK['art_tint']:
            color = None                         # Appearance: glow stays the accent
        target = QColor(color) if color is not None and color.isValid() else QColor(P['accent'])
        if target == self._to:
            return
        self._from, self._to = QColor(self._tint), target
        self._anim.stop()
        self._anim.setDuration(anim_ms(MS['tint']))
        if self._anim.duration() == 0:
            self._step(1.0)
        else:
            self._anim.start()

    def _step(self, t):
        t = float(t)
        a, b = self._from, self._to
        self._tint = QColor(int(a.red() + (b.red() - a.red()) * t),
                            int(a.green() + (b.green() - a.green()) * t),
                            int(a.blue() + (b.blue() - a.blue()) * t))
        self.update()

    def paintEvent(self, ev):
        # The base colour and the three fixed glows are painted once per size
        # and theme; only the tinted glow is painted live (it cross-fades, and
        # each fade frame repaints the whole window).
        w, h = self.width(), self.height()
        k = LOOK['glow']
        key = (w, h, k, P['bg'], P['accent'], GRAD['dusk'][1], PAL['pine'], P['text'],
               self.layer)
        if self._base is None or self._base[0] != key:
            pm = self._bases.pop(key, None)
            if pm is None:
                pm = QPixmap(max(1, w), max(1, h))
                bp = QPainter(pm)
                bp.fillRect(pm.rect(), QColor(P['bg']))
                if k > 0:
                    self._glows(bp, w, h, k, fixed=True)
                tile = effects.texture_tile(self.layer[0], self.layer[1],
                                            (P['text'], P['accent'], GRAD['dusk'][1])) \
                    if self.layer else None
                if tile is not None:
                    bp.fillRect(pm.rect(), QBrush(tile))
                bp.end()
            self._bases[key] = pm
            while len(self._bases) > 2:
                self._bases.pop(next(iter(self._bases)))
            self._base = (key, pm)
        pt = QPainter(self)
        pt.drawPixmap(ev.rect(), self._base[1], ev.rect())
        if k > 0:
            pt.setClipRect(ev.rect())
            self._glows(pt, w, h, k, fixed=False)
            if self.wash:
                pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                pt.drawPixmap(QRect(0, 0, w, h), self._wash_pixmap())
        if self.record is not None or self._rec_old is not None:
            pt.setClipRect(ev.rect())
            self._paint_record(pt, ev.rect())
        if self.ribbon != 'off':
            band = self._ribbon_band()
            if band.intersects(QRectF(ev.rect())):
                pt.setClipRect(ev.rect())
                pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                if not LOOK['light']:            # light adds up: dark themes only
                    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                pt.drawImage(band, self._ribbon_image(band))
                if self._marks is not None:
                    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                    paint_marks(pt, band, self._marks_t(), QColor(P['accent']), self._marks)
        pt.end()

    def _wash_pixmap(self) -> QPixmap:
        """The wash at WASH_SIZE: an ellipse wider than the window, centred
        under its bottom edge (scaled up, a radial gradient turns elliptical)."""
        c = self.wash_color(self._tint, LOOK['light'])
        key = (c.rgba(), c.alpha())
        if self._wash_pm is not None and self._wash_pm[0] == key:
            return self._wash_pm[1]
        sw, sh = self.WASH_SIZE
        pm = QPixmap(sw, sh)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        g = QRadialGradient(sw * 0.5, sh * 1.25, sw * 0.5)
        end = QColor(c); end.setAlphaF(0.0)
        g.setColorAt(0.0, c)
        mid = QColor(c); mid.setAlphaF(c.alphaF() * 0.55)
        g.setColorAt(0.45, mid)
        g.setColorAt(1.0, end)
        p.fillRect(pm.rect(), QBrush(g))
        p.end()
        self._wash_pm = (key, pm)
        return pm

    def _glows(self, pt, w, h, k, fixed):
        rect = QRect(0, 0, w, h)

        def radial(cx, cy, radius, color, alpha, stop):
            # Note the all-float overload: PyQt6 has no QPoint form of this
            # constructor, and the TypeError it raises inside paintEvent comes
            # back as a hard abort rather than a traceback.
            g = QRadialGradient(float(cx), float(cy), float(radius))
            c = QColor(color); c.setAlphaF(alpha)
            end = QColor(color); end.setAlphaF(0.0)
            g.setColorAt(0.0, c)
            g.setColorAt(stop, end)
            g.setColorAt(1.0, end)
            pt.fillRect(rect, QBrush(g))

        if not fixed:
            # The featured game's colour, top right.
            radial(w * 0.80, h * -0.10, 1150, self._tint, 0.13 * k, 0.60)
            return
        # The accent, top left — the brand glow.
        radial(w * -0.10, h * 0.10, 950, P['accent'], 0.08 * k, 0.55)
        # Faint pools of the gradient partner and pine at the bottom.
        radial(w * 0.30, h * 1.15, 900, GRAD['dusk'][1], 0.05 * k, 0.60)
        radial(w * 1.05, h * 0.95, 800, PAL['pine'], 0.07 * k, 0.60)


class RecordBackdrop(QObject):
    """Theatre's "pressed record, setting sun" (w-225): the adapter between
    the window and GradientBackground.set_record. effects.record_image runs
    on the worker (QImage only); the results are kept in an LRU capped at
    BUDGET bytes (sizeInBytes), keyed by (path, mtime, size, look), so moving
    back to a game shows its record at once. A late result is kept but only
    the one asked for last is shown. Resizes are debounced (RESIZE_MS, one
    single-shot timer): the old record stays up until the new one lands."""

    BUDGET = 48 << 20             # about six Ribbon records at 1080p, two at 4K
    RESIZE_MS = 150

    def __init__(self, bg: GradientBackground):
        super().__init__(bg)
        self.bg = bg
        self._lru: dict = {}                     # key -> QImage; insertion order = recency
        self._want = None                        # the key asked for last
        self._args = None                        # (path, mode, inks, field, foot): for a resize
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(self.RESIZE_MS)
        self._resize_timer.timeout.connect(self._resized)
        bg.installEventFilter(self)

    def show(self, path: str | None, mode: str, inks, field, foot: int = 0, fade_ms: int = 0):
        """The record of the art at `path` (None or unreadable: grooves only)
        for the layout `mode` ('ribbon' or 'tabs'); `foot` is the hint bar's
        height (the Ribbon's horizon)."""
        self._args = (path, mode, tuple(QColor(c).name() for c in inks), QColor(field).name(),
                      int(foot))
        w, h = self.bg.width(), self.bg.height()
        rect = effects.record_place(mode, w, h, h - int(foot))
        if rect is None:
            return
        dpr = max(1.0, self.bg.devicePixelRatioF())
        try:
            mtime = Path(path).stat().st_mtime if path else 0
        except OSError:
            mtime = 0
        side = round(rect.width() * dpr)
        crop = round(min(rect.height(), h - rect.top()) * dpr)
        key = (path, mtime, side, crop, dpr, self._args[2], self._args[3])
        self._want = key
        img = self._lru.pop(key, None)
        if img is not None:
            self._lru[key] = img
            self.bg.set_record(img, rect, fade_ms)
            return

        def render(path=path, mtime=mtime, side=side, crop=crop, dpr=dpr, inks=self._args[2],
                   field=self._args[3]):
            art = QImage()
            if path and mtime:
                from PyQt6.QtGui import QImageReader
                rd = QImageReader(path)
                rd.setAutoTransform(True)
                sz = rd.size()
                if sz.isValid() and max(sz.width(), sz.height()) > side:
                    rd.setScaledSize(sz.scaled(side, side,
                                               Qt.AspectRatioMode.KeepAspectRatioByExpanding))
                art = rd.read()
            return effects.record_image(art if not art.isNull() else None, side, inks, field,
                                        crop_h=crop, dpr=dpr)

        in_thread(render, lambda img, _err, key=key, rect=rect, fade_ms=fade_ms:
                  self._done(key, img, rect, fade_ms))

    def _done(self, key, img, rect, fade_ms):
        if img is None:
            return
        self._lru.pop(key, None)
        self._lru[key] = img
        used = sum(i.sizeInBytes() for i in self._lru.values())
        while len(self._lru) > 1 and used > self.BUDGET:
            used -= self._lru.pop(next(iter(self._lru))).sizeInBytes()
        if key == self._want and alive(self.bg):
            self.bg.set_record(img, rect, fade_ms)

    def clear(self, fade_ms: int = 0):
        """No record (the desktop, the knob off, Glow Off, High contrast)."""
        self._want = self._args = None
        self._resize_timer.stop()
        self.bg.set_record(None, None, fade_ms)

    def eventFilter(self, obj, ev):
        if obj is self.bg and ev.type() == QEvent.Type.Resize and self._args is not None:
            self._resize_timer.start()           # a drag or a fullscreen switch: once, at the end
        return False

    def _resized(self):
        if self._args is not None:
            path, mode, inks, field, foot = self._args
            self.show(path, mode, inks, field, foot, 0)


class NaveBackdrop(QObject):
    """Vespers' Theatre backdrop (w-238, theatre_bg = 'nave'): one still
    image of the whole window (effects.nave_image), baked on the worker and
    shown through GradientBackground.set_record. One kept result, keyed by
    size and colours; a resize asks again once it settles (RESIZE_MS). The
    focused game doesn't change it, so nothing moves."""

    RESIZE_MS = 150

    def __init__(self, bg: GradientBackground):
        super().__init__(bg)
        self.bg = bg
        self._img = None                         # (key, QImage)
        self._want = None
        self._colours = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.RESIZE_MS)
        self._timer.timeout.connect(lambda: self._colours and self.show(self._colours))
        bg.installEventFilter(self)

    def show(self, colours):
        self._colours = tuple(QColor(c).name() for c in colours)
        w, h = self.bg.width(), self.bg.height()
        if w <= 0 or h <= 0:
            return
        dpr = max(1.0, self.bg.devicePixelRatioF())
        key = (w, h, dpr, self._colours)
        self._want = key
        if self._img is not None and self._img[0] == key:
            self.bg.set_record(self._img[1], QRect(0, 0, w, h))
            return
        in_thread(lambda w=w, h=h, dpr=dpr, c=self._colours: effects.nave_image(w, h, c, dpr),
                  lambda img, _err, key=key: self._done(key, img))

    def _done(self, key, img):
        if img is None:
            return
        self._img = (key, img)
        if key == self._want and alive(self.bg):
            self.bg.set_record(img, QRect(0, 0, key[0], key[1]))

    def clear(self):
        if self._want is None and self._colours is None:
            return
        self._want = self._colours = None
        self._timer.stop()
        self.bg.set_record(None, None)

    def eventFilter(self, obj, ev):
        if obj is self.bg and ev.type() == QEvent.Type.Resize and self._colours is not None:
            self._timer.start()
        return False


# --------------------------------------------------------------------------
# FlowLayout (reflowing grid) — adapted from the Qt example
# --------------------------------------------------------------------------

class WrapRow(QWidget):
    """Items on the left (`left`, a QHBoxLayout) and one control on the right
    (set_right). When the two don't fit side by side (a narrow window, or
    150 % display scaling), the control moves under them, still on the right,
    instead of being squeezed until its labels are cut off."""

    def __init__(self, spacing: int = 0):
        super().__init__()
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._box.setSpacing(spacing)
        # The sizes asked for below don't depend on the arrangement: if they
        # did, each would get the room that keeps it (wide stays wide, stacked
        # stays stacked once the game panel takes the difference).
        self._box.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.left = QHBoxLayout()
        self.left.setContentsMargins(0, 0, 0, 0)
        self._box.addLayout(self.left, 1)
        self.right: QWidget | None = None

    def set_right(self, w: QWidget):
        self.right = w
        self._box.addWidget(w, 0, Qt.AlignmentFlag.AlignRight)
        w.installEventFilter(self)                  # shown or hidden later
        self._fit()

    def stacked(self) -> bool:
        return self._box.direction() == QBoxLayout.Direction.TopToBottom

    def _shown(self) -> bool:
        return self.right is not None and not self.right.isHidden()

    def _side_by_side(self) -> int:
        """The width both need on one line."""
        m = self._box.contentsMargins()
        right = self._box.spacing() + self.right.sizeHint().width() if self._shown() else 0
        return self.left.minimumSize().width() + right + m.left() + m.right()

    def sizeHint(self):
        return QSize(self._side_by_side(), super().sizeHint().height())

    def minimumSizeHint(self):
        m = self._box.contentsMargins()
        right = self.right.minimumSizeHint().width() if self._shown() else 0
        return QSize(max(self.left.minimumSize().width(), right) + m.left() + m.right(),
                     super().minimumSizeHint().height())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def eventFilter(self, obj, ev):
        if obj is self.right and ev.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            self._fit()
        return False

    def _fit(self):
        d = (QBoxLayout.Direction.TopToBottom if self._shown()
             and self.width() < self._side_by_side() else QBoxLayout.Direction.LeftToRight)
        if self._box.direction() != d:
            self._box.setDirection(d)


class FlowLayout(QLayout):
    """Wrapping row layout. With `justify`, full rows spread their leftover
    width into the gaps (the grid then reaches both edges) and the last row
    reuses that gap so its items stay in the same columns."""

    def __init__(self, parent=None, margin=0, spacing=14, justify=False):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(margin, margin, margin, margin)
        self._spacing = spacing
        self._justify = justify
        self._hfw: dict[int, int] = {}

    def addItem(self, item):
        self._items.append(item)
        self._hfw = {}

    def add_widgets(self, widgets):
        """addWidget() for many at once. Qt shows each widget added to a shown
        layout on a later event-loop pass, one at a time, and each of those
        shows re-ran the whole layout: a few hundred tiles took a second or
        more. Shown here with the layout off instead, then laid out once."""
        host = self.parentWidget()
        self.setEnabled(False)
        try:
            for w in widgets:
                self.addWidget(w)
            if host is not None and host.isVisible():
                for w in widgets:
                    # What Qt's queued show would do: not one hidden on purpose.
                    if w.isHidden() and not w.testAttribute(
                            Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
                        w.show()
        finally:
            self.setEnabled(True)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        self._hfw = {}
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def invalidate(self):
        self._hfw = {}
        super().invalidate()

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        # Asked many times per layout pass with the same width: remember it
        # until the items change (a few hundred tiles made this the hot spot).
        h = self._hfw.get(width)
        if h is None:
            h = self._hfw[width] = self._do_layout(QRect(0, 0, width, 0), True)
        return h

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        outer = rect
        rect = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines, line, x = [], [], rect.x()
        for item in self._items:
            if item.isEmpty():                     # a hidden widget takes no room or gap
                continue
            hint = item.sizeHint()                 # once per item per pass
            w = hint.width()
            if line and x + w > rect.right() + 1:
                lines.append(line)
                line, x = [], rect.x()
            line.append((item, hint))
            x += w + self._spacing
        if line:
            lines.append(line)
        y, gap = rect.y(), float(self._spacing)
        for i, line in enumerate(lines):
            widths = [h.width() for _it, h in line]
            last = i == len(lines) - 1
            if self._justify and not last and len(line) > 1:
                gap = max(float(self._spacing),
                          (rect.width() - sum(widths)) / (len(line) - 1))
            line_gap = gap if self._justify else self._spacing
            line_height = max(h.height() for _it, h in line)
            if not test_only:
                x = float(rect.x())
                for (it, hint), w in zip(line, widths):
                    it.setGeometry(QRect(QPoint(round(x), y), hint))
                    x += w + line_gap
            y += line_height + (self._spacing if not last else 0)
        return y - outer.y() + m.bottom()


SMALL_H_FALLBACK = 150      # a small card's height when no small card is on Home


class MasonryLayout(QLayout):
    """Home's Packed grid (w-154). grid_flow decides where each card goes;
    this measures every card for the width it gets and sets its geometry.

    The column count is given (`set_cards`), never taken from this layout's
    own rect: the Dashboard picks it from the scroll area (w-101). No item
    has an alignment, or Qt would cap a card at its own height and it could
    never grow to the evened line."""

    def __init__(self, parent=None, h=0, v=0, tol=None):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self._items: list = []
        self._meta: list = []              # per item: (id, span, grows, min_h, tall, anchor)
        self._cols = 1
        self._h, self._v = h, v
        self._tol = SP['8'] if tol is None else tol
        self._memo: dict = {}              # width -> (bottom, placed, [x, w] per card)
        self._last = 0                     # the width setGeometry placed last
        self._seq = 0                      # default ids never repeat

    # ---- items ----
    def addItem(self, item):
        self._items.append(item)
        self._seq += 1
        self._meta.append((f"item{self._seq}", 1, False, 0, False, False))
        self._memo = {}

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        if not 0 <= i < len(self._items):
            return None
        self._memo = {}
        self._meta.pop(i)
        return self._items.pop(i)

    def set_cards(self, cols, cards):
        """Swap in `cards`: (id, widget, span, grows, min_h[, tall[, anchor]]) in reading
        order, on `cols` columns. A `tall` card is at least two small cards high
        (w-156): the median height of the one-column, not-tall cards at that
        width, twice, plus the gap. Laid out once, with the layout off while
        swapping."""
        self.setEnabled(False)
        try:
            while self._items:
                self.takeAt(len(self._items) - 1)
            self._cols = max(1, int(cols))
            for cid, w, span, grows, min_h, *more in cards:
                self.addWidget(w)
                more = [*more, False, False]
                self._meta[-1] = (cid, int(span), bool(grows), int(min_h),
                                  bool(more[0]), bool(more[1]))
        finally:
            self.setEnabled(True)
        self.invalidate()

    def set_spacing(self, h, v):
        if (h, v) != (self._h, self._v):
            self._h, self._v = h, v
            self.invalidate()

    def horizontalSpacing(self):
        return self._h

    def verticalSpacing(self):
        return self._v

    @property
    def placed(self):
        """The last placement (grid_flow.Placed), px from the layout's top."""
        if not self._items or not self._last:
            return []
        return list(self._measure(self._last)[1])      # the last width, for the cards now

    def invalidate(self):
        self._memo = {}
        super().invalidate()

    # ---- sizes ----
    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def minimumSize(self):
        cols = self._cols
        col = 0.0
        for item, (_id, span, _g, _m, _t, _a) in zip(self._items, self._meta):
            span = max(1, min(span, cols))
            col = max(col, (item.minimumSize().width() - (span - 1) * self._h) / span)
        m = self.contentsMargins()
        w = round(cols * col + (cols - 1) * self._h) + m.left() + m.right()
        return QSize(w, m.top() + m.bottom())

    def sizeHint(self):
        return self.minimumSize()

    def heightForWidth(self, width):
        m = self.contentsMargins()
        bottom, _placed, _xs, _live = self._measure(max(0, width - m.left() - m.right()))
        return bottom + m.top() + m.bottom()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        m = self.contentsMargins()
        width = max(0, rect.width() - m.left() - m.right())
        self._last = width
        _bottom, placed, xs, live = self._measure(width)
        x0, y0 = rect.x() + m.left(), rect.y() + m.top()
        for item, p, (x, w) in zip(live, placed, xs):
            item.setGeometry(QRect(x0 + x, y0 + p.y, w, p.h))

    def _measure(self, width):
        """Heights for the widths the columns give, placed by grid_flow;
        kept per width until something changes."""
        hit = self._memo.get(width)
        if hit is not None:
            return hit
        cols, h = self._cols, self._h
        colw = (width - (cols - 1) * h) / cols
        cards, xs = [], []
        live = []
        for item, meta in zip(self._items, self._meta):
            wid = item.widget()
            if wid is not None:
                wid.ensurePolished()         # theme fonts apply at polish (hfw too small before)
            if not item.isEmpty():           # hidden: no slot, no gap
                live.append((item, meta))
        heights = []
        for item, (cid, span, grows, min_h, tall, anchor) in live:
            span = max(1, min(span, cols))
            cw = round(span * colw + (span - 1) * h)
            if item.hasHeightForWidth():
                hh = item.heightForWidth(cw)
            else:
                hh = item.sizeHint().height()
            hh = max(hh, item.minimumSize().height(), 0)
            heights.append(hh)
            cards.append(Card(cid, span, hh, grows, min_h, anchor))
        small = sorted(hh for hh, (_i, (_c, span, _g, _m, tall, _a)) in zip(heights, live)
                       if span == 1 and not tall)
        small_h = small[len(small) // 2] if small else SMALL_H_FALLBACK     # the median
        for k, (_i, (_c, _s, _g, _m, tall, _a)) in enumerate(live):
            if tall and cols > 1 and cards[k].h >= small_h:    # an almost empty one keeps its size
                cards[k] = cards[k]._replace(min_h=max(cards[k].min_h, 2 * small_h + self._v))
        placed = flow(cards, cols, self._v, self._tol)
        for p in placed:
            left = round(p.col * (colw + h))
            right = round((p.col + p.span) * (colw + h) - h)
            xs.append((left, right - left))
        bottom = max((p.y + p.h for p in placed), default=0)
        self._memo[width] = hit = (bottom, placed, xs, [it for it, _m in live])
        return hit


class GrowHost(QWidget):
    """The extra rows of a card that grows (w-155). It sits after the card's
    own rows and takes whatever height the grid gave beyond them; it reports
    NO size of its own (Ignored, 0), so the card's height-for-width stays its
    natural one however many rows show. Rows are children placed by hand, and
    a row shows only when it fits whole. Built on first need, kept after;
    `shown` changes only when the count of rows that fit does."""
    MAX = 12

    def __init__(self, pool, build, cols=1, gap=0, col_gap=0, on_count=None):
        super().__init__()
        self._pool = list(pool)[:self.MAX]
        self._build = build
        self._cols, self._gap, self._col_gap = max(1, cols), gap, col_gap
        self._on_count = on_count
        self._rows: dict[int, QWidget] = {}
        self.builds = 0                    # rows ever built
        self.shown = 0                     # rows showing now
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)

    def sizeHint(self):
        return QSize(0, 0)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def _row(self, i: int, width: int) -> tuple[QWidget, int]:
        w = self._rows.get(i)
        if w is None:
            w = self._rows[i] = self._build(self._pool[i])
            self.builds += 1
            w.setParent(self)
            w.ensurePolished()
        h = w.heightForWidth(width) if w.hasHeightForWidth() else -1
        if h < 0:
            h = w.sizeHint().height()
        return w, max(h, w.minimumSizeHint().height())

    def fit(self):
        W, H, n, cols = self.width(), self.height(), len(self._pool), self._cols
        if W <= 0:
            return
        colw = int((W - (cols - 1) * self._col_gap) / cols)
        y, k, put = 0, 0, []
        while k < n:
            if k and y + self._gap >= H:
                break
            top = y + (self._gap if k else 0)
            group = [self._row(i, colw) for i in range(k, min(k + cols, n))]
            gh = max(h for _w, h in group)
            if top + gh > H:
                break
            for j, (w, h) in enumerate(group):
                put.append((w, QRect(j * (colw + self._col_gap), top, colw, h)))
            y, k = top + gh, k + len(group)
        on = {id(w) for w, _r in put}
        for w in self._rows.values():
            if id(w) not in on:
                w.setVisible(False)
        for w, r in put:
            w.setGeometry(r)
            w.setVisible(True)
        if k != self.shown:
            self.shown = k
            if self._on_count:
                self._on_count(k)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.fit()


def _role_of(color: str | None) -> str | None:
    """The palette role a colour came from, so it can follow a theme change."""
    if not color:
        return None
    return next((k for k, v in P.items() if v == color), None)


def icon_label(glyph: str, px: int = 14, color: str | None = None) -> QLabel:
    lab = QLabel(glyph)
    lab._icon_spec = (px, _role_of(color), color)
    _style_icon_label(lab)
    lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return lab


def set_icon_label(lab: QLabel, glyph: str, px: int = 14, role: str | None = None):
    """Point an icon_label at another glyph and palette role (it keeps
    following theme changes)."""
    lab.setText(glyph)
    lab._icon_spec = (px, role, P[role] if role else None)
    _style_icon_label(lab)


def _style_icon_label(lab: QLabel):
    # Via the stylesheet: the app-wide QSS font rules beat setFont().
    px, role, color = lab._icon_spec
    c = P[role] if role else color
    lab.setStyleSheet(f'font-family: "{FONTS.icon}"; font-size: {px}px;'
                      + (f" color: {c};" if c else ""))


_SVG = {}


def svg_pixmap(path, color: str, px: int, dpr: float = 2.0) -> QPixmap | None:
    """A one-colour SVG (a store logo) as a px-square pixmap, painted in color
    with its aspect kept. The renderer is loaded once per file; None without
    QtSvg or a valid file, so callers fall back to text or a glyph."""
    key = str(path)
    if key not in _SVG:
        r = None
        try:
            from PyQt6.QtSvg import QSvgRenderer
            if Path(key).exists():
                r = QSvgRenderer(key)
                r = r if r.isValid() else None
        except ImportError:
            pass
        _SVG[key] = r
    r = _SVG[key]
    if r is None:
        return None
    side = int(px * dpr)
    pm = QPixmap(side, side)
    pm.fill(Qt.GlobalColor.transparent)
    vb = r.viewBoxF()
    k = min(side / vb.width(), side / vb.height()) if vb.width() and vb.height() else 1
    w, h = vb.width() * k, vb.height() * k
    pt = QPainter(pm)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(pt, QRectF((side - w) / 2, (side - h) / 2, w, h))
    pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    pt.fillRect(pm.rect(), QColor(color))
    pt.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def glyph_pixmap(glyph: str, color: str, px: int, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap(int(px * dpr), int(px * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pt = QPainter(pm)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    pt.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    f = QFont(FONTS.icon)
    f.setPixelSize(px)
    pt.setFont(f)
    pt.setPen(QColor(color))
    pt.drawText(QRectF(0, 0, px, px), Qt.AlignmentFlag.AlignCenter, glyph)
    pt.end()
    return pm


def set_glyph_icon(btn: QAbstractButton, glyph: str, px: int = 16, role: str = 'subtext',
                   on_role: str | None = None, hover_role: str | None = 'text'):
    """Give a text button a real icon drawn from the icon font — crisper and
    better aligned than a glyph pasted into its label — coloured per state
    (checked = on_role). Remembered, so a theme change can redraw it."""
    btn._glyph_spec = (glyph, px, role, on_role, hover_role)
    icon = QIcon()
    icon.addPixmap(glyph_pixmap(glyph, P[role], px), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(glyph_pixmap(glyph, P[on_role or role], px), QIcon.Mode.Normal,
                   QIcon.State.On)
    if hover_role:
        icon.addPixmap(glyph_pixmap(glyph, P[hover_role], px), QIcon.Mode.Active,
                       QIcon.State.Off)
    icon.addPixmap(glyph_pixmap(glyph, P['muted'], px), QIcon.Mode.Disabled, QIcon.State.Off)
    btn.setIcon(icon)
    btn.setIconSize(QSize(px, px))


def refresh_icons():
    """Re-colour every remembered icon after the theme changed."""
    for w in QApplication.allWidgets():
        spec = getattr(w, '_glyph_spec', None)
        if spec:
            set_glyph_icon(w, *spec)
        elif getattr(w, '_icon_spec', None):
            _style_icon_label(w)


def icon_button(glyph: str, tip: str, size: int = 30, name: str | None = None,
                round_: bool = False) -> QToolButton:
    b = QToolButton()
    b.setText(glyph)
    b.setToolTip(tip)
    b.setFixedSize(size, size)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if name:
        b.setObjectName(name)
    if round_ or name in ('ShelfArrow', 'GlassIcon', 'TopIcon'):
        b.setStyleSheet(f"border-radius: {pill(size)}px;")
    return b


def secret_field(edit: QLineEdit) -> QLineEdit:
    """A password-style field with an eye at its end to show it (Settings'
    keys and tokens, and Setup's Connect services)."""
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    eye = edit.addAction(QIcon(glyph_pixmap(G['eye'], P['muted'], 15)),
                         QLineEdit.ActionPosition.TrailingPosition)
    eye.setToolTip("Show")

    def flip():
        hidden = edit.echoMode() == QLineEdit.EchoMode.Password
        edit.setEchoMode(QLineEdit.EchoMode.Normal if hidden else
                         QLineEdit.EchoMode.Password)
        eye.setIcon(QIcon(glyph_pixmap(G['eye_off' if hidden else 'eye'], P['muted'], 15)))
        eye.setToolTip("Hide" if hidden else "Show")
    eye.triggered.connect(flip)
    return edit


def label(text: str = '', name: str | None = None, wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def crumb_row(title: str, tip: str, slot, glyph: str | None = None):
    """A sub-page's crumb back to where it opened from: a muted link (with a
    back chevron, `glyph`), then a tail the page fills ("› Epic Games").
    (layout, button, tail); the button runs `slot` (a signal or bound method)."""
    lay = QHBoxLayout()
    lay.setSpacing(0)
    btn = QPushButton(title)
    btn.setObjectName("LaunchLinkMuted")
    btn.setToolTip(tip)
    if glyph:
        set_glyph_icon(btn, glyph, 14, 'muted', hover_role='text')
    btn.clicked.connect(slot)
    lay.addWidget(btn)
    tail = label("", "LaunchHint")
    lay.addWidget(tail)
    lay.addStretch(1)
    return lay, btn, tail


def amp(text: str) -> str:
    """Button and menu text shown as is: Qt reads a lone & as a shortcut
    marker, so "Back up & move" drew "Back up _move" and a game called
    "Ratchet & Clank" lost its ampersand."""
    return text.replace('&', '&&')


def scroll_page(parent=None) -> QScrollArea:
    """A page's scroll area: its widget fills the width, so it only ever
    scrolls up and down, and it draws no frame of its own."""
    s = QScrollArea(parent)
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.Shape.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return s


def plain_label(text: str = '', name: str | None = None, wrap: bool = False) -> QLabel:
    """A label for text from outside (game, news, torrent and achievement
    names): never interpreted as rich text, whatever it starts with."""
    lab = label(text, name, wrap)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    return lab


class NoWheelCombo(QComboBox):
    """A combo box the scroll wheel passes over unless it has the focus:
    scrolling a page must never change a setting (or, worse, run an action
    wired to `activated`) just because the pointer crossed a combo."""

    def __init__(self, *a):
        super().__init__(*a)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, ev):
        if self.hasFocus():
            super().wheelEvent(ev)
        else:
            ev.ignore()                      # on to the scroll area underneath


def ask(widget: QWidget, title: str, text: str, yes: str, on_yes, danger: bool = True):
    """Confirm through the main window's sheet (MainWindow.confirm); a
    widget outside one (a test) just runs it."""
    win = widget.window()
    if hasattr(win, 'confirm'):
        win.confirm(title, text, yes, on_yes, danger)
    else:
        on_yes()


def open_modal(widget: QWidget, title: str, body: QWidget, primary: str, on_primary, **kw):
    """A form in the main window's modal (MainWindow.open_modal); returns
    the modal. A widget outside one (a test) gets None and nothing opens."""
    win = widget.window()
    if hasattr(win, 'open_modal'):
        return win.open_modal(title, body, primary, on_primary, **kw)
    body.deleteLater()
    return None


def protongen_code_preview(text: str) -> str | None:
    """What a pasted protongen:v1: share code would set, for a confirmation
    (None when the text isn't one). The CLI validates it again on apply."""
    import base64
    code = re.sub(r'\s+', '', text or '')
    if not code.startswith('protongen:v1:'):
        return None
    try:
        raw = json.loads(base64.b64decode(code[len('protongen:v1:'):], validate=True))
        cfg = raw['config']
        env = [f"{k}={v}" for k, v in cfg.get('env') or [] if v != '']
        env += shlex.split(str(cfg.get('extra_env') or ''))
        wrappers = [f"{k} {a}".strip() for k, a in cfg.get('wrappers') or []]
    except (ValueError, KeyError, TypeError, AttributeError):
        return "This preset code looks damaged. Apply it anyway?"
    lines = [f"“{str(raw.get('name') or 'protongen preset')[:64]}” sets:"]
    lines += [f"  {e}" for e in env] or ["  no environment variables"]
    lines += [f"  runs through {w}" for w in wrappers]
    if cfg.get('game_args'):
        lines.append(f"  game arguments: {cfg['game_args']}")
    return '\n'.join(lines)


_SOFT_BREAK = re.compile(r'([/,=;_:])')


def soft_wrap(text: str) -> str:
    """Let a word-wrapped label break long paths and env strings: a wrapped
    QLabel is never narrower than its longest unbreakable token, so a single
    MANGOHUD_CONFIG=… would otherwise widen the whole panel. Display only —
    copy the raw value, not this."""
    return _SOFT_BREAK.sub('\\1\u200b', text or '')


def short_path(path: str, keep: int = 3) -> str:
    """/home/me/Games/SteamLibrary/steamapps/common/X → …/steamapps/common/X"""
    parts = Path(path).parts if path else ()
    if len(parts) <= keep + 1:
        return path or ''
    return '…/' + '/'.join(parts[-keep:])


def clear_layout(lay):
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())
            item.layout().deleteLater()             # takeAt leaves the nested layout alive


def start_steam() -> None:
    QProcess.startDetached('steam', [])


def notify_desktop(summary: str, body: str = '') -> None:
    """Desktop notification (only used while the window isn't focused).
    notify-send reaches whatever notification daemon the session runs; on a
    bare compositor with none, it silently does nothing. Without notify-send
    (Windows) the tray icon shows it, or with the tray off a toast
    (platform.notify_local)."""
    if shutil.which('notify-send'):
        QProcess.startDetached('notify-send', [
            '-a', 'Nexus', '-i', str(ICON_PATH) if ICON_PATH.exists()
            else 'applications-games', '-h', f'string:desktop-entry:{NX.APP_ID}',
            '--', summary, body])
    elif not tray_message(summary, body):
        try:
            platform.notify_local(summary, body)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Toasts and the "Steam is running" banner — in-window, never extra windows
# --------------------------------------------------------------------------

def empty_state_text(filtered: str | None, repacks: bool = True) -> tuple[str, str]:
    """(title, hint) for an empty library view; `repacks` is Settings > Repack
    features (off: no mention of installing one)."""
    if filtered:
        return filtered, "Clear the search or pick another filter."
    if not repacks:
        return ("Your library is empty",
                "Add a game you have with ＋ Install, or pick up games you already have with Scan.")
    return ("Your library is empty",
            "Install a repack with ＋ Install, or pick up games you already have with Scan.")


def repacks_on(widget) -> bool:
    """Settings > Repack features, asked of the widget's main window (a
    widget outside one, a test, counts as on)."""
    win = widget.window()
    return win.repacks_on() if hasattr(win, 'repacks_on') else True


class EmptyState(QFrame):
    """Centred icon + title + hint (+ optional action) for a page or list
    with nothing to show — instead of one grey sentence at the top."""
    action = pyqtSignal()

    def __init__(self, glyph: str, title: str, hint: str = '', action: str = '',
                 role: str = 'muted'):
        super().__init__()
        self.setObjectName("EmptyState")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['6'], SP['8'] * 2, SP['6'], SP['8'])
        lay.setSpacing(SP['2'])
        self.icon = icon_label(glyph, 34)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tint(role)
        lay.addWidget(self.icon)
        lay.addSpacing(SP['1'])
        self.title = label(title, "EmptyTitle", wrap=True)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)
        self.hint = label(hint, "Muted", wrap=True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.hint)
        self.hint.setVisible(bool(hint))      # after addWidget: a parentless show is a window
        self.button = QPushButton(action)
        self.button.clicked.connect(self.action)
        lay.addSpacing(SP['1'])
        lay.addWidget(self.button, 0, Qt.AlignmentFlag.AlignCenter)
        self.button.setVisible(bool(action))

    def set(self, title: str | None = None, hint: str | None = None,
            glyph: str | None = None, role: str | None = None):
        if title is not None:
            self.title.setText(title)
        if hint is not None:
            self.hint.setText(hint)
            self.hint.setVisible(bool(hint))
        if glyph is not None:
            self.icon.setText(glyph)
        if role is not None:
            self._tint(role)

    def _tint(self, role):
        # The app-wide QSS font-size beats setFont(), so size the glyph here.
        self.icon.setStyleSheet(f'font-family: "{FONTS.icon}"; font-size: 34px;'
                                f' color: {P.get(role, P["muted"])};')


class StowRow(QWidget):
    """A row that puts away what it can spare when it gets narrow, instead of
    squeezing everything: `gives` names the widgets, first to go first. Say
    whether one of those is wanted with `want()`, not setVisible(); ask
    `stowed()` to offer it somewhere else (a menu) meanwhile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.gives: list[QWidget] = []
        self._unwanted: set[QWidget] = set()

    def want(self, w: QWidget, on: bool):
        (self._unwanted.discard if on else self._unwanted.add)(w)
        self._fit()

    def stowed(self, w: QWidget) -> bool:
        return w in self.gives and w not in self._unwanted and w.isHidden()

    def _fit(self):
        m, items = self.row.contentsMargins(), []
        for i in range(self.row.count()):
            w = self.row.itemAt(i).widget()
            if w is not None and (w not in self._unwanted if w in self.gives else not w.isHidden()):
                items.append(w)
        gap = self.row.spacing()
        need = {w: max(w.sizeHint().width(), w.minimumWidth()) + gap for w in items}
        over = m.left() + m.right() + sum(need.values()) - self.width()
        gone = set()
        for w in self.gives:
            if over <= 0:
                break
            if w in need:
                gone.add(w)
                over -= need[w]
        for w in self.gives:
            w.setVisible(w in need and w not in gone)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def event(self, ev):
        if ev.type() == QEvent.Type.LayoutRequest and self.isVisible():
            self._fit()                          # a label or a neighbour changed
        return super().event(ev)


class SegmentedControl(QWidget):
    """One-of-N switch with a painted track and a thumb that slides to the
    current item. The items are real (transparent) buttons on top, so focus,
    SpatialNav, tooltips and the controller keep working.

    style='pill'      — capsule track, gradient thumb (view switchers, toggles)
    style='underline' — no track, a gradient bar under the current item (tabs)
    """
    changed = pyqtSignal(str)

    def __init__(self, style: str = 'pill', height: int = 32, parent=None):
        super().__init__(parent)
        self.style_ = style
        self._h = height
        self._items: dict[str, QAbstractButton] = {}
        self._badges: dict[str, QLabel] = {}
        self._current = ''
        self._thumb = QRectF()
        self.move_ms = MS['segment']          # Theatre's tabs glide slower (MS['theatre_tab'])
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_thumb)
        # The items can move mid-slide (a Size change restyles the app): land on
        # where the current item is now, not where it was when the slide began.
        self._anim.finished.connect(self._sync_later)
        lay = QHBoxLayout(self)
        inset = 3 if style == 'pill' else 0
        lay.setContentsMargins(inset, inset, inset, inset)
        lay.setSpacing(2 if style == 'pill' else SP['1'])
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    # ---- building ----
    def add(self, key: str, text: str | None = None, glyph: str | None = None,
            tip: str = '') -> QAbstractButton:
        item_h = self._h - 6 if self.style_ == 'pill' else self._h
        if text is None:
            b = QToolButton()
            b.setText(glyph or '')
            b.setFixedSize(item_h + 6, item_h)
        else:
            b = QPushButton(text)
            b.setFixedHeight(item_h)
            b._label, b._glyph = text, glyph
            if glyph:
                tab = self.style_ == 'underline'
                set_glyph_icon(b, glyph, 18 if tab else 15, 'muted',
                               on_role='text' if tab else 'on_accent')
        b.setObjectName("SegItem" if self.style_ == 'pill' else "TabItem")
        b.setCheckable(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        if self.style_ == 'pill':
            b.setStyleSheet(f"border-radius: {pill(item_h)}px;")
        b.clicked.connect(lambda _=False, k=key: self._clicked(k))
        b.installEventFilter(self)
        self.layout().addWidget(b)
        self._items[key] = b
        if not self._current:
            self._current = key
            b.setChecked(True)
        return b

    def item(self, key: str) -> QAbstractButton | None:
        return self._items.get(key)

    def keys(self) -> list[str]:
        return list(self._items)

    def buttons(self) -> list:
        """The item buttons, in order."""
        return list(self._items.values())

    def set_item_visible(self, key: str, on: bool):
        b = self._items.get(key)
        if b is not None:
            b.setVisible(on)
            self._sync_later()

    def set_badge(self, key: str, text: str, role: str = 'accent'):
        """A small count pill at the item's top-right corner."""
        b = self._items.get(key)
        if b is None:
            return
        lab = self._badges.get(key)
        if lab is None:
            lab = QLabel(b)
            lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setFixedHeight(16)
            self._badges[key] = lab
        lab.setStyleSheet(pill_qss(P.get(f'{role}_22', P['accent_22']), P.get(role, P['accent']),
                                   16, 5))
        lab.setText(text)
        lab.adjustSize()
        lab.setVisible(bool(text))
        if self.style_ == 'underline':
            # Tabs: the count sits after the label, so make room for it.
            b.setStyleSheet(f"padding-right: {lab.width() + SP['3'] + 4}px;" if text else "")
        self._place_badge(b, lab)

    def _place_badge(self, b, lab):
        if self.style_ == 'underline':
            lab.move(b.width() - lab.width() - SP['2'], (b.height() - lab.height()) // 2)
        else:
            lab.move(b.width() - lab.width() - 2, 2)

    def set_compact(self, on: bool):
        """Icon-only items (glyph kept, text hidden into the tooltip)."""
        for b in self._items.values():
            if isinstance(b, QPushButton) and getattr(b, '_glyph', None):
                b.setText("" if on else b._label)
                if on and not b.toolTip():
                    b.setToolTip(b._label)
        self._sync_later()

    # ---- state ----
    def current(self) -> str:
        return self._current

    def set_current(self, key: str | None, animate: bool = True, emit: bool = False):
        if key is None:                        # nothing selected (e.g. a non-tab page)
            self._current = ''
            for b in self._items.values():
                b.setChecked(False)
            self._anim.stop()
            self._set_thumb(QRectF())
            return
        if key not in self._items:
            return
        changed = key != self._current
        self._current = key
        for k, b in self._items.items():
            b.setChecked(k == key)
        target = self._target(key)
        if animate and self.isVisible() and not self._thumb.isNull() and motion.on():
            self._anim.stop()
            self._anim.setDuration(anim_ms(self.move_ms))
            self._anim.setStartValue(QRectF(self._thumb))
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_thumb(target)
        if changed and emit:
            self.changed.emit(key)

    def _clicked(self, key):
        self.set_current(key, emit=True)
        self._items[key].setChecked(True)

    # ---- geometry / paint ----
    def _target(self, key) -> QRectF:
        b = self._items.get(key) if key else None
        if b is None or not b.isVisible() and self.isVisible():
            return QRectF()
        g = QRectF(b.geometry())
        if self.style_ == 'underline':
            w = max(16.0, g.width() - 2 * SP['3'])
            return QRectF(g.center().x() - w / 2, g.bottom() - 2.0, w, 3.0)
        return g

    def _set_thumb(self, r):
        self._thumb = QRectF(r)
        self.update()

    def _sync_later(self):
        QTimer.singleShot(0, lambda: self._alive() and self._set_thumb(self._target(self._current)))

    def _alive(self):
        try:
            self.objectName()
            return True
        except RuntimeError:
            return False

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show):
            if self._anim.state() == QVariantAnimation.State.Running:
                self._anim.setEndValue(self._target(self._current))
            else:
                self._set_thumb(self._target(self._current))
            lab = next((l for k, l in self._badges.items() if self._items[k] is obj), None)
            if lab is not None:
                self._place_badge(obj, lab)
        return False

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync_later()

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        a, b = (QColor(c) for c in GRAD['dusk'])
        if self.style_ == 'pill':
            track = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            pt.setBrush(QColor(P['surface_2']))
            pt.setPen(QPen(QColor(P['border']), 1.0))
            pt.drawRoundedRect(track, track.height() / 2, track.height() / 2)
            pt.setPen(Qt.PenStyle.NoPen)
        if not self._thumb.isNull():
            g = QLinearGradient(self._thumb.topLeft(), self._thumb.topRight())
            g.setColorAt(0.0, a)
            g.setColorAt(1.0, b)
            pt.setBrush(QBrush(g))
            r = self._thumb.height() / 2
            pt.drawRoundedRect(self._thumb, r, r)
        pt.end()


class Toast(QFrame):
    closed = pyqtSignal(object)

    COLORS = {'info': 'accent', 'success': 'success', 'error': 'danger', 'warn': 'warning'}
    GLYPHS = {'info': G['info'], 'success': G['check'], 'error': G['fail'], 'warn': G['warn']}

    def __init__(self, text, kind='info', action=None, timeout=6000):
        super().__init__()
        self.setObjectName("Toast")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP['3'], SP['2_5'], SP['2'], SP['2_5'])
        lay.setSpacing(SP['2_5'])
        lay.addWidget(icon_label(self.GLYPHS[kind], 14, P[self.COLORS[kind]]))
        msg = label(text, wrap=True)
        msg.setTextFormat(Qt.TextFormat.PlainText)       # names come from repacks/torrents
        msg.setMaximumWidth(320)
        lay.addWidget(msg, 1)
        self._buttons = []
        for text, fn in (action if isinstance(action, list) else [action] if action else []):
            b = QPushButton(amp(text))
            b.clicked.connect(lambda _=False, fn=fn: self._act(fn))
            lay.addWidget(b)
            self._buttons.append(b)
        x = icon_button(G['close'], "Dismiss", 24, "Ghost")
        x.clicked.connect(self.dismiss)
        lay.addWidget(x)
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b'opacity', self)
        self._anim.setDuration(anim_ms(MS['base'], 'fade'))
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer = None
        if timeout:                                 # a child timer: it dies with the toast
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self.dismiss)
            self._timer.start(timeout)

    def _act(self, fn):
        # Once: a double click on Retry/Install mustn't queue it twice
        # while the toast fades out.
        if getattr(self, '_closing', False):
            return
        for b in self._buttons:
            b.setEnabled(False)
        self.dismiss()
        fn()

    def enterEvent(self, ev):                       # being read: don't go away
        if self._timer is not None:
            self._timer.stop()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        if self._timer is not None and not getattr(self, '_closing', False):
            self._timer.start(2500)
        super().leaveEvent(ev)

    def dismiss(self):
        if getattr(self, '_closing', False):
            return
        self._closing = True
        self._anim.stop()
        self._anim.setStartValue(self._fx.opacity())
        self._anim.setEndValue(0.0)
        if not getattr(self, '_wired', False):     # a bound method: dropped if we're gone
            self._wired = True
            self._anim.finished.connect(self._faded_out)
        self._anim.start()

    def _faded_out(self):
        if self._closing:
            self.closed.emit(self)


class ToastHost(QWidget):
    """Stack of toasts pinned to the parent's bottom-right corner. Sized to
    its toasts only, so it never blocks clicks on the rest of the window."""

    def __init__(self, parent):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(SP['2'])
        self.hide()
        parent.installEventFilter(self)

    def show_toast(self, text, kind='info', action=None, timeout=6000):
        if kind == 'error':
            timeout = 0                       # errors stay until dismissed
        t = Toast(text, kind, action, timeout)
        t.closed.connect(self._remove)
        self.lay.addWidget(t)
        if self.lay.count() > 4:                  # at most a few at once: drop the oldest
            self.lay.itemAt(0).widget().dismiss()
        # Shown now, not when the layout gets round to it: a hidden toast has
        # no size, so the host stayed one toast tall and squashed the rest.
        t.show()
        self.show()
        self.raise_()
        self._place()

    def _remove(self, t):
        self.lay.removeWidget(t)
        t.deleteLater()
        if self.lay.count() == 0:
            self.hide()
        self._place()

    def _place(self):
        self.adjustSize()
        p = self.parentWidget()
        self.move(p.width() - self.width() - SP['5'], p.height() - self.height() - SP['5'])

    def eventFilter(self, obj, ev):
        if ev.type() == ev.Type.Resize and self.isVisible():
            self._place()
        return False


class SteamGate(QFrame):
    """In-window replacement for the old "Steam is running" message box.

    Steam rewrites shortcuts.vdf/config.vdf when it exits, so writes must
    wait until it's closed. Requests queue here; the banner polls and runs
    them automatically as soon as Steam is gone."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Banner")
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP['3'], SP['2'], SP['2'], SP['2'])
        lay.addWidget(icon_label(G['steam'], 16, P['warning']))
        self.text = label("", wrap=True)
        lay.addWidget(self.text, 1)
        self.btn_skip = QPushButton("Skip Steam")
        self.btn_skip.clicked.connect(self._skip)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self._cancel)
        lay.addWidget(self.btn_skip)
        lay.addWidget(cancel)
        self.pending: list[tuple] = []       # (what, on_ok, on_skip)
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self._poll)

    def waiting(self, what: str) -> bool:
        return any(p[0] == what for p in self.pending)

    def run(self, what: str, on_ok, on_skip=None):
        """Call on_ok() now if Steam is closed, else once it is. on_skip, if
        given, offers "Skip Steam" (continue without the Steam part)."""
        if self.waiting(what):
            return
        if not steam_running():
            on_ok()
            return
        self.pending.append((what, on_ok, on_skip))
        self._refresh()
        self.timer.start()

    def _refresh(self):
        if not self.pending:
            self.setVisible(False)
            self.timer.stop()
            return
        whats = ', '.join(p[0] for p in self.pending)
        self.text.setText(f"Steam is running. Quit Steam fully and this continues by "
                          f"itself — waiting to: {whats}.")
        self.btn_skip.setVisible(any(p[2] for p in self.pending))
        self.setVisible(True)

    def _poll(self):
        if steam_running():
            return
        pending, self.pending = self.pending, []
        self._refresh()
        for _what, ok, _skip in pending:
            ok()

    def _skip(self):
        pending, self.pending = self.pending, []
        self._refresh()
        for _what, _ok, skip in pending:
            if skip:
                skip()

    def _cancel(self):
        self.pending = []
        self._refresh()


class TickRow(QCheckBox):
    """One tick in a TickList. Return toggles it like Space does, so a pad's A
    (a Space on a button) and Steam's Desktop layout (a Return) both work."""

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.toggle()
            return
        super().keyPressEvent(ev)


class TickList(QWidget):
    """A list of things to tick (w-249's DLC, any pick-some list): rows of
    (key, text, ticked, note). `note` set means it can't be ticked: the row
    shows dimmed with the note under it. An "All N" row heads a list longer
    than `ALL_AT` and ticks or unticks every row; a list longer than
    `FOLD_AT` shows its first `FOLD_AT` rows and a "Show all N" button for
    the rest. `changed` fires after any tick; `ticked()` is the keys."""
    changed = pyqtSignal()
    ALL_AT = 3
    FOLD_AT = 8

    def __init__(self, all_label: str = "All"):
        super().__init__()
        self.all_label = all_label
        self.boxes: dict[str, TickRow] = {}
        self.all_box: TickRow | None = None
        self.more: QPushButton | None = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(SP['1_5'])

    def set_rows(self, rows: list[tuple]):
        clear_layout(self._lay)
        self.boxes, self.all_box, self.more = {}, None, None
        tickable = [r for r in rows if not r[3]]
        if len(tickable) > self.ALL_AT:
            self.all_box = TickRow(f"{self.all_label} ({len(tickable)})")
            self.all_box.setChecked(all(r[2] for r in tickable))
            self.all_box.clicked.connect(self._all_clicked)
            self._lay.addWidget(self.all_box)
        hidden = []
        for i, (key, text, ticked, note) in enumerate(rows):
            box = TickRow(amp(text))
            box.setChecked(bool(ticked) and not note)
            if note:
                box.setEnabled(False)
                box.setToolTip(note)
                box.setText(amp(f"{text}  ·  {note}"))
            else:
                box.toggled.connect(self._ticked)
                self.boxes[key] = box
            self._lay.addWidget(box)
            if i >= self.FOLD_AT and len(rows) > self.FOLD_AT:
                box.setVisible(False)
                hidden.append(box)
        if hidden:
            self.more = QPushButton(f"Show all {len(rows)}")
            self.more.setObjectName("Ghost")
            self.more.clicked.connect(lambda: self._unfold(hidden))
            self._lay.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)

    def _unfold(self, hidden):
        for b in hidden:
            b.setVisible(True)
        if self.more is not None:
            self.more.setVisible(False)
        self.changed.emit()

    def _all_clicked(self, on: bool):
        for b in self.boxes.values():
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)
        self.changed.emit()

    def _ticked(self, *_):
        if self.all_box is not None:
            self.all_box.setChecked(all(b.isChecked() for b in self.boxes.values()))
        self.changed.emit()

    def ticked(self) -> list[str]:
        return [k for k, b in self.boxes.items() if b.isChecked()]


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .art import anim_ms  # noqa: E402
from .ribbon import (classic_color, mark_specs, paint_marks, ribbon_color,  # noqa: E402
                     ribbon_image)
from .config import steam_running  # noqa: E402
from .tray import tray_message  # noqa: E402
