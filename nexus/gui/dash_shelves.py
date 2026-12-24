"""Home's shelves of games: installed, favourites, collections, smart shelves
and updates."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton

from nexus import smart
from nexus.features import has

from .common import COLLECTION_NAMES
from .theme import collection_look
from .dash_base import _visible_games, DashWidget
from .home_layout import _dash_shelf, _user_shelf


class ShelfWidget(DashWidget):
    """A row of game tiles (Recently installed, Favourites, …)."""
    FRAMED = False
    KIND_TILE = 'cover'
    LINK_CHIP = None                      # (chip, sort) for "See all"

    def games(self, hub) -> list[dict]:
        return []

    def has_content(self, hub):
        return bool(self.games(hub))

    def fill(self, hub):
        view = hub.homeview
        for t in getattr(self, '_tiles', ()):           # forget the old row's tiles
            ts = view.tiles.get(t.game.get('slug'), [])
            if t in ts:
                ts.remove(t)
        self.clear()
        self._tiles = []
        self.row = None
        games = self.games(hub)
        if games:
            row = self.row = view.make_shelf(self.TITLE, games, self.KIND_TILE, self.LINK_CHIP)
            self._tiles = row.tiles
            self.body.addWidget(row)


class InstalledWidget(ShelfWidget):
    KIND, TITLE, LINK_CHIP = 'installed', "Recently installed", ('all', 'added')

    def games(self, hub):
        return sorted((g for g in _visible_games(hub) if g.get('added_at')),
                      key=lambda g: g['added_at'], reverse=True)[:12]

    def fill(self, hub):
        super().fill(hub)
        for t in self._tiles:            # never played yet: what "Not played yet" was for
            t.mark_new = not t.game.get('last_played')
            t.update()


class FavouritesWidget(ShelfWidget):
    KIND, TITLE, LINK_CHIP = 'favourites', "Favourites", ('favorite', 'name')

    def games(self, hub):
        return [g for g in _visible_games(hub) if g.get('favorite')]


class CollectionsWidget(ShelfWidget):
    """One row per collection that has an installed game in it."""
    KIND, TITLE = 'collections', "Collections"

    def games(self, hub):
        return [g for g in _visible_games(hub) if g.get('collections')]

    def fill(self, hub):
        view = hub.homeview
        for t in getattr(self, '_tiles', ()):
            ts = view.tiles.get(t.game.get('slug'), [])
            if t in ts:
                ts.remove(t)
        self.clear()
        self._tiles = []
        games = _visible_games(hub)
        for name in COLLECTION_NAMES:
            items = [g for g in games if name in (g.get('collections') or ())]
            if items:
                row = view.make_shelf(name, items, self.KIND_TILE, (f'col:{name}', 'name'),
                                      look=collection_look(name))
                self._tiles += row.tiles
                self.body.addWidget(row)


class SmartShelfWidget(ShelfWidget):
    """One smart shelf on Home (nexus/smart.py), "Unfinished" unless chosen
    otherwise in Customise. Gone while that shelf is empty."""
    KIND, TITLE = 'smart', "Smart shelf"

    def key(self, hub) -> str:
        """`smart:<rule>`, or `user:<id>` while that shelf of yours exists."""
        it = next((i for i in hub.prefs.dashboard if i['id'] == self.KIND), None)
        shelf = _dash_shelf((it or {}).get('shelf'))
        if smart.is_user(shelf):
            if _user_shelf(hub, shelf):
                return shelf
            shelf = smart.WIDGET_DEFAULT
        return f'smart:{shelf}'

    def games(self, hub):
        get = getattr(hub, '_smart_facts', None)
        facts, key = get() if get else {}, self.key(hub)
        if smart.is_user(key):
            return smart.user_games(_user_shelf(hub, key), _visible_games(hub), facts,
                                    friends=FRIENDS.public_ids())[:24]
        if key == 'smart:owned':              # the games you do not have installed (w-166)
            pool = [g for g in hub._games if not g.get('hidden') and not g.get('dup_of')]
        else:
            pool = _visible_games(hub)
        return smart.games_for(key, pool, facts, linux=has('proton'))[:24]

    def fill(self, hub):
        view = hub.homeview
        for t in getattr(self, '_tiles', ()):
            ts = view.tiles.get(t.game.get('slug'), [])
            if t in ts:
                ts.remove(t)
        self.clear()
        self._tiles = []
        games = self.games(hub)
        if games:
            key = self.key(hub)
            mine = _user_shelf(hub, key)
            row = view.make_shelf(smart.title_of(mine) if mine else smart.label(key), games,
                                  self.KIND_TILE, smart=key,
                                  tip=smart.describe(mine, names=FRIENDS.names()) if mine
                                  else smart.tip(key))
            row.btn_menu.hide()                # hide/save live in the Library; Customise here
            self._tiles = row.tiles
            self.body.addWidget(row)


class UpdatesWidget(ShelfWidget):
    KIND, TITLE = 'updates', "Updates ready"

    def games(self, hub):
        return [g for g in _visible_games(hub) if g.get('update_pending')]

    def why(self, hub):
        n = len(self.games(hub))
        return f"{n} game{'s' if n != 1 else ''} with an update ready" if n else ''

    def fill(self, hub):
        super().fill(hub)
        # One button for every repack update the CLI can install (w-167); Steam
        # updates and repacks found only online have no installer to run here.
        todo = [g for g in self.games(hub) if g.get('repack_update')]
        free = hub.update_split(todo)[0] if todo else []     # not busy, not playing: what Update all does
        if free and self.row is not None:
            b = QPushButton(f"Update all ({len(free)})")
            b.setObjectName("Ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, hub=hub, todo=todo: hub.update_all(todo))
            self.row.head.layout().addWidget(b)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .friends import FRIENDS  # noqa: E402
