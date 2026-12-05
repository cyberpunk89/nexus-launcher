"""The event Home widget engine (w-224).

One widget, several layouts. A Layout draws the card's body and says when the
card has anything to show; the EventWidget picks the layout from the worn
event's `home_widget` knob ('advent' → the Advent doors, 'countdown' → the
record sleeve). AdventWidget (advent.py) is the same widget with the advent
layout pinned, so a saved Home with kind `advent` keeps loading."""

from datetime import date

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from nexus import gamedb

from . import home_feed
from .dashboard import _visible_games
from .insight_widgets import _day, InsightWidget
from .theme import EVENT, FONTS, G, GRAD, P, scaled, SP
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


class EventWidget(InsightWidget):
    """The card for the worn theme event. A subclass pins a layout with LAYOUT;
    the generic kind picks it from the knob."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'event', "Special event", G['gift'], 'dusk', None
    LAYOUT: str | None = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lays: dict[str, Layout] = {}

    def layout_key(self, hub) -> str | None:
        return self.LAYOUT or KNOB_LAYOUT.get(EVENT['knobs'].get('home_widget'))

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
        pt.setBrush(QColor('#15131a'))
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
        pt.setBrush(QColor('#15131a'))
        pt.drawEllipse(c, d * 0.025, d * 0.025)
        # the sleeve in front
        r = QRectF(1, 1, side, side)
        path = QPainterPath()
        path.addRoundedRect(r, 4, 4)
        pt.fillPath(path, accent)
        pt.setClipPath(path)
        pt.fillRect(QRectF(1, 1 + side * 0.62, side, side * 0.12), partner)
        pt.setClipping(False)
        f = QFont(FONTS.display)
        f.setPixelSize(max(9, int(side * 0.115)))
        f.setBold(True)
        pt.setFont(f)
        pt.setPen(QColor(P['on_accent']))
        text = self.name.upper()
        pt.drawText(QRectF(7, 1 + side * 0.08, side - 12, side * 0.4),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                    text)
        pt.end()


@layout('sleeve')
class SleeveLayout(Layout):
    """"Upcoming show": the game of the event on a record sleeve with the days
    to go and a ticket button, Pre-order before the day, Buy now from it, Play
    when you own it. The price is the cached Deals summary's lowest."""

    def today(self, hub) -> date:
        return _day((self.w.data(hub) or {}).get('today')) or home_feed.today()

    def _summary(self, hub) -> dict:
        if not (getattr(hub, 'config', None) or {}).get('gamedb_enabled', False):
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
                s['price'], g and (g['slug'], can_quick_play(g)))

    def build(self, hub):
        s = self._state(hub)
        if s is None:
            return
        ev, st = s['ev'], s['state']
        days = (ev.release - s['today']).days if ev.release is not None else None
        wide = self.w.size_ == 'wide'
        sleeve = RecordSleeve()
        sleeve.setFixedHeight(scaled(132 if wide else 104))
        sleeve.setFixedWidth(int(sleeve.height() * 1.55))
        sleeve.set_state(record_out(days if st == 'countdown' else 0), ev.game)
        col = QVBoxLayout()
        col.setSpacing(SP['1_5'])
        col.addWidget(label("Now showing" if st == 'owned' else "Upcoming show", "AdventKicker"))
        title = plain_label(ev.game, "DashTitle", wrap=True)
        f = QFont(title.font())
        f.setFamily(FONTS.display)
        title.setFont(f)
        col.addWidget(title)
        if st != 'owned':
            col.addWidget(label(countdown_text(ev.release, s['today']), "Muted"))
        col.addSpacing(SP['1'])
        col.addWidget(self._cta(hub, s))
        col.addStretch()
        if wide:
            row = QHBoxLayout()
            row.setSpacing(SP['4'])
            row.addWidget(sleeve, 0, Qt.AlignmentFlag.AlignTop)
            row.addLayout(col, 1)
            self.w.body.addLayout(row)
        else:
            self.w.body.addWidget(sleeve, 0, Qt.AlignmentFlag.AlignLeft)
            self.w.body.addLayout(col)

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
