"""The ticket (w-224): a ticket-shaped call to action for theme events.

`ticket_face` is the pure part: the label, the stub text, the colour role and
the accessible name of one state (Pre-order, Buy now, Play, Now playing). The
TicketButton below paints it. While the event's `play_ticket` knob is off the
button paints exactly like the plain PlayBig it replaces; with `play_style`
'drip' (Vespers, w-238) a drip gathers under its lower-right corner while the
pointer rests on it, at Motion Full only (a tail widget beside it, since a
button can't paint below its own edge)."""

from collections import namedtuple
from datetime import datetime

from PyQt6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt, QTimer, pyqtProperty
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter,
                         QPainterPath, QPen, QTransform)
from PyQt6.QtWidgets import QPushButton, QWidget

from nexus.platform import profile

from .gameinfo import session_minutes
from .motion import flash_on_press, level, tween
from .theme import EVENT, event_piece, FONTS, GRAD, MS, P, R, tour_now

Face = namedtuple('Face', 'label stub role name')

ADMIT = "ADMIT ONE"


def admit_text() -> str:
    """What the Play ticket's stub says: ADMIT ONE, or tonight's town
    while the worn event is on tour ("KURE"; the year wouldn't fit)."""
    tour = tour_now(profile.today())
    if tour is None:
        return ADMIT
    return tour[1][tour[0]]['place'].upper()


def ticket_face(kind: str, playing: bool, started: datetime | None, now: datetime,
                price: str | None) -> Face:
    """The face of a ticket. `kind` is 'preorder', 'buy' or 'play'; `price` is
    the lowest price as text (None: unknown, the stub is left off). Playing: the
    stub is the torn-off half and says how long the session has run."""
    if kind == 'play':
        if not playing:
            return Face("Play", admit_text(), 'accent', "Play")
        mins = session_minutes({'playing': True, 'session_start': started}, now)
        if mins is None:
            return Face("NOW PLAYING", '', 'accent', "Now playing")
        return Face("NOW PLAYING", f"{mins} MIN", 'accent',
                    f"Now playing, {mins} minute{'' if mins == 1 else 's'}")
    label, role = ("Pre-order", 'partner') if kind == 'preorder' else ("Buy now", 'accent')
    if not price:
        return Face(label, '', role, label)
    return Face(label, f"Lowest {price}", role, f"{label}, lowest price {price}")


PLAY_WORDS = ("Play", "Playing", "Resume")       # the labels that carry the Play ticket's stub
NOW_PLAYING = "NOW PLAYING"


def _tint(role: str) -> QColor:
    return QColor(GRAD['dusk'][1] if role == 'partner' else P['accent'])


class DripTail(QWidget):
    """The drip under a TicketButton (play_style 'drip', R3-Blood Play A):
    laid over the button's window (so no row or card clips it), never in a
    layout, mouse-transparent. While the pointer rests on Play it gathers under the
    lower-right corner: a short stalk grows first, then a round bead swells
    at its tip (`t`, 0 to 1). On click it lets go: the bead falls and fades
    (`fall`, 0 to 1). A procedural teardrop, crimson to dried blood."""

    BEAD, LENGTH, FALL = 0.22, 0.60, 0.9     # bead across, full length, fall: shares of h
    STALK = 0.55                             # the share of t the stalk takes; the bead after
    INSET = 0.42                             # its centre from the button's right edge (x h)

    def __init__(self, button: 'TicketButton'):
        super().__init__(button.window())
        self.button = button
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("")
        button.destroyed.connect(self.deleteLater)

    def place(self):
        b = self.button
        h = max(1, b.height())
        w = round(h * self.BEAD) + 6
        tall = round(h * (self.LENGTH + self.FALL)) + 6
        corner = b.mapTo(self.parentWidget(), QPoint(b.width(), b.height()))
        cx = corner.x() - round(h * self.INSET)
        self.setGeometry(cx - w // 2, corner.y() - 1, w, tall)
        self.raise_()

    def shape(self, t: float, fall: float = 0.0) -> QPainterPath:
        """The drop at `t` (gathered) and `fall` (let go), in this widget's
        coordinates: a tapered stalk from the button's edge and a bead at
        its tip, the bead's top drawn to a point (a teardrop)."""
        h = max(1, self.button.height())
        cx = self.width() / 2
        stalk = min(1.0, max(0.0, t / self.STALK))
        bead = min(1.0, max(0.0, (t - self.STALK * 0.8) / (1 - self.STALK * 0.8)))
        d = h * self.BEAD * bead
        tip = h * (self.LENGTH * 0.62) * stalk          # where the bead hangs
        path = QPainterPath()
        if fall <= 0:
            top_w, low_w = h * 0.13, h * 0.055 + d * 0.25
            path.moveTo(cx - top_w / 2 - h * 0.05, 0)       # a meniscus where it leaves the edge
            path.cubicTo(cx - top_w / 2, h * 0.02, cx - low_w / 2, tip * 0.45, cx - low_w / 2, tip)
            path.lineTo(cx + low_w / 2, tip)
            path.cubicTo(cx + low_w / 2, tip * 0.45, cx + top_w / 2, h * 0.02,
                         cx + top_w / 2 + h * 0.05, 0)
            path.closeSubpath()
        else:
            tip += h * self.FALL * fall * fall               # it drops, faster as it goes
        if d > 0.5:
            r = d / 2
            cy = tip + r * 0.9
            drop = QPainterPath()
            drop.moveTo(cx, cy - r * 1.9)                    # the point, up into the stalk
            drop.cubicTo(cx + r * 0.25, cy - r * 1.3, cx + r, cy - r * 0.6, cx + r, cy)
            drop.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), 0, -180)
            drop.cubicTo(cx - r, cy - r * 0.6, cx - r * 0.25, cy - r * 1.3, cx, cy - r * 1.9)
            path = path.united(drop)
        return path

    def paintEvent(self, ev):
        from . import effects
        b = self.button
        t, fall = b._drip_t, b._fall_t
        if t <= 0.01:
            return
        path = self.shape(t, fall)
        if path.isEmpty():
            return
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setOpacity(1.0 - fall)
        g = QLinearGradient(0.0, 0.0, 0.0, max(1.0, path.boundingRect().bottom()))
        g.setColorAt(0.0, QColor(P['accent']))
        g.setColorAt(1.0, effects.blood(P['accent']))
        pt.fillPath(path, QBrush(g))
        pt.end()


class TicketButton(QPushButton):
    """PlayBig as a ticket while the play_ticket knob is on: notched ends, a
    dashed perforation and a stub on the right. Idle Play carries ADMIT ONE;
    while the game runs the stub tears off and hangs, and the ticket says NOW
    PLAYING with the minutes so far. The sleeve's CTA is the same ticket with
    a price stub (set_offer). Knob off: it paints like any PlayBig.

    `game` is a callable giving the game dict (for `playing` and
    `session_start`); without it the text says whether the game runs."""

    def __init__(self, text: str = "Play", game=None, parent=None):
        super().__init__(text, parent)
        self.setObjectName("PlayBig")
        self._game = game
        self._offer: tuple[str, str | None] | None = None
        self._stub_t = 0.0
        self._target = 0.0
        self._drip_t = 0.0                        # play_style 'drip': how far it has gathered
        self._fall_t = 0.0                        # and how far it has fallen once let go
        self._tail: DripTail | None = None
        self._face: Face | None = None            # what paintEvent draws (set by _relayout)
        self._fit: dict = {}
        flash_on_press(self)
        self._clock = QTimer(self)
        self._clock.setObjectName('ticketClock')
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self._sync()

    # -- state --
    def ticketed(self) -> bool:
        return bool(EVENT['knobs'].get('play_ticket'))

    def set_offer(self, kind: str, price: str | None):
        """Pre-order or Buy now with the lowest price on the stub (or none)."""
        self._offer = (kind, price)
        self._offer_text()
        self._sync()

    def _offer_text(self):
        """The plain button's words; the ticket draws the face itself."""
        f = self.face()
        want = f.label if self.ticketed() or not f.stub else f"{f.label} · {f.stub.split(' ', 1)[1]}"
        if self.text() != want:
            QPushButton.setText(self, want)

    def _g(self) -> dict | None:
        try:
            return self._game() if self._game else None
        except (IndexError, KeyError, AttributeError):      # the host has no game yet
            return None

    def _playing(self) -> bool:
        if self._offer:
            return False
        g = self._g()
        return bool(g.get('playing')) if g is not None else self.text() == "Playing"

    def face(self) -> Face:
        if self._offer:
            return ticket_face(self._offer[0], False, None, datetime.now(), self._offer[1])
        playing = self._playing()
        if not playing and self.text() not in PLAY_WORDS:
            return Face(self.text(), '', 'accent', self.text())      # Install, Resume install ...
        g = self._g()
        return ticket_face('play', playing, g.get('session_start') if g else None,
                           datetime.now(), None)

    def _torn(self) -> bool:
        return self.ticketed() and self.face().label == NOW_PLAYING

    def setText(self, text: str):
        super().setText(text)
        self._sync()

    def _sync(self):
        if self._offer:
            self._offer_text()
        if not self.ticketed():
            self.setAccessibleName("")
            self._face, self._fit = None, {}
            self.reset()
            self._clock.stop()
            self.update()
            return
        self._relayout()
        target = 1.0 if self._torn() else 0.0
        if target != self._target:
            self._target = target
            tween(self, 'stub_t', target, MS['ticket'], 'fade')
        self._sync_clock()
        self.update()

    def _sync_clock(self):
        want = self._torn() and self.isVisible()
        if want != self._clock.isActive():
            self._clock.start() if want else self._clock.stop()

    def _tick(self):
        self._relayout()
        self.update()

    def _relayout(self):
        """Everything paintEvent needs that costs something: the face, the
        accessible name, the stub width and the fitted fonts. Runs on state,
        clock and size changes, never while painting."""
        face = self.face()
        self._face = face
        self.setAccessibleName(face.name)
        w, h = float(self.width()), float(self.height())
        sw = 0.0
        sf = self._font(0.28 * h, True)
        if face.stub:
            sw = min(w * 0.46, QFontMetrics(sf).horizontalAdvance(face.stub) + 0.5 * h)
            sw = max(sw, h * 1.25)
        area = QRectF(h * 0.3, 0, (w - sw if sw else w) - h * 0.45, h)
        px = max(10.0, self.font().pixelSize() if self.font().pixelSize() > 0 else 0.34 * h)
        px = max(px, 0.36 * h)
        icon = self.icon()
        # (no Play icon on a game that runs: it is the disabled one, grey)
        isz = self.iconSize().width() if not icon.isNull() and face.label != NOW_PLAYING else 0
        gap = 0.3 * isz if isz else 0.0
        f = self._font(px, True)
        while px > 9 and QFontMetrics(f).horizontalAdvance(face.label) + isz + gap > area.width():
            px -= 1
            f = self._font(px, True)
        stub_text = QFontMetrics(sf).elidedText(face.stub, Qt.TextElideMode.ElideRight,
                                                int(w - (w - sw) - 0.2 * h))
        self._fit = {'sw': sw, 'stub_font': sf, 'stub_text': stub_text, 'area': area, 'font': f,
                     'tw': QFontMetrics(f).horizontalAdvance(face.label), 'isz': isz, 'gap': gap}

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.ticketed():
            self._relayout()
        self._place_tail()

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() in (ev.Type.FontChange, ev.Type.StyleChange) and self.ticketed() and self._face:
            self._relayout()

    def reset(self):
        """Stub back on (the game closed, or the page went away)."""
        self._target = 0.0
        tween(self, 'stub_t', 0.0, 0)
        self._stub_t = 0.0

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._clock.stop()
        tween(self, 'fall_t', 0.0, 0)
        tween(self, 'drip_t', 0.0, 0)

    # -- the drip (play_style 'drip', w-238) --
    def dripping(self) -> bool:
        """A drip gathers under it: the knob is 'drip' (no ticket), the
        effects gate is open and Motion is Full (reduced or off: nothing)."""
        return not self.ticketed() and event_piece('play_style', 'drip') and level() == 'full'

    def enterEvent(self, ev):
        super().enterEvent(ev)
        if self.dripping() and self.isEnabled():
            if self._tail is None or self._tail.parentWidget() is not self.window():
                if self._tail is not None:               # another window: the old one goes
                    self._tail.hide()
                    self._tail.deleteLater()
                self._tail = DripTail(self) if self.window() is not self else None
            if self._tail is not None:
                self._tail.place()
                self._tail.show()
                tween(self, 'drip_t', 1.0, MS['drip'], 'move', QEasingCurve.Type.InOutSine)

    def leaveEvent(self, ev):
        super().leaveEvent(ev)
        if (self._drip_t > 0 or self._tail is not None) and self._fall_t <= 0:
            tween(self, 'drip_t', 0.0, MS['base'], 'move')

    def mousePressEvent(self, ev):
        super().mousePressEvent(ev)
        self.let_go()

    def let_go(self):
        """Clicked: a gathered drip lets go, falls and fades, then is gone."""
        if self._tail is None or self._drip_t < 0.3 or self._fall_t > 0:
            return
        anim = tween(self, 'fall_t', 1.0, MS['drip'], 'move', QEasingCurve.Type.InQuad)
        if anim is None:
            self._end_fall()
        else:
            anim.finished.connect(self._end_fall, Qt.ConnectionType.SingleShotConnection)

    def _end_fall(self):
        tween(self, 'drip_t', 0.0, 0)
        self._fall_t = 0.0
        if self._tail is not None:
            self._tail.hide()

    def moveEvent(self, ev):
        super().moveEvent(ev)
        self._place_tail()

    def _place_tail(self):
        """The drip follows the button when the layout moves or resizes it."""
        tail = getattr(self, '_tail', None)
        if tail is not None and tail.parentWidget() is self.window():
            tail.place()

    def _get_drip_t(self) -> float:
        return self._drip_t

    def _set_drip_t(self, v: float):
        self._drip_t = float(v)
        if self._tail is not None:
            if self._drip_t <= 0.0:
                self._tail.hide()
            else:
                self._tail.place()
                self._tail.update()

    drip_t = pyqtProperty(float, _get_drip_t, _set_drip_t)

    def _get_fall_t(self) -> float:
        return self._fall_t

    def _set_fall_t(self, v: float):
        self._fall_t = float(v)
        if self._tail is not None:
            self._tail.update()

    fall_t = pyqtProperty(float, _get_fall_t, _set_fall_t)

    def _get_stub_t(self) -> float:
        return self._stub_t

    def _set_stub_t(self, v: float):
        self._stub_t = float(v)
        self.update()

    stub_t = pyqtProperty(float, _get_stub_t, _set_stub_t)

    # -- paint --
    def paintEvent(self, ev):
        if not self.ticketed():
            return super().paintEvent(ev)
        if self._face is None:
            self._relayout()
        self._paint_ticket()

    def _paint_ticket(self):
        face = self._face
        fit = self._fit
        w, h = float(self.width()), float(self.height())
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        # A running game's button is disabled (nothing to press), not greyed out.
        enabled = self.isEnabled()
        lit = enabled or face.label == NOW_PLAYING
        fill = _tint(face.role) if lit else QColor(P['surface_2'])
        ink = QColor(P['on_accent'] if lit else P['muted'])
        if enabled and self.isDown():
            fill = fill.darker(115)
        elif enabled and self.underMouse():
            fill = fill.lighter(108)
        sw = fit['sw']
        cut = w - sw                                  # the perforation
        body = self._outline(w, h)
        left = QPainterPath()
        left.addRect(QRectF(0, 0, cut if sw else w, h))
        main = body.intersected(left)
        pt.fillPath(main, fill)
        if sw:
            stub = body.intersected(self._rect_path(cut, 0, w - cut, h))
            t = self._stub_t
            pt.save()
            if level() == 'full':
                tr = QTransform()
                mx, my = (cut + w) / 2, h / 2           # hangs from the tear: tilts and sags
                tr.translate(mx, my + 2 * t).rotate(6 * t).scale(1 - 0.1 * t, 1 - 0.1 * t).translate(-mx, -my)
                pt.setTransform(tr, True)
            else:
                pt.setOpacity(1.0 - 0.2 * t)
            pt.fillPath(stub, fill.darker(112))
            pen = QPen(ink, 1.2, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([2.0, 2.5])
            pt.setPen(pen)
            if t < 0.5 or level() != 'full':
                pt.drawLine(QPointF(cut, h * 0.12), QPointF(cut, h * 0.88))
            pt.setPen(ink)
            pt.setFont(fit['stub_font'])
            pt.drawText(QRectF(cut, 0, w - cut, h), Qt.AlignmentFlag.AlignCenter, fit['stub_text'])
            pt.restore()
        self._label(pt, face, fit, ink)
        if self.hasFocus():
            pt.setPen(QPen(QColor(P['text']), 2))
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.drawPath(self._outline(w, h, 1.0))
        pt.end()

    @staticmethod
    def _rect_path(x, y, w, h) -> QPainterPath:
        p = QPainterPath()
        p.addRect(QRectF(x, y, w, h))
        return p

    @staticmethod
    def _outline(w: float, h: float, inset: float = 0.0) -> QPainterPath:
        """The ticket: a rounded rectangle with a half-round notch cut out of
        the middle of each end."""
        rad = min(float(R['sm']), h / 4)
        path = QPainterPath()
        path.addRoundedRect(QRectF(inset, inset, w - 2 * inset, h - 2 * inset), rad, rad)
        n = 0.17 * h
        for cx in (0.0, w):
            hole = QPainterPath()
            hole.addEllipse(QPointF(cx, h / 2), n, n)
            path = path.subtracted(hole)
        return path

    def _font(self, px: float, bold: bool = False) -> QFont:
        f = QFont(self.font())
        f.setFamily(FONTS.display)
        f.setPixelSize(max(8, int(px)))
        f.setBold(bold)
        return f

    def _label(self, pt: QPainter, face: Face, fit: dict, ink: QColor):
        """Icon and label, centred in the fitted area (see _relayout)."""
        area, isz, gap, tw = fit['area'], fit['isz'], fit['gap'], fit['tw']
        pt.setFont(fit['font'])
        x = area.x() + max(0.0, (area.width() - tw - isz - gap) / 2)
        if isz:
            pm = self.icon().pixmap(self.iconSize(), QIcon.Mode.Normal if self.isEnabled()
                                    else QIcon.Mode.Disabled)
            pt.drawPixmap(QPointF(x, area.center().y() - isz / 2), pm)
            x += isz + gap
        pt.setPen(ink)
        pt.drawText(QRectF(x, area.y(), tw + 2, area.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, face.label)
