"""The Library's own views: the grid and the list, and KeepPlace, which holds
focus and scroll over a refill. Browse is home_view.py, its rows shelves.py."""

import html

from PyQt6.QtCore import (pyqtSignal, QEvent, QItemSelection, QItemSelectionModel, QPoint, QSize,
    Qt, QTimer)
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (QApplication, QHeaderView, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from ..features import has
from .fmt import fmt_hours, fmt_relative, fmt_size
from .theme import G, P, R, SP, TILE_LIFT, TILE_W


class _TileSignals:
    """Mixin for the three library views: they all emit the same signals and
    leave selection bookkeeping to the main window."""

    def _wire(self, tile: 'GameTile'):
        tile.selected.connect(self.clicked)
        tile.play.connect(self.play)
        tile.menu.connect(self.menu)
        tile.activated.connect(self.activated)
        tile.double.connect(self.double)
        tile.friends_badge = self.friends_badge

    friends_badge = False       # tiles paint who of your friends owns them (w-81)

    def _friend_tiles(self):
        return [t for _slug, t in self._each_tile()]

    def set_friends_badge(self, on: bool):
        """The Friends own filter is on (or off): tiles show (or drop) their
        owners' avatars."""
        on = bool(on)
        if on == self.friends_badge:
            return
        self.friends_badge = on
        for t in self._friend_tiles():
            t.friends_badge = on
            t.update()

    def refresh_friends(self):
        """Friends data changed: tooltips say who owns it, badges repaint."""
        for t in self._friend_tiles():
            t.setToolTip(t._tooltip())
            t.update()

    def _friend_avatars(self):
        """An avatar arrived: repaint the badges that show one."""
        if self.friends_badge:
            for t in self._friend_tiles():
                if t.game.get('friends'):
                    t.update()


class _GridHost(QWidget):
    """The grid's canvas: as tall as every row of the library, though only
    the rows near the view hold tiles (LibraryView places them), so its
    height comes from the count, not from child widgets. The geometry is
    FlowLayout's with `justify` for same-size items: full rows reach both
    edges and the last row keeps their columns."""

    MAX_GAP = 2                                 # the widest gap, in spacings

    def __init__(self, margin: int, spacing: int):
        super().__init__()
        self.margin, self.spacing = margin, spacing
        self.count = 0
        self.cell = QSize(TILE_W, int(TILE_W * 3 / 2) + TILE_LIFT)
        sp = self.sizePolicy()
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def set_shape(self, count: int, cell: QSize):
        if count != self.count or cell != self.cell:
            self.count, self.cell = count, QSize(cell)
            self.updateGeometry()

    def columns(self, width: int) -> int:
        avail = width - 2 * self.margin
        return max(1, (avail + self.spacing) // (self.cell.width() + self.spacing))

    def rows(self, width: int) -> int:
        return -(-self.count // self.columns(width))

    def pitch(self) -> int:
        return self.cell.height() + self.spacing

    def xs(self, width: int) -> list[int]:
        """Each column's left edge, rounded the way FlowLayout rounds."""
        cols, cw = self.columns(width), self.cell.width()
        gap, x = float(self.spacing), float(self.margin)
        if self.rows(width) > 1 and cols > 1:      # one row only: plain spacing
            # Spread the spare width, but at most to MAX_GAP x spacing: past
            # that (few big tiles in a narrow window) the rest goes to both
            # sides, so the columns stay together instead of drifting apart.
            free = width - 2 * self.margin - cols * cw
            gap = min(max(gap, free / (cols - 1)), self.spacing * self.MAX_GAP)
            x += max(0.0, (free - gap * (cols - 1)) / 2)
        out = []
        for _ in range(cols):
            out.append(round(x))
            x += cw + gap
        return out

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        rows = self.rows(width)
        return 2 * self.margin + rows * self.cell.height() + max(0, rows - 1) * self.spacing

    def sizeHint(self):
        return QSize(self.cell.width() + 2 * self.margin, self.heightForWidth(self.width()))

    def minimumSizeHint(self):
        return QSize(self.cell.width() + 2 * self.margin,
                     2 * self.margin + (self.cell.height() if self.count else 0))


class LibraryView(QScrollArea, _TileSignals):
    """The grid of tiles, with a centered empty state.

    Virtual (w-50): only the rows on screen, and one more over each edge,
    have tiles, so the arrow keys and the D-pad always find a next row.
    Scrolling hands the tiles that leave to the games that come in
    (`GameTile.set_game`), so 3,000 games cost the tiles of a screen or
    two. The focused tile, and the rows around it, stay wherever the view
    goes. `tiles` holds the built tiles only; `games` maps every shown game
    to its place; `tile_for` builds the tile of a game that has none.

    The empty message is a sibling of the grid rather than inside it."""
    clicked = pyqtSignal(dict, object)
    play = pyqtSignal(dict)
    menu = pyqtSignal(dict, QPoint)
    activated = pyqtSignal(dict)
    double = pyqtSignal(dict)
    pending_clicked = pyqtSignal(object)

    BUFFER_ROWS = 1          # built beyond each edge of the view
    theatre = False          # Theatre's tiles (a category page there, w-100)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setMinimumWidth(180 + SP['5'] * 2 + 12)
        self.container = QWidget()
        outer = QVBoxLayout(self.container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.flow_host = _GridHost(SP['5'], SP['4'])
        outer.addWidget(self.flow_host)
        self._empty = EmptyState(G['library'], "")
        self._empty.setVisible(False)
        outer.addWidget(self._empty, 1)
        outer.addStretch()
        self.setWidget(self.container)
        self.tiles: dict[str, list[GameTile]] = {}
        self.games: dict[str, int] = {}          # slug -> place in the grid
        self.tile_width = TILE_W
        self._games: list[dict] = []
        self._pending: list[GameTile] = []       # install jobs: first, always built
        self._built: dict[int, GameTile] = {}    # place -> its game's tile
        self._spare: list[GameTile] = []         # hidden, ready for the next rows
        self._pin: int | None = None             # a place tile_for asked for
        self._sel: set = set()
        self._job_of: dict = {}
        self.flow_host.installEventFilter(self)
        self._head: QWidget | None = None        # over the grid, in its scroll (w-98)
        self._foot: QWidget | None = None        # under it
        FRIENDS.avatar_ready.connect(self._friend_avatars)

    def set_head(self, w: QWidget | None):
        """A widget over the grid that scrolls with it (a category page's
        header and chips); None takes it out. The caller shows it once it
        is in (a widget shown before it has a parent is a window)."""
        self._head = self._slot(self._head, w, foot=False)

    def set_foot(self, w: QWidget | None):
        """A widget under the grid (More like this), in the same scroll."""
        self._foot = self._slot(self._foot, w, foot=True)

    def _slot(self, old, w, foot: bool):
        lay = self.container.layout()
        if old is w:
            return w
        if old is not None and lay.indexOf(old) >= 0:
            lay.removeWidget(old)
            if old.parentWidget() is self.container:
                old.hide()                     # still ours: out of sight
        if w is not None:
            lay.insertWidget(lay.indexOf(self._empty) + 1 if foot else 0, w)
        return w

    def _each_tile(self):
        for t in [*self._built.values(), *self._spare]:
            yield t.game.get('slug'), t

    def set_games(self, games, empty_text=None, pending_jobs=()):
        # Tiles are kept and re-pointed at the new game dicts (same size): a
        # search, a favourite or a library reload re-uses the few tiles
        # there are. The focused one keeps its game, wherever that moved.
        host = self.flow_host
        for t in self._pending:
            t.hide()                           # gone now, not at the next event loop
            t.deleteLater()
        self._pending = []
        for job in pending_jobs:
            t = GameTile({'slug': f'__pending_{id(job)}', 'display_name': job.name},
                         pending=True, width=self.tile_width)
            t.setParent(host)
            t.set_job(job)
            t.selected.connect(lambda _g, _m, j=job: self.pending_clicked.emit(j))
            self._pending.append(t)
        old = [*self._built.values(), *self._spare]
        self._built, self._spare = {}, []
        if old and old[0].tw != self.tile_width:   # a new tile size: new tiles
            for t in old:
                t.hide()
                t.deleteLater()
            old = []
        self._spare = old
        self._games = list(games)
        n = len(self._pending)
        self.games = {}
        for i, g in enumerate(self._games):
            self.games.setdefault(g['slug'], n + i)
        self._pin = None
        f = QApplication.focusWidget()
        if f in old and f.game.get('slug') in self.games:
            self._spare.remove(f)
            self._built[self.games[f.game['slug']]] = f
        host.set_shape(n + len(self._games),
                       QSize(self.tile_width, int(self.tile_width * 3 / 2) + TILE_LIFT))
        self._fill()
        shown = bool(games) or bool(pending_jobs)
        self._empty.set(*empty_state_text(empty_text, repacks_on(self)))
        self._empty.setVisible(not shown)
        host.setVisible(shown)

    def scrollContentsBy(self, dx, dy):
        # The bar has its new value; the rows are filled before the grid
        # moves, so the move's own enter/leave finds the tile now under the
        # mouse (its hover lift), as it did when every tile existed.
        self._fill()
        super().scrollContentsBy(dx, dy)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fill()                           # a taller view shows more rows

    def eventFilter(self, obj, ev):
        if obj is self.flow_host and ev.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._fill()                       # new width: new columns; a head grew
        return super().eventFilter(obj, ev)

    def _focus_place(self) -> int | None:
        f = QApplication.focusWidget()
        return next((i for i, t in self._built.items() if t is f), None)

    def _fill(self):
        """Give the rows near the view their tiles, from the spares first;
        hide the tiles that are left over."""
        host = self.flow_host
        total, n = host.count, len(self._pending)
        width = host.width()
        cols, pitch = host.columns(width), host.pitch()
        want: set[int] = set()
        if total > n:
            vh = self.viewport().height()
            if not self.isVisible():           # not laid out yet: guess a screenful
                scr = self.screen()
                vh = max(vh, scr.availableGeometry().height() if scr else 900)
            # The bar catches up with a shorter grid only at the next layout.
            v = min(self.verticalScrollBar().value(),
                    max(0, host.y() + host.heightForWidth(width) - vh))
            reach = pitch * self.BUFFER_ROWS
            top = v - host.y() - host.margin - reach
            bottom = v + vh - host.y() - host.margin + reach
            first, last = max(0, top // pitch), max(0, bottom // pitch)
            want.update(range(first * cols, min(total, (last + 1) * cols)))
            for anchor in (self._focus_place(), self._pin):
                if anchor is not None and anchor < total:
                    r = anchor // cols             # its row and the rows around it
                    want.update(range(max(0, (r - 1) * cols), min(total, (r + 2) * cols)))
            want.difference_update(range(n))
        for i in [i for i in self._built if i not in want]:
            self._spare.append(self._built.pop(i))
        fresh = {}
        need = sorted(i for i in want if i not in self._built)
        if need:
            # The same game's old tile first (its art is ready), then any.
            by_slug: dict[str, list[GameTile]] = {}
            for t in self._spare:
                by_slug.setdefault(t.game.get('slug'), []).append(t)
            rest = []
            for i in need:
                pool = by_slug.get(self._games[i - n]['slug'])
                if pool:
                    fresh[i] = pool.pop()
                else:
                    rest.append(i)
            left = [t for ts in by_slug.values() for t in ts]
            for i in rest:
                fresh[i] = left.pop() if left else self._make(self._games[i - n])
            self._spare = left
            self._built.update(fresh)
        xs = host.xs(width)
        for i, t in enumerate(self._pending):
            self._place(t, i, cols, pitch, xs)
        tiles: dict[str, list[GameTile]] = {}
        for i in sorted(self._built):
            t, g = self._built[i], self._games[i - n]
            if t.game is not g or i in fresh:
                if t.game is not g:
                    t.set_game(g)
                t.rest()
                t.set_selected(g['slug'] in self._sel)
                t.set_job(self._job_of.get(g['slug']))
            self._place(t, i, cols, pitch, xs)
            tiles.setdefault(g['slug'], []).append(t)
        self.tiles = tiles
        keep = max(len(self._built), 2 * cols)
        for t in self._spare[keep:]:
            t.hide()
            t.deleteLater()
        del self._spare[keep:]
        for t in self._spare:
            if not t.isHidden():
                t.hide()

    def _place(self, t: 'GameTile', i: int, cols: int, pitch: int, xs: list[int]):
        r, c = divmod(i, cols)
        p = QPoint(xs[c], self.flow_host.margin + r * pitch)
        if t.pos() != p:
            t.move(p)
        if t.isHidden():
            t.show()

    def _make(self, g: dict) -> 'GameTile':
        t = GameTile(g, width=self.tile_width, theatre=self.theatre)
        t.setParent(self.flow_host)
        self._wire(t)
        return t

    def tile_for(self, slug: str | None = None) -> 'GameTile | None':
        """The tile of `slug` (of the first game when None), built if its
        row had none; it stays until the next set_games or until it's
        focused and left. None when the game isn't shown."""
        i = self.games.get(slug) if slug else (len(self._pending) if self._games else None)
        if i is None:
            return None
        if i not in self._built:
            self._pin = i
            self._fill()
        return self._built.get(i)

    def mark_selected(self, slugs: set):
        self._sel = set(slugs)
        for s, ts in self.tiles.items():
            for t in ts:
                t.set_selected(s in self._sel)

    def reveal(self, slug):
        t = self.tile_for(slug)
        if t is not None:
            self.ensureWidgetVisible(t)

    def set_jobs(self, jobs: 'JobManager'):
        self._job_of = jobs.tile_jobs()
        for slug, ts in self.tiles.items():
            for t in ts:
                t.set_job(self._job_of.get(slug))


class KeepPlace:
    """`with KeepPlace(view): rebuild…` — a rebuild of `view`'s shelves
    (a library reload, an install finishing) keeps the keyboard/controller
    user where they were: the same game's tile gets the focus back, and each
    shelf goes back to its sideways offset. Rows are told apart by their
    `key` (a category, w-99) or else their title, so a renamed shelf keeps
    its place. With `scroll`, the view's own scroll comes back too (Browse:
    a row taken out above the place would otherwise pull the page up)."""

    def __init__(self, scope: QWidget, scroll: bool = False):
        self.scope = scope
        self._keep_scroll = scroll
        self.scroll = None

    def _rows(self):
        return [r for r in self.scope.findChildren(ShelfRow) if not r.isHidden()]

    @staticmethod
    def _id(row) -> str | None:
        return getattr(row, 'key', None) or row.title

    def _view_scroll(self) -> int | None:
        bar = getattr(self.scope, 'verticalScrollBar', None)
        return bar().value() if bar is not None else None

    def __enter__(self):
        f = QApplication.focusWidget()
        self.focus = None
        self.stop = None                          # a spine or a strip card (w-115)
        if isinstance(f, (SpineCard, CategoryCard)) and self.scope.isAncestorOf(f):
            self.stop = self._stop_id(f)
        if isinstance(f, GameTile) and self.scope.isAncestorOf(f):
            row = f.parentWidget()
            while row is not None and not isinstance(row, ShelfRow):
                row = row.parentWidget()
            self.focus = (f.game.get('slug'), self._id(row) if row is not None else None)
        self.offsets = {self._id(r): r.bar.value() for r in self._rows() if r.bar.value()}
        if self._keep_scroll:
            self.scroll = self._view_scroll() or None
        return self

    def take(self) -> 'KeepPlace':
        """A snapshot to put back later (a category page opened from
        Browse): the focus, each shelf's offset and the view's scroll."""
        self.__enter__()
        self.scroll = self._view_scroll()
        return self

    def put_back(self):
        """Back to the snapshot (`take`), now and once the view is laid
        out again."""
        self._scroll_back()
        self._later()

    def _scroll_back(self):
        if self.scroll is not None:
            self.scope.verticalScrollBar().setValue(self.scroll)

    def __exit__(self, *exc):
        self._scroll_back()
        if self.focus is not None or self.stop is not None or self.offsets or self.scroll:
            self._later()
        return False

    def _later(self):
        # New rows are shown by the layout on the next event loop pass;
        # a hidden tile can't take the focus, so put things back then.
        # A child timer: it dies with the view. (A lambda, not the bound
        # method: PyQt holds a plain object's method only weakly, and
        # this KeepPlace is gone once the `with` block ends.)
        t = QTimer(self.scope)
        t.setSingleShot(True)
        t.timeout.connect(lambda: self._restore())
        t.timeout.connect(t.deleteLater)
        t.start(0)

    def _stop_id(self, w) -> tuple | None:
        """A spine is its row's first stop: ('spine', the row); a strip
        card is its category: ('card', key)."""
        if isinstance(w, CategoryCard):
            return ('card', w.key)
        row = w.parentWidget()
        while row is not None and not isinstance(row, ShelfRow):
            row = row.parentWidget()
        return ('spine', self._id(row)) if row is not None else None

    def _find_stop(self, rows):
        kind, ident = self.stop
        for r in rows:
            if kind == 'spine' and r.spine is not None and self._id(r) == ident:
                return r.spine
            if kind == 'card':
                hit = next((c for c in r.cards if c.key == ident), None)
                if hit is not None:
                    return hit
        return None

    def _restore(self):
        self._scroll_back()
        rows = self._rows()
        for r in rows:
            if self._id(r) in self.offsets:
                r.restore_offset(self.offsets[self._id(r)])
        if self.stop is not None:
            target = self._find_stop(rows)
            if target is not None and QApplication.focusWidget() is not target:
                target.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if self.focus is None:
            return
        slug, rid = self.focus
        cur = QApplication.focusWidget()
        # Hiding the old tile moved Qt's focus to some neighbour (or nowhere).
        if not (isinstance(cur, GameTile) and not cur.isHidden()
                and cur.game.get('slug') == slug):
            same = [t for r in rows if self._id(r) == rid for t in r.tiles
                    if t.game.get('slug') == slug]
            anywhere = [t for t in self.scope.findChildren(GameTile)
                        if t.game.get('slug') == slug and not t.isHidden()]
            target = (same or anywhere or [None])[0]
            if target is not None:
                target.setFocus(Qt.FocusReason.OtherFocusReason)


class ListView(QTableWidget):
    """Dense list: thumbnail, name, source, size, played, last played, Proton."""
    clicked = pyqtSignal(dict, object)
    play = pyqtSignal(dict)
    menu = pyqtSignal(dict, QPoint)
    activated = pyqtSignal(dict)
    double = pyqtSignal(dict)
    pending_clicked = pyqtSignal(object)

    COLS = ["", "Game", "Source", "Size", "Played", "Last played", "Proton", "Friends"]
    NUMERIC = (3, 4, 7)

    def __init__(self):
        super().__init__(0, len(self.COLS))
        self.setHorizontalHeaderLabels(self.COLS)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(52)
        self.setIconSize(QSize(30, 45))
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i in self.AUTO_COLS:
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        # Headers line up with their cells: text left, numbers right.
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i in self.NUMERIC:
            self.horizontalHeaderItem(i).setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hh.setMinimumSectionSize(64)
        self.setColumnHidden(self.COLS.index("Proton"), not has('proton'))
        self.setColumnHidden(self.COLS.index("Friends"), True)     # until friends answer
        # No sort column until the user picks one: keep the toolbar's order
        # (otherwise Qt sorts by the empty thumbnail column).
        hh.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setSortingEnabled(True)
        # Keep the last column off the window edge (QTableView owns its
        # viewport margins, so pad via QSS instead).
        self.setObjectName("LibraryList")
        self.games: dict[str, dict] = {}
        self._rows: dict[str, QTableWidgetItem] = {}
        self._syncing = False
        self.cellClicked.connect(self._click)
        self.cellDoubleClicked.connect(
            lambda r, _c: self._game(r) and self.double.emit(self._game(r)))
        self.customContextMenuRequested.connect(self._context)
        self.setContentsMargins(SP['5'], 0, SP['5'], 0)
        # Arrow keys move the details panel along with the highlighted row
        # (a click selects on its own; holding a key down settles first).
        self._cur_timer = QTimer(self)
        self._cur_timer.setSingleShot(True)
        self._cur_timer.setInterval(150)
        self._cur_timer.timeout.connect(self._emit_current)
        self.currentCellChanged.connect(self._current_changed)
        # Covers decoded in the background, set a batch at a time (_set_icons).
        self._icons: dict[str, QPixmap] = {}
        self._icon_timer = QTimer(self)
        self._icon_timer.setSingleShot(True)
        self._icon_timer.setInterval(50)
        self._icon_timer.timeout.connect(self._set_icons)
        # Scrolling, sorting or resizing asks for the icons now in view.
        self._paths: dict[str, str] = {}
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(30)
        self._load_timer.timeout.connect(self._load_visible)
        self.verticalScrollBar().valueChanged.connect(lambda _v: self._load_timer.start())
        hh.sortIndicatorChanged.connect(lambda *_a: self._load_timer.start())

    def _current_changed(self, row, _col, prev, _pcol):
        if self._syncing or row < 0 or row == prev \
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return
        self._cur_timer.start()

    def _emit_current(self):
        row = self.currentRow()
        if row >= 0 and self._game(row):
            self.clicked.emit(self._game(row), Qt.KeyboardModifier.NoModifier)

    def reset_sort(self):
        """The toolbar's Sort was changed: it wins over a header click."""
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)

    def keyPressEvent(self, ev):
        row = self.currentRow()
        if row >= 0 and ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit(self._game(row))
        elif row >= 0 and ev.key() == Qt.Key.Key_Menu:
            rect = self.visualItemRect(self.item(row, 1))
            self.menu.emit(self._game(row), self.viewport().mapToGlobal(rect.center()))
        else:
            super().keyPressEvent(ev)

    def _game(self, row):
        it = self.item(row, 1)
        return self.games.get(it.data(Qt.ItemDataRole.UserRole)) if it else {}

    def _click(self, row, _col):
        mods = QApplication.keyboardModifiers()
        self.clicked.emit(self._game(row), mods)

    def _context(self, pos):
        row = self.rowAt(pos.y())
        if row >= 0:
            self.menu.emit(self._game(row), self.viewport().mapToGlobal(pos))

    AUTO_COLS = (0, 2, 3, 4, 5, 6, 7)

    def set_games(self, games, empty_text=None, pending_jobs=()):
        self._syncing = True
        self.setSortingEnabled(False)
        # Columns sized to their contents re-measure every row on each
        # setItem — a few hundred games took most of a second. Fixed while
        # filling, measured once at the end.
        hh = self.horizontalHeader()
        for i in self.AUTO_COLS:
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
        self.setUpdatesEnabled(False)
        self.games = {g['slug']: g for g in games}
        self._rows: dict[str, QTableWidgetItem] = {}      # slug -> its icon cell
        self._paths: dict[str, str] = {}                  # slug -> cover path, not asked for yet
        jobs = list(pending_jobs)
        self.setRowCount(len(jobs) + len(games))
        for r, job in enumerate(jobs):             # installs in progress, on top
            self.setItem(r, 0, QTableWidgetItem())
            it = SortItem(f"Installing — {job.name}", '')
            it.setForeground(QColor(P['subtext']))
            self.setItem(r, 1, it)
            for c in range(2, len(self.COLS)):
                self.setItem(r, c, SortItem('', ''))
        for r, g in enumerate(games, start=len(jobs)):
            icon_item = QTableWidgetItem()
            path = g.get('cover') or (ART.cached(g['cover_url']) if g.get('cover_url') else None)
            if path:                       # decoded off the GUI thread, only once near the viewport
                self._paths[g['slug']] = path
            self.setItem(r, 0, icon_item)
            self._rows[g['slug']] = icon_item
            cells = [
                (g.get('display_name', g['slug']), (g.get('display_name') or '').lower()),
                (SOURCE_LABEL.get(g.get('source', 'nexus'), ''), g.get('source', '')),
                (fmt_size(g.get('disk_bytes')) or '—', g.get('disk_bytes') or 0),
                (fmt_hours(g.get('playtime_minutes')) or '—', g.get('playtime_minutes') or 0),
                (fmt_relative(g.get('last_played')) or 'never', g.get('last_played') or ''),
                (g.get('proton') or '—', g.get('proton') or ''),
                (str(len(g.get('friends') or ())) if g.get('friends') else '—',
                 len(g.get('friends') or ())),
            ]
            for c, (text, key) in enumerate(cells, start=1):
                it = SortItem(text, key)
                if c in self.NUMERIC:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                        | Qt.AlignmentFlag.AlignVCenter)
                if c == 7 and g.get('friends'):
                    it.setToolTip(html.escape(FRIENDS.owned_by_text(g['friends'])))
                if c == 1:
                    it.setData(Qt.ItemDataRole.UserRole, g['slug'])
                    if g.get('favorite'):
                        it.setText(f"★ {text}")
                self.setItem(r, c, it)
        self.setColumnHidden(self.COLS.index("Friends"), not FRIENDS.usable())
        self.setSortingEnabled(True)
        for i in self.AUTO_COLS:
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.setUpdatesEnabled(True)
        self._syncing = False
        self._load_timer.start()

    ICON_AHEAD = 10                    # rows past the viewport edge that are asked for early

    def _load_visible(self):
        """Ask for the icons of the rows in (and just around) the viewport:
        3,000 rows used to queue 3,000 decodes and stat each cover twice
        before the first frame. The key (one stat) is computed once per row."""
        if not self._paths or not self.rowCount():
            return
        first = self.rowAt(0)
        first = 0 if first < 0 else first
        last = self.rowAt(self.viewport().height() - 1)
        last = self.rowCount() - 1 if last < 0 else last
        for r in range(max(0, first - self.ICON_AHEAD),
                       min(self.rowCount(), last + self.ICON_AHEAD + 1)):
            it = self.item(r, 1)
            slug = it.data(Qt.ItemDataRole.UserRole) if it else None
            path = self._paths.pop(slug, None) if slug else None
            if path is None:
                continue
            key = ART.key(path, 30, 45)
            if key is None:
                continue
            pm = ART.get(key)
            if pm is not None:
                self._cover(slug, pm)
            else:                      # by slug: the row may have moved or gone
                ART.request_key(key, lambda pm, slug=slug: self._cover(slug, pm))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._load_timer.start()

    def _cover(self, slug, pm):
        if pm is not None:
            self._icons[slug] = pm
            if not self._icon_timer.isActive():
                self._icon_timer.start()

    def _set_icons(self):
        # Each icon set while the icon column sizes itself to its contents
        # re-measured the whole column (~4 ms a cover, seconds for a big
        # library): the batch goes in with it fixed, measured once after.
        icons, self._icons = self._icons, {}
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        for slug, pm in icons.items():
            # By slug through the row's own item (it moves with sorting): a
            # covers-arriving burst used to scan every row for each one.
            it = self._rows.get(slug)
            if it is not None:
                try:
                    it.setIcon(QIcon(rounded_pixmap(pm, R['sm'] / 1.5)))
                except RuntimeError:               # the table was refilled since
                    pass
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

    def mark_selected(self, slugs):
        self._syncing = True
        sel = QItemSelection()
        last = self.columnCount() - 1
        for r in range(self.rowCount()):
            it = self.item(r, 1)
            if it and it.data(Qt.ItemDataRole.UserRole) in slugs:
                sel.select(self.model().index(r, 0), self.model().index(r, last))
        # One select call: selectRow() in a loop replaces the selection under
        # ExtendedSelection, so only the last row stayed highlighted.
        F = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(sel, F.ClearAndSelect | F.Rows)
        self._syncing = False

    def reveal(self, slug):
        for r in range(self.rowCount()):
            it = self.item(r, 1)
            if it and it.data(Qt.ItemDataRole.UserRole) == slug:
                self.scrollToItem(it)

    def set_jobs(self, jobs):
        pass


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .art import ART, rounded_pixmap  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .gameinfo import SOURCE_LABEL  # noqa: E402
from .shelves import ShelfRow  # noqa: E402
from .storage import SortItem  # noqa: E402
from .tiles import CategoryCard, GameTile, SpineCard  # noqa: E402
from .widgets import empty_state_text, EmptyState, repacks_on  # noqa: E402
