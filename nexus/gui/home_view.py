"""HomeView: the Home page (the dashboard) and the Library's Browse view, both
one scrolling column of rows."""

from PyQt6.QtCore import pyqtSignal, QPoint, Qt
from PyQt6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from .. import categories, smart
from .library import _TileSignals
from .theme import collection_look, G, LOOK, P, SP


class HomeView(QScrollArea, _TileSignals):
    """Rows of games that page sideways.

    mode='home'    — the Home page: the dashboard widgets (the Stage,
                     shelves and cards).
    mode='shelves' — the Library's Categories tab (w-99, w-270): the
                     Installing row, the category groups of
                     nexus/categories.py, each under a kicker with one row
                     per category, then every category as tiles."""
    clicked = pyqtSignal(dict, object)
    play = pyqtSignal(dict)
    menu = pyqtSignal(dict, QPoint)
    activated = pyqtSignal(dict)
    double = pyqtSignal(dict)
    pending_clicked = pyqtSignal(object)
    see_all = pyqtSignal(str, str)         # (chip, sort): a Home source row's See all
    show_filter = pyqtSignal(str)          # a row's See all or title: its category key
    shelf_menu = pyqtSignal(str, QPoint)   # a row's ⋮ (key, where)
    hidden_menu = pyqtSignal(QPoint)       # Browse's "N hidden"
    new_shelf = pyqtSignal()               # Browse's "New shelf"

    SHELF_TILE = 150
    WIDE_TILE = 300
    WIDE_KEYS = ('smart:continue',)        # Browse rows with wide tiles

    def __init__(self, mode: str = 'home'):
        super().__init__()
        self.mode = mode
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.lay = QVBoxLayout(host)
        self.lay.setContentsMargins(SP['5'], SP['4'], SP['5'], SP['6'])
        self.lay.setSpacing(SP['5'])
        self.rows = QVBoxLayout()
        self.rows.setSpacing(SP['5'])
        self.lay.addLayout(self.rows)
        self.group_lay = QVBoxLayout()        # Browse: the kickers and category rows
        self.group_lay.setSpacing(0)          # set per gap (_relayout): a kicker hugs its row
        self.lay.addLayout(self.group_lay)
        self.extra = QVBoxLayout()            # Home: the dashboard goes here
        self.lay.addLayout(self.extra)
        self.lay.addStretch()
        self.setWidget(host)
        self.tiles: dict[str, list[GameTile]] = {}
        self._group_rows: dict[str, ShelfRow] = {}       # Browse: category key -> row
        self._kickers: dict[str, BrowseKicker] = {}       # Browse: group key -> kicker
        self._strips: dict[str, CategoryStrip] = {}       # Browse: group key -> its cards (w-115)
        self._order: list[QWidget] = []                   # Browse: group_lay's widgets
        self.head = None
        self.every: CategoryTiles | None = None           # Browse: all of them, under the rows
        self._glide = Glide(self)
        if mode == 'shelves':
            self.every = CategoryTiles()
            self.every.open_key.connect(self.show_filter)
            self.extra.addWidget(self.every)
            self.every.hide()
            # Into the layout before it is shown (a parentless shown widget
            # is a window).
            self.head = BrowseHead()
            self.head.hide()
            self.head.jump.connect(self.jump_to)
            self.head.hidden_menu.connect(self.hidden_menu)
            self.head.new_shelf.connect(self.new_shelf)
            self.lay.insertWidget(0, self.head)
        FRIENDS.avatar_ready.connect(self._friend_avatars)

    def set_games(self, games, empty_text=None, pending_jobs=()):
        """The Installing row (Home and Browse) and the empty state; Browse's
        category rows come from set_groups."""
        self.tiles = {}             # the dashboard re-adds its shelves' tiles after this
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        if pending_jobs:
            self._shelf("Installing", [], pending_jobs, 'cover', None)
        for row in self._group_rows.values():
            self._track(row)
        if self.mode == 'shelves' and not games:
            self.set_groups([])
        if not games and not pending_jobs:
            self.rows.addWidget(EmptyState(
                G['library'], *empty_state_text(empty_text, repacks_on(self))))

    def set_groups(self, groups, note: str = '', hidden: int = 0, can_add: bool = False,
                   every=()):
        """Browse's groups (categories.browse()): a kicker each, then one row
        per category ({see all, ⋮}, at most categories.ROW_CAP tiles, the
        count says all). A row that's still there with games is kept and
        re-pointed (its tiles too); one with no game is made fresh, saying
        so (a shelf of yours). The same rows in the same order touch no
        layout. `note`, `hidden` and `can_add` are for the head; `every` is
        all the groups there are (categories()), for the tiles at the end."""
        if self.head is None:
            return
        self.every.set_groups(every)
        self.every.setVisible(bool(every))
        total = {g.key: len(g.cats) for g in every}
        self.head.set_state([(g.key, g.title) for g in groups], note, hidden, can_add)
        self.head.setVisible(bool(note))           # only the facts note shows (w-117)
        old_rows, self._group_rows = self._group_rows, {}
        old_kick, self._kickers = self._kickers, {}
        old_strip, self._strips = self._strips, {}
        order: list[QWidget] = []
        for g in groups:
            k = old_kick.pop(g.key, None)
            if k is None:
                k = BrowseKicker(g.key, g.title)
                k.hub.connect(self.show_all)
                k.new_shelf.connect(self.new_shelf)
            k.set_can_add(can_add)
            k.set_count(total.get(g.key, len(g.cats) + g.more), len(g.cats))
            self._kickers[g.key] = k
            order.append(k)
            if g.key in STRIP_GROUPS:                  # cards, not rows (w-115)
                strip = old_strip.pop(g.key, None)
                if strip is not None and strip.scale != LOOK['scale']:
                    self._drop(strip)
                    strip = None
                if strip is None:
                    strip = CategoryStrip(g.key, STRIP_GROUPS[g.key])
                    strip.opened.connect(self.show_filter)
                    strip.card_menu.connect(self.shelf_menu)
                strip.set_cats(g.cats, GROUP_ROLE.get(g.key, 'accent'), self._card_tag)
                self._strips[g.key] = strip
                order.append(strip)
                k.set_look(GROUP_ROLE.get(g.key, 'accent'))
                continue
            first_role = None
            for c in g.cats:
                kind = 'wide' if c.key in self.WIDE_KEYS else 'cover'
                look = self._look(c)
                role = self._spine_role(g.key, c, look)
                first_role = first_role or role
                games = list(c.games[:categories.ROW_CAP])
                row = old_rows.pop(c.key, None)
                if row is not None:
                    self._untrack(row)
                if row is not None and row.kind == kind and row.look == look and games \
                        and row.tiles:
                    row.set_games(games, lambda gm, r=row: self._tile(gm, r.tile_w, r.kind),
                                  count=len(c.games))
                    row.set_title(c.title, c.tip)
                    if row.spine is not None:
                        row.spine.set_spine(c.title, c.glyph, role, self._spine_sub(c),
                                            categories.covers(c, SpineCard.FAN))
                else:
                    if row is not None:                # was empty, or is now: a fresh row
                        self._drop(row)
                    row = self._browse_row(c, kind, look, games, role)
                self._track(row)
                self._group_rows[c.key] = row
                order.append(row)
            k.set_look(GROUP_ROLE.get(g.key) or first_role or 'accent')
        for w in list(old_rows.values()) + list(old_kick.values()) + list(old_strip.values()):
            self._drop(w)
        if order != self._order:
            self._relayout(order)

    @staticmethod
    def _spine_role(gkey: str, c, look) -> str:
        """A spine's colour: its group's (For you mint, Stores grey), or
        on Yours its own (★ gold, a collection's colour, else the accent)."""
        if gkey == 'yours':
            return look[1] if look and look[1] in P else 'accent'
        return GROUP_ROLE.get(gkey, 'accent')

    @staticmethod
    def _spine_sub(c) -> str:
        """The spine's count line: "12 games · 41 h" (hours played), or
        what the category is when nothing was played."""
        n = len(c.games)
        out = f"{n} game{'s' if n != 1 else ''}"
        minutes = sum(g.get('playtime_minutes') or 0 for g in c.games)
        if minutes >= 60:
            return f"{out} · {minutes // 60} h"
        extra = {'collection': "collection", 'shelf': "your shelf"}.get(c.kind)
        return f"{out} · {extra}" if extra else out

    @staticmethod
    def _card_tag(c) -> str:
        """A studio card's credit line (w-112 keys: dev: / pub:)."""
        key = c.key or ''
        return "Developer" if key.startswith('dev:') else \
            "Publisher" if key.startswith('pub:') else ''

    def _relayout(self, order: list[QWidget]):
        """group_lay in `order`, with a row's gap between rows, a wider one
        before a kicker and a small one under it. The widgets stay children
        of the view while they're out."""
        while self.group_lay.count():
            self.group_lay.takeAt(0)
        prev = None
        for w in order:
            if prev is not None:
                self.group_lay.addSpacing(SP['2'] if isinstance(prev, BrowseKicker)
                                          else SP['6'] if isinstance(w, BrowseKicker)
                                          else SP['5'])
            self.group_lay.addWidget(w)
            prev = w
        self._order = order

    def _drop(self, w: QWidget):
        if isinstance(w, ShelfRow):
            self._untrack(w)
        if self.group_lay.indexOf(w) >= 0:
            self.group_lay.removeWidget(w)      # the order differs now: _relayout follows
        w.hide()                                    # gone now, not at the next event loop
        w.deleteLater()

    @staticmethod
    def _look(c) -> tuple | None:
        """The glyph before a Yours row's title: ★ in gold, a collection's
        own icon and colour (as its chip)."""
        if c.kind == 'fav':
            return (c.glyph, 'col_gold' if 'col_gold' in P else 'accent')
        if c.kind == 'collection':
            return collection_look(categories.collection_name(c.key))
        return None

    def _browse_row(self, c, kind: str, look, games: list[dict],
                    role: str = 'accent') -> 'ShelfRow':
        w = self.WIDE_TILE if kind == 'wide' else self.SHELF_TILE
        row = ShelfRow(c.title, w, kind, count=len(c.games), see_all=True, menu=True,
                       tip=c.tip, look=look)
        row.key = c.key
        if kind != 'wide':                  # Continue playing keeps its hero cards
            spine = SpineCard(w, int(w * 3 / 2))
            spine.set_spine(c.title, c.glyph, role, self._spine_sub(c),
                            categories.covers(c, SpineCard.FAN))
            row.set_spine(spine)
        row.see_all.connect(lambda k=c.key: self.show_filter.emit(k))
        row.menu_asked.connect(lambda pos, k=c.key: self.shelf_menu.emit(k, pos))
        for g in games:
            row.add(self._tile(g, w, kind))
        row.finish()
        if not games:
            row.set_empty("No games match these rules yet" if c.kind == 'shelf'
                          else "No games here right now.")
        return row

    def row_for(self, key: str) -> 'ShelfRow | None':
        """Browse's row for a category key (None when it isn't shown)."""
        return self._group_rows.get(key)

    def kicker(self, gkey: str) -> 'BrowseKicker | None':
        return self._kickers.get(gkey)

    def group_rows(self) -> list['ShelfRow']:
        """Browse's category rows, in order (not the strips)."""
        return [w for w in self._order if isinstance(w, ShelfRow)
                and not isinstance(w, CategoryStrip)]

    def strip(self, gkey: str) -> 'CategoryStrip | None':
        """A group's card strip (Genres, Studios), None when not shown."""
        return self._strips.get(gkey)

    def jump_to(self, gkey: str):
        """A jump chip: the group's kicker to the top, the focus on its
        first row's first stop (the spine, a strip's first card)."""
        k = self._kickers.get(gkey)
        if k is None:
            return
        self.widget().layout().activate()
        y = k.mapTo(self.widget(), QPoint(0, 0)).y()
        self.verticalScrollBar().setValue(max(0, y - SP['2']))
        i = self._order.index(k)
        row = self._order[i + 1] if i + 1 < len(self._order) else None
        if isinstance(row, ShelfRow):
            target = row.first_stop()           # the spine, a strip's first card
            if target is not None:
                focus_and_reveal(target)

    def show_all(self, gkey: str):
        """All genres: its tiles at the end of the page, the focus on the
        first."""
        tiles = self.every.tiles_in(gkey)
        if not tiles:
            return
        self.widget().layout().activate()
        y = self.every.section(gkey).mapTo(self.widget(), QPoint(0, 0)).y()
        tiles[0].setFocus(Qt.FocusReason.TabFocusReason)
        self._glide.to(y - SP['2'])

    def make_shelf(self, title, games, kind='cover', link=None, smart: str | None = None,
                   tip: str = '', look: tuple | None = None) -> 'ShelfRow':
        """A ShelfRow whose tiles are wired to this view (for the dashboard).
        `smart` makes it a smart shelf: "See all" asks for that filter and a
        ⋮ asks for the shelf's menu."""
        return self._shelf(title, games, (), kind, link, add=False, smart=smart, tip=tip,
                           look=look)

    def _shelf(self, title, games, jobs, kind, link, add=True, smart=None, tip='', look=None):
        w = self.WIDE_TILE if kind == 'wide' else self.SHELF_TILE
        row = ShelfRow(title, w, kind, count=len(games) if link or smart else None,
                       see_all=bool(link or smart), menu=bool(smart), tip=tip, look=look)
        row.smart = smart
        if smart:
            row.see_all.connect(lambda k=smart: self.show_filter.emit(k))
            row.menu_asked.connect(lambda pos, k=smart: self.shelf_menu.emit(k, pos))
        elif link:
            row.see_all.connect(lambda c=link[0], s=link[1]: self.see_all.emit(c, s))
        for job in jobs:
            t = GameTile({'slug': f'__pending_{id(job)}', 'display_name': job.name},
                         pending=True, width=self.SHELF_TILE)
            t.set_job(job)
            t.selected.connect(lambda _g, _m, j=job: self.pending_clicked.emit(j))
            row.add(t)
        for g in games:
            t = self._tile(g, w, kind)
            row.add(t)
            self.tiles.setdefault(g['slug'], []).append(t)
        row.finish()
        if add:
            self.rows.addWidget(row)
        return row

    def _tile(self, g, w, kind) -> 'GameTile':
        t = GameTile(g, width=w, kind=kind)
        self._wire(t)
        return t

    def _track(self, row: 'ShelfRow'):
        """A kept row's tiles back in `tiles` (selection, jobs, reveal)."""
        for t in row.tiles:
            if not t.pending:
                self.tiles.setdefault(t.game.get('slug'), []).append(t)

    def _untrack(self, row: 'ShelfRow'):
        for t in row.tiles:
            ts = self.tiles.get(t.game.get('slug'), [])
            if t in ts:
                ts.remove(t)

    def _each_tile(self):
        for slug, ts in self.tiles.items():
            for t in list(ts):
                try:
                    t.objectName()
                except RuntimeError:           # deleted with its row
                    ts.remove(t)
                    continue
                yield slug, t

    def mark_selected(self, slugs):
        for s, t in self._each_tile():
            t.set_selected(s in slugs)

    def reveal(self, slug):
        for t in self.tiles.get(slug, [])[:1]:
            focus_and_reveal(t)

    def set_jobs(self, jobs):
        by_slug = jobs.tile_jobs()
        for slug, t in self._each_tile():
            t.set_job(by_slug.get(slug))


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .cathub import CategoryTiles  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .motion import Glide  # noqa: E402
from .shelves import (BrowseHead, BrowseKicker, CategoryStrip, GROUP_ROLE, ShelfRow,  # noqa: E402
    STRIP_GROUPS)
from .tiles import GameTile, SpineCard  # noqa: E402
from .widgets import empty_state_text, EmptyState, repacks_on  # noqa: E402
