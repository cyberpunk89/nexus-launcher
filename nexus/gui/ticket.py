"""The ticket (w-224): a ticket-shaped call to action for theme events.

`ticket_face` is the pure part: the label, the stub text, the colour role and
the accessible name of one state (Pre-order, Buy now, Play, Now playing). The
TicketButton below paints it. While the event's `play_ticket` knob is off the
button paints exactly like the plain PlayBig it replaces."""

from collections import namedtuple
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtProperty
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import QPushButton

from .gameinfo import session_minutes
from .motion import flash_on_press, level, tween
from .theme import EVENT, FONTS, GRAD, MS, P, R

Face = namedtuple('Face', 'label stub role name')

ADMIT = "ADMIT ONE"


def ticket_face(kind: str, playing: bool, started: datetime | None, now: datetime,
                price: str | None) -> Face:
    """The face of a ticket. `kind` is 'preorder', 'buy' or 'play'; `price` is
    the lowest price as text (None: unknown, the stub is left off). Playing: the
    stub is the torn-off half and says how long the session has run."""
    if kind == 'play':
        if not playing:
            return Face("Play", ADMIT, 'accent', "Play")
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
        if not self.ticketed():
            self.setAccessibleName("")
            self.reset()
            self._clock.stop()
            return
        self.setAccessibleName(self.face().name)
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
        self.setAccessibleName(self.face().name)
        self.update()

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

    def _get_stub_t(self) -> float:
        return self._stub_t

    def _set_stub_t(self, v: float):
        self._stub_t = float(v)
        self.update()

    stub_t = pyqtProperty(float, _get_stub_t, _set_stub_t)

    # -- paint --
    def paintEvent(self, ev):
        if self._offer:
            self._offer_text()
        if not self.ticketed():
            self.setAccessibleName("")
            return super().paintEvent(ev)
        self.setAccessibleName(self.face().name)
        self._paint_ticket()

    def _paint_ticket(self):
        face = self.face()
        w, h = float(self.width()), float(self.height())
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        fill = _tint(face.role) if enabled else QColor(P['surface_2'])
        ink = QColor(P['on_accent'] if enabled else P['muted'])
        if enabled and self.isDown():
            fill = fill.darker(115)
        elif enabled and self.underMouse():
            fill = fill.lighter(108)
        sw = 0.0
        if face.stub:
            sf = self._font(0.28 * h, True)
            sw = min(w * 0.46, QFontMetrics(sf).horizontalAdvance(face.stub) + 0.5 * h)
            sw = max(sw, h * 1.25)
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
                pt.setOpacity(1.0 - 0.55 * t)
            pt.fillPath(stub, fill.darker(112))
            pen = QPen(ink, 1.2, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([2.0, 2.5])
            pt.setPen(pen)
            if t < 0.5 or level() != 'full':
                pt.drawLine(QPointF(cut, h * 0.12), QPointF(cut, h * 0.88))
            pt.setPen(ink)
            pt.setFont(self._font(0.28 * h, True))
            pt.drawText(QRectF(cut, 0, w - cut, h), Qt.AlignmentFlag.AlignCenter,
                        QFontMetrics(pt.font()).elidedText(face.stub, Qt.TextElideMode.ElideRight,
                                                           int(w - cut - 0.2 * h)))
            pt.restore()
        self._label(pt, face, QRectF(h * 0.3, 0, (cut if sw else w) - h * 0.45, h), ink)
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

    def _label(self, pt: QPainter, face: Face, area: QRectF, ink: QColor):
        """Icon and label, centred in `area`, the label shrunk to fit."""
        px = max(10.0, self.font().pixelSize() if self.font().pixelSize() > 0 else 0.34 * self.height())
        px = max(px, 0.36 * self.height())
        icon = self.icon()
        isz = self.iconSize().width() if not icon.isNull() else 0
        gap = 0.3 * isz if isz else 0.0
        f = self._font(px, True)
        while px > 9 and QFontMetrics(f).horizontalAdvance(face.label) + isz + gap > area.width():
            px -= 1
            f = self._font(px, True)
        pt.setFont(f)
        tw = QFontMetrics(f).horizontalAdvance(face.label)
        x = area.x() + max(0.0, (area.width() - tw - isz - gap) / 2)
        if isz:
            pm = icon.pixmap(self.iconSize(), QIcon.Mode.Normal if self.isEnabled()
                             else QIcon.Mode.Disabled)
            pt.drawPixmap(QPointF(x, area.center().y() - isz / 2), pm)
            x += isz + gap
        pt.setPen(ink)
        pt.drawText(QRectF(x, area.y(), tw + 2, area.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, face.label)
