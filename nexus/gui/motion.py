"""The motion engine: one place that says whether and how long things animate.

Imports theme only, never art (art re-exports anim_ms). Levels: 'full' (all),
'reduced' (fades stay, slides/scale/press drop) and 'off' (nothing, no cost).
`MOTION` is the process switch (NEXUS_NO_MOTION=1 turns it False and always
wins; tests patch it); the user's choice sits in LOOK['motion'].
"""

import os
from contextlib import contextmanager

from PyQt6 import sip
from PyQt6.QtCore import (QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRect, QRectF,
    QSequentialAnimationGroup, Qt, QTimer, QVariantAnimation, pyqtProperty)
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap, QRegion
from PyQt6.QtWidgets import QWidget

from .theme import EASE_OUT, LOOK, MS, P, R

MOTION = os.environ.get('NEXUS_NO_MOTION') != '1'


def level() -> str:
    """'full' | 'reduced' | 'off'. The env var beats the setting."""
    if not MOTION:
        return 'off'
    v = LOOK.get('motion', 'full')
    return v if v in ('full', 'reduced', 'off') else 'full'


def on() -> bool:
    """Any animation at all. Read at the point of use, never frozen at import."""
    return level() != 'off'


def anim_ms(ms: int, kind: str = 'move') -> int:
    """`ms` scaled by the level: 0 when Off; 0 for a 'move' when Reduced."""
    lv = level()
    if lv == 'off' or (lv == 'reduced' and kind != 'fade'):
        return 0
    return ms


def tween(obj, prop, to, ms: int, kind: str = 'move', easing=EASE_OUT):
    """Animate obj.<prop> to `to`. One QPropertyAnimation per (obj, prop),
    kept as a child of obj and reused. At 0 ms the end value is set at once and
    None is returned (no animation object, no cost)."""
    name = prop if isinstance(prop, bytes) else str(prop).encode()
    key = 'motion:' + name.decode()
    anim = obj.findChild(QPropertyAnimation, key, Qt.FindChildOption.FindDirectChildrenOnly)
    d = anim_ms(ms, kind)
    if d <= 0:
        if anim is not None:
            anim.stop()
        obj.setProperty(name.decode(), to)
        return None
    if anim is None:
        anim = QPropertyAnimation(obj, name, obj)
        anim.setObjectName(key)
    anim.stop()
    anim.setDuration(d)
    anim.setEasingCurve(QEasingCurve(easing))
    anim.setStartValue(obj.property(name.decode()))
    anim.setEndValue(to)
    anim.start()
    return anim


class _Ghost(QWidget):
    """A paint-only picture of a host as it was, fading out over it. A sibling
    of the host (never a window), raised, mouse-transparent and NoFocus, so
    the real widget underneath already has its final state and focus."""

    def __init__(self, parent, pix, ms):
        super().__init__(parent)
        self.setObjectName('motionGhost')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pix, self._ms, self._fade, self._anim = pix, ms, 1.0, None
        self.hide()

    def _get_fade(self):
        return self._fade

    def _set_fade(self, v):
        self._fade = v
        self.update()
    fade = pyqtProperty(float, _get_fade, _set_fade)

    def start(self, rect):
        self.setGeometry(rect)
        self.raise_()
        self.show()
        self._anim = tween(self, 'fade', 0.0, self._ms, 'fade')
        if self._anim is None:
            self.finish()
        else:
            self._anim.finished.connect(self.finish)

    def finish(self):
        if sip.isdeleted(self):
            return
        self.hide()
        self.deleteLater()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setOpacity(max(0.0, min(1.0, self._fade)))
        p.drawPixmap(self.rect(), self._pix)


@contextmanager
def crossfade(host, ms: int = MS['base']):
    """`with crossfade(host): <change state>`. The state changes at once (focus
    and the final picture are never delayed); a picture of the host from before
    fades out above it. Skipped, with no grab at all, when motion is off or the
    host is hidden or gone. A fade, so Reduced keeps it."""
    d = anim_ms(ms, 'fade')
    ghost = None
    if d > 0 and host is not None and not sip.isdeleted(host) and host.isVisible():
        parent = host.parentWidget()
        if parent is not None and host.width() > 0 and host.height() > 0:
            for old in parent.findChildren(_Ghost, 'motionGhost', Qt.FindChildOption.FindDirectChildrenOnly):
                old.hide()
                old.deleteLater()
            ghost = _Ghost(parent, host.grab(), d)
    try:
        yield
    finally:
        if ghost is not None and not sip.isdeleted(ghost):
            ghost.start(host.geometry() if not sip.isdeleted(host) else ghost.geometry())


def _backdrop(parent, rect: QRect) -> QPixmap:
    """What shows behind `rect` of `parent` with no page in it: the nearest
    ancestor marked `paints_backdrop` (the window's GradientBackground),
    rendered without its children. A flat P['bg'] when there is none."""
    dpr = parent.devicePixelRatioF()
    pix = QPixmap(max(1, int(rect.width() * dpr)), max(1, int(rect.height() * dpr)))
    pix.setDevicePixelRatio(dpr)
    pix.fill(QColor(P['bg']))
    w = parent
    while w is not None and not getattr(w, 'paints_backdrop', False):
        w = w.parentWidget()
    if w is not None:
        top_left = parent.mapTo(w, rect.topLeft())
        w.render(pix, QPoint(), QRegion(QRect(top_left, rect.size())),
                 w.RenderFlag.DrawWindowBackground)
    return pix


class _Cover(QWidget):
    """The backdrop painted over a page that just arrived, fading away so the
    live page fades in beneath it (no grab of any page). A child of the page's
    parent, raised, click-through and NoFocus. It holds `lag` ms, then fades
    over `ms`; with a shift it also slides the page from home+shift to home.
    A resize of the parent, or a newer settle on it, ends it at once."""

    def __init__(self, parent, host, ms, lag, shift):
        super().__init__(parent)
        self.setObjectName('motionCover')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pix = _backdrop(parent, parent.rect())
        self._host, self._home, self._shift, self._t = host, host.pos(), shift, 0.0
        self.setGeometry(parent.rect())
        self._group = QSequentialAnimationGroup(self)
        if lag > 0:
            self._group.addPause(lag)
        a = QPropertyAnimation(self, b'progress', self)
        a.setDuration(ms)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve(EASE_OUT))
        self._group.addAnimation(a)
        self._group.finished.connect(self.finish)
        parent.installEventFilter(self)
        self._apply()
        self.raise_()
        self.show()
        self._group.start()

    def _get_t(self):
        return self._t

    def _set_t(self, v):
        self._t = v
        self._apply()
        self.update()
    progress = pyqtProperty(float, _get_t, _set_t)

    def _apply(self):
        if self._shift and not sip.isdeleted(self._host):
            k = 1.0 - self._t
            self._host.move(self._home + QPoint(int(self._shift[0] * k), int(self._shift[1] * k)))

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize:
            self.finish()
        return False

    def finish(self):
        if sip.isdeleted(self):
            return
        self._group.stop()
        parent = self.parentWidget()
        if parent is not None:
            parent.removeEventFilter(self)
        if self._shift and not sip.isdeleted(self._host):
            self._host.move(self._home)
        self.hide()
        self.deleteLater()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setOpacity(max(0.0, min(1.0, 1.0 - self._t)))
        p.drawPixmap(self.rect(), self._pix)


class Glide(QVariantAnimation):
    """Scroll a scroll area to a place slowly: `Glide(area).to(y)`. From far
    away only the last screen glides (nobody watches 3,000 games pass), a
    turn of the wheel takes over, and with motion off it is just there."""

    def __init__(self, area, ms: int = MS['shelf']):
        super().__init__(area)
        self._area, self._ms = area, ms
        self.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.valueChanged.connect(lambda v: area.verticalScrollBar().setValue(int(v)))
        area.viewport().installEventFilter(self)

    def eventFilter(self, _obj, ev):
        if ev.type() == QEvent.Type.Wheel:
            self.stop()
        return False

    def to(self, value: int):
        bar = self._area.verticalScrollBar()
        value = max(bar.minimum(), min(value, bar.maximum()))
        self.stop()
        ms, far = anim_ms(self._ms), self._area.viewport().height()
        if ms and self._area.isVisible():
            start = max(value - far, min(value + far, bar.value()))
            bar.setValue(start)
            if start != value:
                self.setDuration(ms)
                self.setStartValue(start)
                self.setEndValue(value)
                self.start()
                return
        bar.setValue(value)


def settle_in(host, ms: int = MS['page'], shift=(0, 8), lag: int = 0):
    """The page `host` has just been made current: let it fade in (and, at
    Full, glide in from `shift` px away) over `ms`, after `lag`. The old page
    is already gone and the new one is live and focused at once; nothing is
    grabbed. A fade, so Reduced keeps it without the glide; Off does nothing."""
    d = anim_ms(ms, 'fade')
    if d <= 0 or host is None or sip.isdeleted(host) or not host.isVisible():
        return None
    parent = host.parentWidget()
    if parent is None or parent.width() <= 0 or parent.height() <= 0:
        return None
    for old in parent.findChildren(_Cover, 'motionCover', Qt.FindChildOption.FindDirectChildrenOnly):
        old.finish()
    moves = anim_ms(ms, 'move') > 0 and shift and any(shift)
    return _Cover(parent, host, d, anim_ms(lag, 'fade'), tuple(shift) if moves else None)


class _Pulse(QWidget):
    """A mouse-transparent, NoFocus child over a button: a highlight band that
    sweeps along it (Full) or a soft breathing (Reduced) while a pulse is on,
    and a short bright flash on press. Its own ~30 fps child timer runs only
    while on and the host is visible; hiding the host stops it."""
    TICK_MS = 33
    PERIOD_MS = 1400

    def __init__(self, host):
        super().__init__(host)
        self.setObjectName('motionPulse')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._host, self._on, self._phase, self._flash = host, False, 0.0, 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self._tick)
        host.installEventFilter(self)
        self.hide()

    def mode(self) -> str:
        return 'sweep' if level() == 'full' else 'breathe'

    def _get_flash(self):
        return self._flash

    def _set_flash(self, v):
        self._flash = v
        self.update()
    flashT = pyqtProperty(float, _get_flash, _set_flash)

    def set_on(self, on: bool):
        self._on = on
        self._sync()

    def flash(self):
        self.flashT = 1.0
        self._sync()
        tween(self, 'flashT', 0.0, MS['press'], 'move')
        a = self.findChild(QPropertyAnimation, 'motion:flashT')
        if a is not None:
            try:
                a.finished.disconnect(self._clear_flash)
            except TypeError:
                pass
            a.finished.connect(self._clear_flash)

    def on_pressed(self):
        press(self._host)

    def _clear_flash(self):
        self._flash = 0.0
        self._sync()

    def _sync(self):
        if sip.isdeleted(self._host):
            return
        run = self._on and level() != 'off' and self._host.isVisible()
        show = run or (self._flash > 0 and self._host.isVisible())
        if show:
            self.setGeometry(self._host.rect())
            self.raise_()
            self.show()
        else:
            self.hide()
        if run and not self.timer.isActive():
            self.timer.start()
        elif not run:
            self.timer.stop()

    def eventFilter(self, obj, ev):
        if obj is self._host and ev.type() in (QEvent.Type.Show, QEvent.Type.Hide,
                                               QEvent.Type.Resize):
            self._sync()
        return False

    def _tick(self):
        self._phase = (self._phase + self.TICK_MS / self.PERIOD_MS) % 1.0
        self.update()

    def paintEvent(self, _e):
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), R['control'], R['control'])
        p.setClipPath(clip)
        if self._on and level() != 'off':
            if self.mode() == 'sweep':
                bw = max(40.0, w * 0.4)
                x = self._phase * (w + bw) - bw
                g = QLinearGradient(x, 0, x + bw, 0)
                g.setColorAt(0.0, QColor(255, 255, 255, 0))
                g.setColorAt(0.5, QColor(255, 255, 255, 70))
                g.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.fillRect(QRectF(0, 0, w, h), g)
            else:
                import math
                a = int(18 + 18 * math.sin(self._phase * 2 * math.pi))
                p.fillRect(QRectF(0, 0, w, h), QColor(255, 255, 255, a))
        if self._flash > 0:
            p.fillRect(QRectF(0, 0, w, h), QColor(255, 255, 255, int(110 * self._flash)))


def _pulse_of(w, make: bool):
    p = w.findChild(_Pulse, 'motionPulse', Qt.FindChildOption.FindDirectChildrenOnly)
    if p is None and make:
        p = _Pulse(w)
    return p


def pulse(w, on: bool):
    """A "working" highlight on a button while `on`. Off (or motion off) leaves
    nothing running and no child made; the label still says what it says."""
    on = bool(on) and level() != 'off'
    p = _pulse_of(w, make=on)
    if p is not None:
        p.set_on(on)


def press(obj, down: bool = True):
    """Press feedback. An object with a `pressT` property (tiles, cards) tweens
    it 0 <-> 1 over MS['press']; a button gets a short bright flash. A 'move':
    Reduced and Off drop it."""
    has_prop = obj.metaObject().indexOfProperty('pressT') >= 0
    if anim_ms(MS['press'], 'move') <= 0:        # Reduced / Off: no press, nothing stuck
        if has_prop:
            tween(obj, 'pressT', 0.0, MS['press'])
        return
    if has_prop:                                  # tiles: a slow, soft settle
        tween(obj, 'pressT', 1.0 if down else 0.0, MS['tile_press' if down else 'tile_release'])
    elif down and isinstance(obj, QWidget):
        _pulse_of(obj, make=True).flash()


def flash_on_press(btn):
    """A press flash on a button, wired once (the slot is the child's, so it
    dies with the button)."""
    btn.pressed.connect(_pulse_of(btn, make=True).on_pressed)
