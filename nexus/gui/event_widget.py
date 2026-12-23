"""The event Home widget engine (w-224).

One widget, several layouts. A Layout draws the card's body and says when the
card has anything to show; the EventWidget picks the layout from the worn
event's `home_widget` knob ('advent' → the Advent doors, 'countdown' → the
record sleeve, or with `widget_art` 'plaque' the stone plaque, w-238, and
'player' the rendered record player, w-283). AdventWidget (advent.py) is the same widget with the advent
layout pinned, so a saved Home with kind `advent` keeps loading."""

import math
from datetime import date

from PyQt6.QtCore import QElapsedTimer, QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetrics, QPainter,
    QPainterPath, QPen, QPolygonF, QRadialGradient, QTransform)
from PyQt6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from nexus import gamedb
from nexus.events import MONTHS
from nexus.platform import profile

from . import effects, home_feed, motion
from .common import has_wishlist
from .dashboard import _visible_games
from .gameinfo import is_installed
from .insight_widgets import _day, InsightWidget
from .theme import EVENT, event_piece, FONTS, FS, G, GRAD, jp_text, P, R, scaled, SP, tour_now
from .ticket import TicketButton
from .widgets import label, plain_label

LAYOUTS: dict[str, type] = {}                 # layout key -> Layout class

# The home_widget knob's value -> the layout that draws it.
KNOB_LAYOUT = {'advent': 'advent', 'countdown': 'sleeve'}


def layout(key: str):
    """Register a Layout class under `key`."""
    def add(cls):
        LAYOUTS[key] = cls
        return cls
    return add


class Layout:
    """One way to draw the event card. It keeps its own state (the Advent pick
    lives here) and reaches the card through `self.w`."""

    def __init__(self, w: 'EventWidget'):
        self.w = w

    def has_content(self, hub) -> bool:
        return True

    def signature(self, hub):
        raise NotImplementedError

    def build(self, hub):
        raise NotImplementedError

    def paint_behind(self):
        """What the layout draws on the card itself, behind its widgets."""


class EventWidget(InsightWidget):
    """The card for the worn theme event. A subclass pins a layout with LAYOUT;
    the generic kind picks it from the knob."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'event', "Special event", G['gift'], 'dusk', None
    LAYOUT: str | None = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lays: dict[str, Layout] = {}

    def layout_key(self, hub) -> str | None:
        if self.LAYOUT:
            return self.LAYOUT
        key = KNOB_LAYOUT.get(EVENT['knobs'].get('home_widget'))
        if key == 'sleeve' and EVENT['knobs'].get('widget_art') in ('plaque', 'crown', 'player'):
            return EVENT['knobs']['widget_art']  # on stone, in thorns (w-238), a record player
        return key

    def lay(self, hub) -> Layout | None:
        key = self.layout_key(hub)
        if key not in LAYOUTS:
            return None
        if key not in self._lays:
            self._lays[key] = LAYOUTS[key](self)
        return self._lays[key]

    def has_content(self, hub):
        lay = self.lay(hub)
        return lay is not None and lay.has_content(hub)

    def signature(self, hub):
        lay = self.lay(hub)
        return (self.layout_key(hub), lay.signature(hub) if lay is not None else None)

    def build(self, hub):
        lay = self.lay(hub)
        if lay is not None:
            lay.build(hub)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        lay = self.lay(self._hub) if self._hub is not None else None
        if lay is not None:
            lay.paint_behind()


# ---- the record sleeve's pure rules (no Qt, no clock) ----
RECORD_IN = 0.15                # how far a record peeks out a month or more before the day
RECORD_DAYS = 30


def sleeve_state(release: date | None, today: date, owned: bool) -> str:
    """'owned' (Play), 'countdown' (before the day: Pre-order) or 'out' (Buy now)."""
    if owned:
        return 'owned'
    return 'countdown' if release is not None and today < release else 'out'


def record_out(days_left: int | None) -> float:
    """How far the record is out of its sleeve, 0 to 1: a sliver a month
    before, all the way out on the day."""
    if days_left is None or days_left <= 0:
        return 1.0
    return RECORD_IN + (1.0 - RECORD_IN) * (1.0 - min(days_left, RECORD_DAYS) / RECORD_DAYS)


def countdown_text(release: date | None, today: date) -> str:
    left = (release - today).days if release is not None else None
    if left is None or left < 0:
        return "Out now"
    return "Out today" if left == 0 else "Tomorrow" if left == 1 else f"{left} days to go"


def event_price(summary: dict | None, appid) -> str | None:
    """The lowest current price ("€41.14") of a game from the cached Deals
    summary, looking only at the wishlist and the library; None when Game-db
    has no price for it. Nothing is fetched."""
    try:
        want = int(appid)
    except (TypeError, ValueError):
        return None
    for part in ('wishlist', 'library'):
        rows = (summary or {}).get(part)
        for g in rows if isinstance(rows, list) else ():
            if not isinstance(g, dict):
                continue
            try:
                same = int(g.get('appid')) == want
            except (TypeError, ValueError):
                continue
            if same:
                text, _pre = gamedb.price_line(g)
                if text != "No price yet":
                    return text.split(' · ')[0]
    return None


# ---- the record sleeve ----
def _event(hub):
    """The worn event with a game to show, or None."""
    key = EVENT.get('key')
    ev = next((e for e in getattr(hub, '_events_cat', ()) if e.key == key), None) if key else None
    return ev if ev is not None and ev.game else None


def _store_url(summary: dict | None, appid) -> str:
    for part in ('wishlist', 'library'):
        for g in (summary or {}).get(part) or ():
            if isinstance(g, dict) and str(g.get('appid')) == str(appid) and g.get('steamUrl'):
                return g['steamUrl']
    return f"https://store.steampowered.com/app/{int(appid)}"


class RecordSleeve(QWidget):
    """A square sleeve with a record sliding out of its right side: `out` (0 to
    1) is how far. The sleeve wears the worn look's accent and partner; the
    record's label does too. Painted from the theme, no art files."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.out = 0.15
        self.name = ""
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Record sleeve")

    def set_state(self, out: float, name: str):
        self.out, self.name = out, name
        self.update()

    def sizeHint(self):
        return QSize(int(self.height() * 1.55), self.height())

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = float(self.height())
        side = h - 2
        accent, partner = QColor(P['accent']), QColor(GRAD['dusk'][1])
        # the record: behind the sleeve, slid right by `out`
        d = side * 0.94
        cx0, cx1 = 1 + side / 2, self.width() - 1 - d / 2        # hidden .. all the way out
        cx = cx0 + self.out * (cx1 - cx0)
        c = QPointF(cx, h / 2)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(QColor(P['bg']))
        pt.drawEllipse(c, d / 2, d / 2)
        pt.setBrush(Qt.BrushStyle.NoBrush)
        for k in (0.86, 0.74, 0.62):
            pt.setPen(QPen(QColor(255, 255, 255, 22), 1))
            pt.drawEllipse(c, d / 2 * k, d / 2 * k)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(partner)
        pt.drawEllipse(c, d * 0.2, d * 0.2)
        pt.setBrush(accent)
        pt.drawEllipse(c, d * 0.13, d * 0.13)
        pt.setBrush(QColor(P['bg']))
        pt.drawEllipse(c, d * 0.025, d * 0.025)
        # the sleeve in front
        r = QRectF(1, 1, side, side)
        path = QPainterPath()
        path.addRoundedRect(r, R['sm'], R['sm'])
        pt.fillPath(path, accent)
        pt.setClipPath(path)
        pt.fillRect(QRectF(1, 1 + side * 0.62, side, side * 0.12), partner)
        pt.setClipping(False)
        f = QFont(FONTS.ui)                            # the game's title: always the UI face
        f.setPixelSize(max(9, int(side * 0.115)))
        f.setBold(True)
        pt.setFont(f)
        pt.setPen(QColor(P['on_accent']))
        text = self.name.upper()
        pt.drawText(QRectF(7, 1 + side * 0.08, side - 12, side * 0.4),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                    text)
        pt.end()


class TourLine(QWidget):
    """Tonight's stop of the event's tour: "Tonight: Kure, 1929" after a dot
    for each stop on a line, the ones played filled, tonight's in a ring."""
    DOT, STEP = 5, 13                    # a dot's width and the way to the next

    def __init__(self, at: int, stops: tuple):
        super().__init__()
        self.at, self.stops = at, stops
        self.text = f"Tonight: {stops[at]['place']}, {stops[at]['year']}"
        self.setAccessibleName(self.text)
        self.setToolTip(" · ".join(f"{s['place']} {s['year']}" for s in stops))
        self.line = label(self.text, "Muted")
        row = QHBoxLayout(self)
        row.setContentsMargins(self._route() + SP['2'], 0, 0, 0)
        row.addWidget(self.line, 1)

    def _route(self) -> int:
        return scaled(self.STEP) * (len(self.stops) - 1) + 2 * scaled(self.DOT)

    def paintEvent(self, _ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        y, d, step = self.height() / 2, scaled(self.DOT), scaled(self.STEP)
        rest, on = QColor(P['muted']), QColor(P['accent'])
        for i in range(len(self.stops)):
            x = d + i * step
            if i:
                pt.setPen(QPen(on if i <= self.at else rest, 1.5))
                pt.drawLine(QPointF(x - step + d * 0.9, y), QPointF(x - d * 0.9, y))
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(on if i <= self.at else rest)
            pt.drawEllipse(QPointF(x, y), d / 2, d / 2)
            if i == self.at:
                pt.setPen(QPen(on, 1.2))
                pt.setBrush(Qt.BrushStyle.NoBrush)
                pt.drawEllipse(QPointF(x, y), d * 0.9, d * 0.9)
        pt.end()


@layout('sleeve')
class SleeveLayout(Layout):
    """"Upcoming show": the game of the event on a record sleeve with the days
    to go and a ticket button, Pre-order before the day, Buy now from it, Play
    when you own it. The price is the cached Deals summary's lowest."""

    def today(self, hub) -> date:
        return profile.other_day() or _day((self.w.data(hub) or {}).get('today')) or home_feed.today()

    def _summary(self, hub) -> dict:
        if not getattr(hub, 'config', None) or not has_wishlist(hub):
            return {}
        try:
            return hub.dealspage._data() or {}
        except AttributeError:
            return {}

    def _state(self, hub) -> dict | None:
        ev = _event(hub)
        if ev is None:
            return None
        today = self.today(hub)
        mine = next((g for g in _visible_games(hub)
                     if ev.appid is not None and str(g.get('appid')) == str(ev.appid)), None)
        st = sleeve_state(ev.release, today, mine is not None)
        summary = self._summary(hub)
        return {'ev': ev, 'today': today, 'g': mine, 'state': st, 'summary': summary,
                'price': event_price(summary, ev.appid)}

    def has_content(self, hub):
        return _event(hub) is not None

    def signature(self, hub):
        s = self._state(hub)
        if s is None:
            return None
        from .gameinfo import can_quick_play
        g = s['g']
        return (s['ev'].key, s['ev'].game, s['state'], countdown_text(s['ev'].release, s['today']),
                s['price'], g and (g['slug'], can_quick_play(g)), jp_text('kicker'), tour_now(s['today']))

    def build(self, hub):
        s = self._state(hub)
        if s is None:
            return
        ev, st = s['ev'], s['state']
        days = (ev.release - s['today']).days if ev.release is not None else None
        self._arrange(self._picture(days if st == 'countdown' else 0, ev.game),
                      self._words(hub, s))

    def _picture(self, days: int | None, name: str) -> QWidget:
        sleeve = RecordSleeve()
        sleeve.setFixedHeight(scaled(132 if self.w.size_ == 'wide' else 104))
        sleeve.setFixedWidth(int(sleeve.height() * 1.55))
        sleeve.set_state(record_out(days), name)
        return sleeve

    def _arrange(self, art: QWidget, col: QVBoxLayout):
        if self.w.size_ == 'wide':
            row = QHBoxLayout()
            row.setSpacing(SP['4'])
            row.addWidget(art, 0, Qt.AlignmentFlag.AlignTop)
            row.addLayout(col, 1)
            self.w.body.addLayout(row)
        else:
            self.w.body.addWidget(art, 0, Qt.AlignmentFlag.AlignLeft)
            self.w.body.addLayout(col)

    def _words(self, hub, s) -> QVBoxLayout:
        ev, st = s['ev'], s['state']
        col = QVBoxLayout()
        col.setSpacing(SP['1_5'])
        self._kickers(col, "Now showing" if st == 'owned' else "Upcoming show")
        title = plain_label(ev.game, "DashTitle", wrap=True)     # Nexus's own type: plain text
        col.addWidget(title)
        if st != 'owned':
            col.addWidget(self._countdown(countdown_text(ev.release, s['today'])))
        tour = tour_now(s['today'])
        if tour is not None:
            self.tour_line = TourLine(*tour)
            col.addWidget(self.tour_line)
        col.addSpacing(SP['1'])
        col.addWidget(self._cta(hub, s))
        col.addStretch()
        return col

    def _kickers(self, col: QVBoxLayout, text: str):
        """The event's Japanese kicker (w-199), small, above the plain one."""
        jp = jp_text('kicker')
        if jp:
            col.addWidget(self._jp_label(jp))
        col.addWidget(label(text, "AdventKicker"))

    @staticmethod
    def _jp_label(text: str) -> QWidget:
        k = label(text, "AdventKicker")
        f = QFont(k.font())
        f.setFamily(FONTS.jp)
        k.setFont(f)
        return k

    def _countdown(self, text: str) -> QWidget:
        return label(text, "Muted")

    def _cta(self, hub, s) -> TicketButton:
        g = s['g']
        url = _store_url(s['summary'], s['ev'].appid) if s['ev'].appid is not None else ''
        if s['state'] == 'owned':
            b = TicketButton("Play", game=lambda: g)
            b.clicked.connect(lambda _=False: self.w.play(hub, g))
        else:
            b = TicketButton("")
            b.set_offer('preorder' if s['state'] == 'countdown' else 'buy', s['price'])
            b.clicked.connect(lambda _=False: self._open(hub, url))
        if s['state'] != 'owned' and not url:
            b.setEnabled(False)                          # nowhere to send it
        b.setMinimumHeight(scaled(40))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b

    @staticmethod
    def _open(hub, url: str):
        page = getattr(hub, 'dealspage', None)
        if url and page is not None:
            page._open(url)


# ---- the record player (Showtime, w-283) ----
SUNRISE = 7                        # days the sleeve's sun takes to rise
TURN_S = 4.0                       # one turn of the record: slower than the real 1.8
SPIN_UP, SPIN_DOWN = 0.9, 1.6      # seconds to full speed, and to a stop


def spin_step(speed: float, on: bool, dt: float) -> float:
    """The record's speed (0 to 1) `dt` seconds later: a motor, not a switch."""
    return min(1.0, speed + dt / SPIN_UP) if on else max(0.0, speed - dt / SPIN_DOWN)


def sleeve_picture(event: str, days: int | None) -> str:
    """The sleeve for `days` to go: its sun rises day by day, whole on the
    day. More days than there are pictures: the lowest sun."""
    for n in range(min(days or 0, SUNRISE), 0, -1):
        if effects.art_image(event, f'record-sleeve-{n}', 64) is not None:
            return f'record-sleeve-{n}'
    return 'record-sleeve'


class RecordPlayer(QWidget):
    """The event's rendered record player, with its sleeve beside it when there
    is room. The record turns while the pointer is on the card `host`. Only the
    label and a sheen on the vinyl are turned: the player is a still picture,
    and what stands in front of the record (arm, spindle) is laid on top."""
    SLEEVE = 0.80                  # the sleeve's height, as a share of the player's
    LAP = 0.14                     # how far the player stands in front of it

    def __init__(self, host: QWidget, event: str, height: int, sleeve: bool,
                 days: int | None = None):
        super().__init__()
        self.host, self.event, self.sleeve = host, event, sleeve
        self.cover = sleeve_picture(event, days)
        self.angle, self.speed = 0.0, 0.0
        self.setAccessibleName("Record player")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._w = self._width('record-player', height)
        self._sw = self._width(self.cover, round(height * self.SLEEVE)) if sleeve else 0
        self.setFixedSize(self._w + (self._sw - round(self._w * self.LAP) if self._sw else 0), height)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        host.installEventFilter(self)

    @staticmethod
    def ready(event: str) -> bool:
        """Whether every picture it needs can be read."""
        return effects.art_place(event, 'record-player') is not None and all(
            effects.art_image(event, n, 64) is not None
            for n in ('record-player', 'record-player-front', 'record-label'))

    def _width(self, name: str, height: int) -> int:
        img = effects.art_image(self.event, name, height)
        return round(height * img.width() / img.height()) if img is not None else 0

    def _player(self) -> QRectF:
        return QRectF(self.width() - self._w, 0, self._w, self.height())

    def _square(self) -> QPolygonF:
        """The corners of the square around the record, in this widget."""
        r = self._player()
        return QPolygonF([QPointF(r.x() + x * r.width(), r.y() + y * r.height())
                          for x, y in effects.art_place(self.event, 'record-player')['square']])

    # -- the motor --
    def eventFilter(self, obj, ev):
        if obj is self.host and ev.type() == QEvent.Type.Enter and motion.level() == 'full' \
                and not self._timer.isActive():
            self._clock.start()
            self._timer.start()
        return super().eventFilter(obj, ev)

    def _wanted(self) -> bool:
        return self.host.underMouse() and self.isVisible() and motion.level() == 'full'

    def _tick(self):
        self.advance(min(0.05, self._clock.restart() / 1000), self._wanted())

    def advance(self, dt: float, on: bool):
        self.speed = spin_step(self.speed, on, dt)
        if self.speed <= 0.0 and not on:
            self._timer.stop()                     # at rest: no timer, no repaints
            return
        self.angle = (self.angle + 360.0 / TURN_S * self.speed * dt) % 360.0
        self.update(self._square().boundingRect().toAlignedRect())

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._timer.stop()
        self.speed = 0.0

    # -- the picture --
    def paintEvent(self, _ev):
        pt = QPainter(self)
        pt.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        dpr, h, r = max(1.0, self.devicePixelRatioF()), self.height(), self._player()

        def picture(name, height):
            return effects.art_image(self.event, name, math.ceil(height * dpr))
        if self._sw:
            sh = round(h * self.SLEEVE)
            pt.drawImage(QRectF(0, h - sh, self._sw, sh), picture(self.cover, sh))
        pt.drawImage(r, picture('record-player', h))
        square = self._square()
        flat = QTransform()
        if QTransform.squareToQuad(square, flat):
            pt.save()
            pt.setTransform(flat, True)
            pt.translate(0.5, 0.5)
            pt.rotate(self.angle)
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(self._sheen())
            pt.drawEllipse(QPointF(0, 0), 0.47, 0.47)
            share = effects.art_place(self.event, 'record-player')['label'] / 2
            across = math.hypot(square[1].x() - square[0].x(), square[1].y() - square[0].y())
            pt.drawImage(QRectF(-share, -share, 2 * share, 2 * share),
                         picture('record-label', max(16, across * share * 3)))
            pt.restore()
        pt.setClipRect(square.boundingRect())
        pt.drawImage(r, picture('record-player-front', h))
        pt.end()

    @staticmethod
    def _sheen() -> QBrush:
        """Two soft streaks on the vinyl: what shows a black record turning."""
        g = QConicalGradient(0, 0, 0)
        for at, alpha in ((0, 0), (0.06, 26), (0.12, 0), (0.5, 0), (0.56, 16), (0.62, 0), (1, 0)):
            g.setColorAt(at, QColor(255, 255, 255, alpha))
        return QBrush(g)


class TourList(QWidget):
    """The event's whole tour as a set list, for the middle of the wide card:
    a stop a row down a line, its town and year, tonight's in the accent."""
    ROW, WIDTH = 21, 148

    def __init__(self, at: int, stops: tuple):
        super().__init__()
        self.at, self.stops = at, stops
        self.setFixedSize(scaled(self.WIDTH), scaled(self.ROW) * (len(stops) + 1))
        self.setAccessibleName(f"Tonight: {stops[at]['place']}, {stops[at]['year']}")

    def paintEvent(self, _ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        row, d = scaled(self.ROW), scaled(6)
        rest, on = QColor(P['muted']), QColor(P['accent'])
        f = QFont(FONTS.ui)
        f.setPixelSize(FS['xs'])
        f.setWeight(QFont.Weight.DemiBold)
        pt.setFont(f)
        pt.setPen(on)
        pt.drawText(QRectF(d * 3, 0, self.width(), row),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "On tour")
        f.setPixelSize(FS['sm'])
        for i, stop in enumerate(self.stops):
            c = QPointF(d + 1, row * (i + 1.5))
            if i:
                pt.setPen(QPen(on if i <= self.at else rest, 1.5))
                pt.drawLine(QPointF(c.x(), c.y() - row + d), QPointF(c.x(), c.y() - d))
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(on if i <= self.at else rest)
            pt.drawEllipse(c, d / 2, d / 2)
            if i == self.at:
                pt.setPen(QPen(on, 1.2))
                pt.setBrush(Qt.BrushStyle.NoBrush)
                pt.drawEllipse(c, d * 0.9, d * 0.9)
            f.setWeight(QFont.Weight.DemiBold if i == self.at else QFont.Weight.Normal)
            pt.setFont(f)
            text = QRectF(d * 3, row * (i + 1), self.width() - d * 3, row)
            pt.setPen(QColor(P['text'] if i == self.at else P['subtext']))
            pt.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, stop['place'])
            pt.setPen(on if i == self.at else rest)
            pt.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, str(stop['year']))
        pt.end()


class ShowStage(QWidget):
    """The wide card's one row: the words, the tour in the middle, the record
    player on the right. A card too narrow for the tour in the middle says
    tonight's stop under the days."""
    TOUR_FROM = 720                             # the row's width the tour needs

    def __init__(self, words: QVBoxLayout, tour: QWidget | None, line: QWidget | None,
                 art: QWidget):
        super().__init__()
        self.tour, self.line, self.art = tour, line, art
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, SP['4'], 0)
        row.setSpacing(SP['4'])
        row.addLayout(words)
        row.addStretch(1)
        if tour is not None:
            row.addWidget(tour, 0, Qt.AlignmentFlag.AlignVCenter)
            row.addStretch(1)
        row.addWidget(art, 0, Qt.AlignmentFlag.AlignBottom)
        self._fit()

    def _fit(self):
        if self.tour is not None:
            roomy = self.width() >= scaled(self.TOUR_FROM)
            self.tour.setVisible(roomy)
            self.line.setVisible(not roomy)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()


@layout('player')
class PlayerLayout(SleeveLayout):
    """The countdown beside the event's record player (widget_art 'player'); the
    drawn sleeve when the pictures can't be shown (Glow off, High contrast, no
    WebP plugin)."""

    DAYS_PX = 46                    # the big day count on the wide card
    ARCS = (0.56, 0.74, 0.92)       # the sun's arcs: radii, as shares of the card's height

    @staticmethod
    def rendered() -> bool:
        return event_piece('widget_art', 'player') and RecordPlayer.ready(EVENT['key'])

    def signature(self, hub):
        s = super().signature(hub)
        return s and (*s, self.rendered())

    def _picture(self, days: int | None, name: str) -> QWidget:
        if not self.rendered():
            return super()._picture(days, name)
        wide = self.w.size_ == 'wide'
        return RecordPlayer(self.w, EVENT['key'], scaled(160 if wide else 150), wide, days)

    def paint_behind(self):
        """A low sun's arcs (never rays) behind the player, off the card's
        lower edge, in the look's two colours."""
        stage = self.w.findChild(ShowStage)
        if stage is None:
            return
        pt = QPainter(self.w)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.w.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(card, R['card'], R['card'])
        pt.setClipPath(clip)
        c = QPointF(stage.art.mapTo(self.w, stage.art.rect().center()).x(), card.bottom())
        for i, share in enumerate(self.ARCS):
            ink = QColor(P['accent'] if i % 2 == 0 else GRAD['dusk'][1])
            ink.setAlphaF(0.24 - 0.05 * i)
            pt.setPen(QPen(ink, card.height() * 0.045))
            pt.drawEllipse(c, card.height() * share, card.height() * share)
        pt.end()

    def _countdown(self, text: str) -> QWidget:
        """The days as a big number in the event's face, on the wide card."""
        n, _, rest = text.partition(' ')
        if self.w.size_ != 'wide' or not n.isdigit() or not self.rendered():
            return super()._countdown(text)
        box = QWidget()
        box.setAccessibleName(text)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SP['2'])
        big = label(n, "ShowDays")
        f = QFont(FONTS.display, -1, QFont.Weight.Bold)
        f.setPixelSize(scaled(self.DAYS_PX))
        # Size and face only: the colour stays the theme's text.
        big.setStyleSheet(f"font-family: '{FONTS.display}'; font-size: {f.pixelSize()}px;")
        big.setFixedHeight(round(QFontMetrics(f).capHeight() * 1.25))
        row.addWidget(big)
        row.addWidget(label(rest, "Muted"), 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch()
        return box

    def _kickers(self, col: QVBoxLayout, text: str):
        """On the wide card both on one line: the card stays low."""
        jp = jp_text('kicker')
        if self.w.size_ != 'wide' or not jp or not self.rendered():
            return super()._kickers(col, text)
        row = QHBoxLayout()
        row.setSpacing(SP['2'])
        row.addWidget(label(text, "AdventKicker"))
        row.addWidget(self._jp_label(jp))
        row.addStretch()
        col.addLayout(row)

    def _words(self, hub, s) -> QVBoxLayout:
        self.tour_line, self.tour = None, tour_now(s['today'])
        col = super()._words(hub, s)
        if self.w.size_ == 'wide' and self.rendered():
            for i in range(col.count()):
                b = col.itemAt(i).widget()
                if isinstance(b, TicketButton):
                    b.setFixedWidth(scaled(260))
                    col.setAlignment(b, Qt.AlignmentFlag.AlignLeft)
        return col

    def _arrange(self, art: QWidget, col: QVBoxLayout):
        if self.w.size_ != 'wide' or not isinstance(art, RecordPlayer):
            return super()._arrange(art, col)
        self.w.body.addWidget(ShowStage(col, TourList(*self.tour) if self.tour else None,
                                        self.tour_line, art))


# ---- the stone plaque (Vespers, w-238): free-to-play rules (no Qt, no clock) ----
def free_state(release: date | None, today: date, g: dict | None) -> str:
    """A free game's CTA: 'play' (installed), 'install' (in the library, not
    installed), 'steam' (out, not in the library: Install in Steam) or
    'wishlist' (before the day). No price and no Pre-order, ever."""
    if g is not None:
        return 'play' if is_installed(g) else 'install'
    return 'wishlist' if release is not None and today < release else 'steam'


def free_cta(state: str, appid, store_url: str) -> tuple[str, str, str | None]:
    """(the button's label, the note beside it, the URL it opens or None for
    the game's own Install / Play)."""
    if state == 'wishlist':
        return "Wishlist on Steam", "Opens the store page", store_url
    if state == 'steam':
        return "Install in Steam", "Opens Steam", f"steam://install/{int(appid)}"
    if state == 'install':
        return "Install", "In your Steam library", None
    return "Play", "", None


def plaque_lines(release: date | None, today: date) -> tuple[str, str, str, str]:
    """(kicker, the line under the title, the numeral, the word under it):
    "Coming 11 December", "Free from 11 December", "5", "days" before the
    day; "Out now", "Free to play", "11", "Dec" from it."""
    day = f"{release.day} {MONTHS[release.month - 1]}" if release is not None else ''
    if release is None or today >= release:
        return ("Out now", "Free to play", str(release.day) if release else "",
                MONTHS[release.month - 1][:3] if release else "")
    left = (release - today).days
    return f"Coming {day}", f"Free from {day}", str(left), "day" if left == 1 else "days"


class StonePlaque(QWidget):
    """A slab of the stone texture with the numeral carved in the event's
    display face and a drip edge along its lower side. Painted from the
    bundled masks (effects.mask_tile) in the look's colours; still."""

    DRIP = 0.12                   # the room for drips under the slab, share of the height

    def __init__(self, parent=None):
        super().__init__(parent)
        self.numeral, self.word = "", ""
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_text(self, numeral: str, word: str):
        self.numeral, self.word = numeral, word
        self.setAccessibleName(f"{numeral} {word}".strip())
        self.update()

    def numeral_font(self) -> QFont:
        f = QFont(FONTS.display)
        f.setPixelSize(max(12, round(self.height() * 0.34)))
        f.setBold(True)
        return f

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        dh = round(h * self.DRIP)
        slab = QRectF(0.5, 0.5, w - 1.0, h - dh - 1.0)
        dpr = max(1.0, self.devicePixelRatioF())
        # The effects gate (Glow Off, High contrast): a plain slab, no
        # stone, no hollow, no drips; the numeral stays.
        deco = event_piece('widget_art', 'plaque')
        pt.fillRect(slab, QColor(P['bg'] if deco else P['surface']))
        if deco:
            stone = effects.mask_tile('stone', int(slab.width()), int(slab.height()), P['text'],
                                      alpha=0.30, anchor='fill', dpr=dpr)
            if stone is not None:
                pt.drawImage(slab.topLeft(), stone)
            g = QRadialGradient(slab.center(), max(slab.width(), slab.height()) * 0.72)
            g.setColorAt(0.0, QColor(0, 0, 0, 0))      # a carved hollow: dark at the edges
            g.setColorAt(1.0, QColor(0, 0, 0, 150))
            pt.fillRect(slab, g)
        pt.setPen(QPen(QColor(P['border']), 1))
        pt.drawRect(slab)
        f = self.numeral_font()
        pt.setFont(f)
        pt.setPen(QColor(P['text']))
        pt.drawText(QRectF(slab.x(), slab.y() + slab.height() * 0.10, slab.width(),
                           slab.height() * 0.55), Qt.AlignmentFlag.AlignCenter, self.numeral)
        wf = QFont(FONTS.display)
        wf.setPixelSize(max(9, round(h * 0.11)))
        wf.setBold(True)
        wf.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        pt.setFont(wf)
        pt.setPen(QColor(P['accent']))
        pt.drawText(QRectF(slab.x(), slab.y() + slab.height() * 0.66, slab.width(),
                           slab.height() * 0.24), Qt.AlignmentFlag.AlignCenter, self.word)
        if deco:
            line = QColor(effects.blood(P['accent']))
            pt.fillRect(QRectF(slab.left(), slab.bottom() - 1.5, slab.width(), 2.0), line)
            # Drawn taller than the room under the slab: the longest drips
            # run off the widget's edge, so the fringe never reads as beads.
            edge = effects.mask_tile('drip-edge', int(slab.width()), round(h * 0.2),
                                     (effects.blood(P['accent']), P['accent']), alpha=0.9,
                                     anchor='top', dpr=dpr)
            if edge is not None:
                pt.drawImage(QPointF(slab.left(), slab.bottom() - 1.0), edge)
        pt.end()


@layout('plaque')
class PlaqueLayout(SleeveLayout):
    """The countdown on a stone plaque (widget_art 'plaque'): the days in the
    event's display face, the game's title in Nexus's own type, and for a
    free game Wishlist on Steam, Install in Steam, Install or Play."""
    KEY = 'plaque'

    def _art(self, side: int) -> QWidget:
        art = StonePlaque()
        art.setFixedSize(round(side * 0.95), side)
        return art

    def _mine(self, hub, ev) -> dict | None:
        """The game in the library (installed or not), not hidden, one copy."""
        if ev.appid is None:
            return None
        return next((g for g in getattr(hub, '_games', ()) if not g.get('hidden')
                     and not g.get('dup_of') and str(g.get('appid')) == str(ev.appid)), None)

    def _state(self, hub) -> dict | None:
        s = super()._state(hub)
        if s is None or not s['ev'].free:
            return s
        g = self._mine(hub, s['ev'])
        return {**s, 'g': g, 'state': free_state(s['ev'].release, s['today'], g), 'price': None}

    def signature(self, hub):
        s = self._state(hub)
        if s is None:
            return None
        g = s['g']
        return (self.KEY, s['ev'].key, s['ev'].game, s['state'],
                plaque_lines(s['ev'].release, s['today']), s['price'],
                g and (g['slug'], is_installed(g)))

    def build(self, hub):
        s = self._state(hub)
        if s is None:
            return
        ev = s['ev']
        kicker, sub, numeral, word = plaque_lines(ev.release, s['today'])
        wide = self.w.size_ == 'wide'
        side = scaled(136 if wide else 112)
        plaque = self._art(side)
        plaque.set_text(numeral, word)
        col = QVBoxLayout()
        col.setSpacing(SP['1'])
        k = label(kicker, "AdventKicker")
        kf = QFont(k.font())
        kf.setCapitalization(QFont.Capitalization.AllUppercase)
        kf.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 112)
        k.setFont(kf)
        col.addWidget(k)
        title = plain_label(ev.game, "DashTitle", wrap=True)     # Nexus's own type: plain text
        tf = QFont(title.font())
        tf.setPixelSize(scaled(18))
        title.setFont(tf)
        col.addWidget(title)
        col.addWidget(label(sub if ev.free else countdown_text(ev.release, s['today']),
                            "Muted"))
        col.addSpacing(SP['1_5'])
        row = QHBoxLayout()
        row.setSpacing(SP['3'])
        b, note = self._free_cta(hub, s) if ev.free else (self._cta(hub, s), '')
        row.addWidget(b, 0)
        if note:
            n = label(note, "Muted")
            row.addWidget(n, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch()
        col.addLayout(row)
        col.addSpacing(round(side * 0.12))                # room for the button's drip
        col.addStretch()
        box = QHBoxLayout()
        box.setSpacing(SP['4'])
        box.addWidget(plaque, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(col, 1)
        self.w.body.addLayout(box)

    def _free_cta(self, hub, s) -> tuple[TicketButton, str]:
        ev, g = s['ev'], s['g']
        url = _store_url(s['summary'], ev.appid) if ev.appid is not None else ''
        text, note, target = free_cta(s['state'], ev.appid or 0, url)
        if s['state'] == 'play':
            b = TicketButton(text, game=lambda: g)
            b.clicked.connect(lambda _=False: self.w.play(hub, g))
        elif s['state'] == 'install':                     # its page, with Install in focus
            b = TicketButton(text)
            b.clicked.connect(lambda _=False: hub._open_on_play(g))
        else:
            b = TicketButton(text)
            b.clicked.connect(lambda _=False: self._open(hub, target))
            if ev.appid is None:
                b.setEnabled(False)                       # nowhere to send it
        b.setMinimumHeight(scaled(40))
        b.setMinimumWidth(scaled(150))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b, note


class ThornCrown(QWidget):
    """The days inside a crown of thorns (widget_art 'crown', R3-Blood B):
    the bundled crown mask in the overlay tone, the numeral and the word in
    the event's display face, one drip below. Still. The effects gate (Glow
    Off, High contrast) leaves the numeral and the word on a plain tile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.numeral, self.word = "", ""
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_text(self, numeral: str, word: str):
        self.numeral, self.word = numeral, word
        self.setAccessibleName(f"{numeral} {word}".strip())
        self.update()

    def numeral_font(self) -> QFont:
        f = QFont(FONTS.display)
        f.setPixelSize(max(12, round(self.width() * 0.30)))
        f.setBold(True)
        return f

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        dpr = max(1.0, self.devicePixelRatioF())
        side = min(w, round(h / 1.07))
        box = QRectF((w - side) / 2, 0, side, side)
        if event_piece('widget_art', 'crown'):
            crown = effects.mask_tile('crown', side, side, P['overlay'], anchor='centre',
                                      dpr=dpr)
            if crown is not None:
                pt.drawImage(box.topLeft(), crown)
            dw, dh = max(4, round(side * 0.075)), max(8, round(side * 0.14))
            drop = effects.mask_tile('drop', dw, dh, (P['accent'], effects.blood(P['accent'])),
                                     anchor='fill', dpr=dpr)
            if drop is not None:
                pt.drawImage(QPointF(box.center().x() - dw / 2, box.top() + side * 0.84), drop)
        else:
            path = QPainterPath()
            path.addRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), R['sm'], R['sm'])
            pt.fillPath(path, QColor(P['surface']))
            pt.setPen(QPen(QColor(P['border']), 1))
            pt.drawPath(path)
        pt.setFont(self.numeral_font())
        pt.setPen(QColor(P['text']))
        pt.drawText(QRectF(box.x(), box.y() + side * 0.20, side, side * 0.42),
                    Qt.AlignmentFlag.AlignCenter, self.numeral)
        wf = QFont(FONTS.display)
        wf.setPixelSize(max(9, round(side * 0.115)))
        wf.setBold(True)
        pt.setFont(wf)
        pt.setPen(QColor(P['accent']))
        pt.drawText(QRectF(box.x(), box.y() + side * 0.62, side, side * 0.16),
                    Qt.AlignmentFlag.AlignCenter, self.word)
        pt.end()


@layout('crown')
class CrownLayout(PlaqueLayout):
    """The countdown inside a crown of thorns (widget_art 'crown'): the same
    lines and free-to-play button as the plaque, other art."""
    KEY = 'crown'

    def _art(self, side: int) -> QWidget:
        art = ThornCrown()
        art.setFixedSize(side, round(side * 1.07))
        return art
