"""Advent picks (w-178): a wide Home widget for 1-24 December. Twenty-four
doors, and today's door opens one game from your own backlog, with Play and
Another pick. Only in Add widgets, never on a default Home.

The rules are pure and take `today` (no clock in here): the door is the day of
December, the backlog is the installed games you never played, left unfinished
or nearly finished (smart.py's rules, evaluated at noon of `today`), and the
pick is the door's place in an order seeded by the year. Same game all day,
another game every day, the same ones again next year only if the library is
the same. A game you start today stays today's pick (the widget remembers it
for the day).

"Another pick" moves to the next game in that order. It lasts while Nexus is
open and is not saved: a restart shows the door's own pick again, so a saved
file would only add a day of state to explain."""

import random
from datetime import date, datetime, time

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from nexus import smart
from nexus.features import has

from . import home_feed
from .dash_base import _visible_games
from .event_widget import EventWidget, Layout, layout
from .insight_widgets import _day
from nexus.picks import _pickable
from .shelfedit import cover_thumb
from .theme import FONTS, FS, G, P, R, scaled, SP
from .widgets import label, plain_label

DOORS = 24
BACKLOG_RULES = ('never', 'unfinished', 'almost')     # smart.py: not started, put down, nearly done
COLUMNS = 12                                          # doors per row
COVER = (112, 168)


# ---- pure rules (no Qt state, no clock) ----
def door_for(today: date) -> int | None:
    """Today's door (1-24) from 1 to 24 December, else None."""
    return today.day if today.month == 12 and today.day <= DOORS else None


def backlog(games: list, facts: dict | None, today: date, linux: bool = True) -> list[dict]:
    """The games a door may open: what Pick for me may land on, from the
    not-started, unfinished and almost-done rules, one entry each."""
    base = _pickable(games)
    now = datetime.combine(today, time(12))
    seen, out = set(), []
    for rule in BACKLOG_RULES:
        for g in smart.games_for(f'smart:{rule}', base, facts or {}, now, linux=linux):
            if g.get('slug') and g['slug'] not in seen:
                seen.add(g['slug'])
                out.append(g)
    return out


def order_of(slugs, year: int) -> list[str]:
    """The slugs in this year's order: sorted, then shuffled by the year, so
    door n and door n+1 never open the same game while there are two."""
    out = sorted(set(slugs))
    random.Random(f"advent-{year}").shuffle(out)
    return out


def pick_for(slugs, today: date, after: str | None = None) -> str | None:
    """The game door `today` opens, or the one after `after` in the order
    (Another pick); None when there is nothing, or no other game to move to."""
    door = door_for(today)
    order = order_of(slugs, today.year)
    if door is None or not order:
        return None
    if after is None:
        return order[(door - 1) % len(order)]
    if after not in order:
        return order[(door - 1) % len(order)]
    nxt = order[(order.index(after) + 1) % len(order)]
    return nxt if nxt != after else None


def kicker_text(door: int) -> str:
    return f"DOOR {door} · TODAY"


def tomorrow_text(door: int) -> str:
    """Kind words for an empty backlog."""
    more = f" Door {door + 1} opens tomorrow." if door < DOORS else ""
    return f"Nothing left in your backlog to pick from.{more}"


OUT_OF_SEASON = "Back on 1 December. Doors 1 to 24, one game a day from your own library."


# ---- the doors ----
class DoorGrid(QWidget):
    """The 24 doors, 12 to a row: opened ones dimmed, today's in the accent,
    the rest outlined. Painted from theme tokens; its accessible name says the
    day, so colour is never the only way to read it."""

    def __init__(self):
        super().__init__()
        self.door = 0
        self.gap = scaled(6)
        self.door_h = scaled(36)
        rows = DOORS // COLUMNS
        self.setFixedHeight(rows * self.door_h + (rows - 1) * self.gap)
        self.setMinimumWidth(COLUMNS * scaled(24) + (COLUMNS - 1) * self.gap)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_door(self, door: int):
        self.door = door
        self.setAccessibleName(f"Doors 1 to {DOORS}, door {door} is today"
                               f"{'' if door == 1 else f', doors 1 to {door - 1} opened'}")
        self.update()

    def state(self, n: int) -> str:
        return 'opened' if n < self.door else 'today' if n == self.door else 'closed'

    def rect(self, n: int) -> QRectF:
        w = (self.width() - (COLUMNS - 1) * self.gap) / COLUMNS
        i = n - 1
        return QRectF((i % COLUMNS) * (w + self.gap), (i // COLUMNS) * (self.door_h + self.gap),
                      w, self.door_h)

    @staticmethod
    def _color(key: str, alpha: float = 1.0) -> QColor:
        c = QColor(P[key])
        c.setAlphaF(alpha)
        return c

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = float(R['sm'])
        for n in range(1, DOORS + 1):
            r, st = self.rect(n), self.state(n)
            path = QPainterPath()
            path.addRoundedRect(r, radius, radius)
            f = QFont(FONTS.ui)
            f.setPixelSize(scaled(FS['sm'] if st == 'today' else FS['xs']))
            f.setBold(True)
            pt.setFont(f)
            if st == 'today':
                pt.fillPath(path, self._color('accent'))
                pt.setPen(self._color('on_accent'))
            elif st == 'opened':
                pt.fillPath(path, self._color('overlay', 0.6))
                pt.setPen(self._color('subtext'))
            else:
                pt.fillPath(path, self._color('surface_2'))
                pt.setPen(QPen(self._color('accent_35'), 1))
                pt.drawPath(path)
                pt.setPen(self._color('muted'))
            pt.drawText(r, Qt.AlignmentFlag.AlignCenter, str(n))
        pt.end()


# ---- the layout (w-224: one of the event widget's layouts) ----
@layout('advent')
class AdventLayout(Layout):
    """Doors 1-24 and today's pick. Out of season it leaves Home (has_content);
    Customise still shows it, with the date it comes back."""

    def __init__(self, w):
        super().__init__(w)
        self._day = None             # the date the remembered pick belongs to
        self._stick: str | None = None

    # -- state --
    def today(self, hub) -> date:
        return _day((self.w.data(hub) or {}).get('today')) or home_feed.today()

    def _pool(self, hub, today: date) -> dict:
        get = getattr(hub, '_smart_facts', None)
        games = backlog(_visible_games(hub), get() if get else {}, today, linux=has('proton'))
        return {g['slug']: g for g in games}

    def _state(self, hub) -> dict:
        """{day, door, pool, g, other}: `g` today's game (None: empty backlog or
        out of season), `other` whether Another pick has somewhere to go."""
        day = self.today(hub)
        if day != self._day:                     # a new day: nothing remembered
            self._day, self._stick = day, None
        door = door_for(day)
        if door is None:
            return {'day': day, 'door': None, 'g': None, 'other': False}
        pool = self._pool(hub, day)
        shown = {g['slug']: g for g in _visible_games(hub) if g.get('slug')}
        slug = self._stick if self._stick in shown else None
        if slug is None:
            self._stick = slug = pick_for(pool, day)
        return {'day': day, 'door': door, 'g': shown.get(slug) if slug else None,
                'other': pick_for(pool, day, slug) not in (None, slug), 'pool': pool}

    def has_content(self, hub):
        return door_for(self.today(hub)) is not None

    def signature(self, hub):
        s = self._state(hub)
        g = s['g']
        from .gameinfo import can_quick_play
        return (s['door'], g and (g['slug'], can_quick_play(g), bool(g.get('playtime_minutes'))),
                s['other'], s['door'] is None and self.w.editing)

    # -- build --
    def build(self, hub):
        s = self._state(hub)
        if s['door'] is None:
            self.w.body.addWidget(label(OUT_OF_SEASON, "Muted", wrap=True))
            return
        g = s['g']
        if g is None:
            self.w.body.addWidget(label(tomorrow_text(s['door']), "Muted", wrap=True))
            self.w.body.addWidget(self._doors(s['door']))
            return
        row = QHBoxLayout()
        row.setSpacing(SP['4'])
        row.addWidget(cover_thumb(g, scaled(COVER[0]), scaled(COVER[1])), 0,
                      Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(SP['1_5'])
        col.addWidget(label(kicker_text(s['door']), "AdventKicker"))
        block = self.w.link_block(
            [plain_label(g.get('display_name') or g['slug'], "DashTitle", wrap=True),
             label("From your backlog · " + ("started, not finished"
                                                   if g.get('playtime_minutes') else "never started"),
                   "Muted", wrap=True)],
            lambda: self.w.open_page(hub, g))
        block.layout().setContentsMargins(0, 0, 0, 0)       # lines up with the kicker
        col.addWidget(block)
        buttons = QHBoxLayout()
        buttons.setSpacing(SP['2'])
        buttons.addWidget(self.w.play_button(hub, g, "Play", "Open page"))
        if s['other']:
            other = QPushButton("Another pick")
            other.setObjectName("Ghost")
            other.setToolTip("Another game from your backlog, for today")
            other.setCursor(Qt.CursorShape.PointingHandCursor)
            other.clicked.connect(lambda _=False: self.another(hub))
            buttons.addWidget(other)
        buttons.addStretch()
        col.addLayout(buttons)
        col.addSpacing(SP['1'])
        col.addWidget(self._doors(s['door']))
        col.addWidget(label("One door a day until the 24th · picks come from games you own",
                            "Muted", wrap=True))
        col.addStretch()
        row.addLayout(col, 1)
        self.w.body.addLayout(row)

    @staticmethod
    def _doors(door: int) -> DoorGrid:
        grid = DoorGrid()
        grid.set_door(door)
        return grid

    def another(self, hub):
        """Move today's pick to the next game; it lasts until Nexus closes or
        the day ends."""
        s = self._state(hub)
        if s['g'] is None:
            return
        nxt = pick_for(s['pool'], s['day'], s['g']['slug'])
        if nxt is not None and nxt != s['g']['slug']:
            self._stick = nxt
            self.w.fill(hub)


class AdventWidget(EventWidget):
    """The saved Home kind `advent` (w-178): the event widget with the Advent
    layout pinned, so a saved Home keeps loading."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'advent', "Advent picks", G['gift'], 'dusk', None
    LAYOUT = 'advent'
