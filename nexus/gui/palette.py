"""The command palette (Ctrl+K): one search box for games (owned ones too),
Settings rows, pages, commands, Library categories, wishlist deals and news
stories, in sections; on a game, everything its menu offers. Type a few
letters ("hdes", "move noc", "seeding"), Up/Down to choose, Enter to run;
a verb first ("uninstall hades", "proton ge 10 hades") lists that action
for the games named, with a line saying what Enter does (palette_verbs);
Tab (or Right) on a game lists its actions. Desktop only: Theatre has its
own search. An overlay over the window, never a dialog (niri floats those).
What matches and how it's grouped lives in palette_model (no Qt)."""

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter
from PyQt6.QtWidgets import (QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QVBoxLayout, QWidget)

from nexus import smart

from .palette_model import (Entry, fuzzy_score, grouped, rank, RECENT_MAX,  # noqa: F401
    RESULTS)
from . import palette_verbs
from .motion import crossfade
from .theme import FS, G, MS, P, R, SP

HEAD = Qt.ItemDataRole.UserRole + 1       # a section heading row
COALESCE_MS = 16                          # keys typed within one frame: one refill
WARM_MS = 300                             # typing paused: load Deals / News if not yet
# Picks that change daily stay out of Recent, and so do verbs (an action on a game).
UNREMEMBERED = frozenset({'deal', 'news', 'verb'})
STORE_NAMES = dict(smart.STORES)
PLACEHOLDER = "Search games, settings, categories, deals, news and commands…"


class CommandPalette(QFrame):
    """The overlay. `source()` gives the entries (built fresh each time it
    opens, so nothing goes stale); `actions(game)` a game's entries;
    `late()` the costlier ones (Settings rows, Library categories, deals,
    news), one event-loop pass after it shows; `warm()` runs once a search
    is typed, to load sources not loaded yet; `busy()` names the sources
    still loading ("deals"). Results come in sections under headings.
    `verb(key, game, arg)` runs a verb row's action (w-194); `protons()`
    names the installed Proton builds ("proton ge 10 hades"); `verb_words()`
    the verbs this machine offers (no "proton" on Windows)."""
    closed = pyqtSignal()
    picked = pyqtSignal(str)              # the entry's key, for "recent"

    def __init__(self, parent: QWidget, source, actions, late=None, warm=None, busy=None,
                 verb=None, protons=None, verb_words=None):
        super().__init__(parent)
        self.setObjectName("PaletteScrim")
        self.source, self.actions = source, actions
        self.late, self.warm, self.busy = late, warm, busy
        self.verb, self.protons, self.verb_words = verb, protons, verb_words
        self._verb_words = None               # verb_words() as it opened
        self.recent: list[str] = []
        self._all: list[Entry] = []
        self._extra: list[Entry] = []         # late()'s entries
        self._game: dict | None = None
        self._filling = self._again = self._warmed = False
        self._chosen = False                  # Up/Down since the query last changed
        # Children, so they die with the palette (never a lambda on a window).
        self._fill_timer = self._timer(COALESCE_MS, self._refill)
        self._late_timer = self._timer(0, self._run_late)
        self._warm_timer = self._timer(WARM_MS, self._run_warm)
        self.panel = QFrame(self)
        self.panel.setObjectName("Palette")
        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(SP['3'], SP['3'], SP['3'], SP['3'])
        lay.setSpacing(SP['2'])
        self.edit = QLineEdit()
        self.edit.setObjectName("PaletteSearch")
        # Up/Down choose a row here: SpatialNav (an app filter, it sees keys
        # first) must not move focus out to whatever lies below the overlay.
        self.edit.NATIVE_ARROWS = 'all'
        self.edit.textChanged.connect(self._typed)
        self.edit.installEventFilter(self)
        lay.addWidget(self.edit)
        self.list = QListWidget()
        self.list.setObjectName("PaletteList")
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.itemClicked.connect(self._run)
        self.list.currentRowChanged.connect(self._show_preview)
        lay.addWidget(self.list)
        # What Enter will do on a verb row ("Play Hades with GE-Proton10-3
        # from now on"); hidden on any other row.
        self.preview = QLabel()
        self.preview.setObjectName("PalettePreview")
        self.preview.setWordWrap(True)
        self.preview.hide()
        lay.addWidget(self.preview)
        parent.installEventFilter(self)
        self.hide()

    def _timer(self, ms: int, slot) -> QTimer:
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(ms)
        t.timeout.connect(slot)
        return t

    def _style(self):
        self.panel.setStyleSheet(f"""
            #Palette {{ background: {P['surface_solid']}; border: 1px solid {P['border']};
                        border-radius: {R['card']}px; }}
            QLineEdit#PaletteSearch {{ background: {P['surface_1']}; color: {P['text']};
                border: 1px solid {P['accent']}; border-radius: {R['control']}px;
                padding: {SP['2']}px {SP['3']}px; font-size: 16px; }}
            QListWidget#PaletteList {{ background: transparent; border: none; color: {P['text']};
                outline: 0; }}
            QListWidget#PaletteList::item {{ padding: {SP['1_5']}px {SP['2']}px;
                border-radius: {R['control']}px; }}
            QListWidget#PaletteList::item:selected {{ background: {P['accent_16']};
                color: {P['text']}; }}
            QListWidget#PaletteList::item:disabled {{ color: {P['muted']}; }}
            QLabel#PalettePreview {{ color: {P['muted']}; font-size: {FS['xs']}px;
                padding: {SP['1']}px {SP['2']}px 0 {SP['2']}px; }}""")

    # ---- open / close ----
    def open(self, game: dict | None = None):
        self._style()
        self._game = None
        self._verb_words = self.verb_words() if self.verb_words is not None else None
        self.setGeometry(self.parentWidget().rect())
        self._place()
        if game is not None:
            self._open_game(game)
        else:
            self._all, self._extra, self._warmed = self.source(), [], False
            self._chosen = False
            self.edit.setPlaceholderText(PLACEHOLDER)
            self.edit.blockSignals(True)
            self.edit.clear()
            self.edit.blockSignals(False)
            self._refill()
            if self.late is not None:
                self._late_timer.start()
        with crossfade(None if self.isVisible() else self.parentWidget(), MS['base']):
            self.raise_()
            self.show()
        self.edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _open_game(self, game: dict):
        self._game = game
        self._late_timer.stop()
        self._warm_timer.stop()
        self._all = self.actions(game)
        self.edit.setPlaceholderText(f"{game.get('display_name', game['slug'])} — what to do?"
                                     "   (Backspace: back)")
        self.edit.blockSignals(True)
        self.edit.clear()
        self.edit.blockSignals(False)
        self._refill()

    def reload(self):
        """A source has new data (Deals or News loaded): the entries again,
        the same row kept chosen. While a fill runs (a source can answer
        synchronously) only the data is stored; the fill after picks it up."""
        if not self.isVisible() or self._game is not None:
            return
        self._all = self.source()
        if self.late is not None and not self._late_timer.isActive():
            self._extra = list(self.late())
        if self._filling:
            self._again = True
            return
        self._refill(keep=True)

    def escape(self):
        """Esc: from a game's actions back to everything, else close."""
        if self._game is not None:
            self.open()
        else:
            self.close_palette()

    def close_palette(self):
        if self.isVisible():
            with crossfade(self.parentWidget(), MS['exit']):
                self.hide()
            self.closed.emit()

    def hideEvent(self, ev):
        for t in (self._fill_timer, self._late_timer, self._warm_timer):
            t.stop()
        super().hideEvent(ev)

    def _place(self):
        w = min(620, max(360, self.width() - 2 * SP['8']))
        self.panel.setFixedWidth(w)
        rows = RESULTS * 34 + 60
        self.panel.setGeometry((self.width() - w) // 2, max(SP['8'], self.height() // 8), w,
                               min(rows, self.height() - 2 * SP['8']))

    # ---- results ----
    def _typed(self, text: str):
        self._chosen = False
        self._fill_timer.start()
        if text.strip() and self._game is None and not self._warmed \
                and self.warm is not None:
            self._warm_timer.start()                # restarts: once typing pauses

    def _run_late(self):
        if self.isVisible() and self._game is None:
            self._extra = list(self.late())
            self._refill(keep=True)

    def _run_warm(self):
        if self.isVisible() and self._game is None and not self._warmed \
                and self.edit.text().strip():
            self._warmed = True
            self.warm()

    def flush(self):
        """Fill now if typing left a refill waiting, and run the late pass
        if it hasn't yet (keys and Enter queued right after Ctrl+K)."""
        if self._late_timer.isActive():
            self._late_timer.stop()
            self._extra = list(self.late())
            self._fill_timer.start()               # one fill below, with the late rows
        if self._fill_timer.isActive():
            self._refill()

    def _refill(self, *_, keep: bool = False):
        if self._filling:
            self._again = True
            return
        self._fill_timer.stop()
        self._filling = True
        try:
            self._fill(keep)
        finally:
            self._filling = False
        if self._again:
            self._again = False
            self._refill(keep=True)

    def _fill(self, keep: bool):
        # The row stays chosen only when you chose it (Up/Down); else the top hit.
        was = self._key_at(self.list.currentItem()) if keep and self._chosen else None
        q = self.edit.text()
        self.list.clear()
        if self._game is not None:                  # a game's actions: all of them
            for e in rank(self._all, q, [], len(self._all)):
                self._add(e)
        else:
            groups = grouped(self._all + self._extra, q, self.recent, verbs=self._verbs(q))
            for title, es in groups:
                self._heading(title)
                for e in es:
                    self._add(e)
            busy = list(self.busy()) if q.strip() and self.busy is not None else []
            if busy:
                self._note(f"Loading {' and '.join(busy)}…")
            elif q.strip() and not groups:
                self._note("Nothing found")
        rows = [i for i in range(self.list.count())
                if self.list.item(i).flags() & Qt.ItemFlag.ItemIsEnabled]
        pick = next((i for i in rows if was and self._key_at(self.list.item(i)) == was),
                    rows[0] if rows else None)
        if pick is not None:
            self.list.setCurrentRow(pick)

    def _verbs(self, q: str) -> list:
        """Ctrl+K's verb rows for `q` (none unless it starts with a verb
        word): its games scored once, actions asked for the best few only."""
        if self.verb is None:
            return []
        parsed = palette_verbs.parse(q, allowed=self._verb_words)
        if parsed is None:
            return []
        if parsed.verb == 'proton' and self.protons is not None:
            parsed = palette_verbs.parse(q, self.protons(), self._verb_words)
        return palette_verbs.rows(parsed, self._all, self.actions, self.verb)

    def _show_preview(self, row: int):
        it = self.list.item(row) if row >= 0 else None
        e = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        text = e.preview if e is not None else ''
        self.preview.setText(text)
        self.preview.setVisible(bool(text))

    @staticmethod
    def _key_at(it) -> str | None:
        e = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        return e.key or e.title if e is not None else None

    def _add(self, e: Entry):
        it = QListWidgetItem(e.title + (f"   ·   {e.hint}" if e.hint else ''))
        if e.glyph:
            it.setIcon(QIcon(glyph_pixmap(e.glyph, P['accent'] if e.kind == 'game'
                                          else P['subtext'], 16)))
        it.setData(Qt.ItemDataRole.UserRole, e)
        if not e.enabled:
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        self.list.addItem(it)

    def _heading(self, title: str):
        """A section's name: small, muted, never chosen."""
        it = QListWidgetItem(title.upper())
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        # Every row holds an Entry; this one can't be run (disabled).
        it.setData(Qt.ItemDataRole.UserRole, Entry('heading', title, enabled=False))
        it.setData(HEAD, True)
        f = QFont(self.list.font())
        f.setPixelSize(FS['2xs'])
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        it.setFont(f)
        it.setForeground(QColor(P['muted']))
        it.setSizeHint(QSize(0, SP['6'] + (SP['2'] if self.list.count() else 0)))
        it.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        self.list.addItem(it)

    def _note(self, text: str):
        """A muted line that isn't a result ("Loading deals…")."""
        it = QListWidgetItem(text)
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        it.setData(Qt.ItemDataRole.UserRole, Entry('note', text, enabled=False))
        it.setForeground(QColor(P['muted']))
        self.list.addItem(it)

    def headings(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())
                if self.list.item(i).data(HEAD)]

    def current(self) -> Entry | None:
        self.flush()
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def _move(self, step: int):
        self.flush()
        self._chosen = True
        n = self.list.count()
        if not n:
            return
        i = self.list.currentRow()
        for _ in range(n):
            i = (i + step) % n
            if self.list.item(i).flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentRow(i)
                return

    def _run(self, it=None):
        e = it.data(Qt.ItemDataRole.UserRole) if it is not None else self.current()
        if e is None or not e.enabled:
            return
        if e.kind == 'game' and e.run is None:
            self._open_game(e.game)
            return
        in_game = self._game is not None
        self.hide()
        self.closed.emit()
        done = e.run() if e.run is not None else None
        # A pick that couldn't open (a category gone, a Settings row that
        # doesn't apply: run() says False) isn't remembered either.
        if e.key and not in_game and e.kind not in UNREMEMBERED and done is not False:
            self.recent = [e.key] + [k for k in self.recent if k != e.key][:RECENT_MAX - 1]
            self.picked.emit(e.key)

    # ---- keys and size ----
    def eventFilter(self, obj, ev):
        if obj is self.parentWidget() and ev.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(obj.rect())
            self._place()
        elif obj is self.edit and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Escape:
                self.escape()
                return True
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._move(1 if k == Qt.Key.Key_Down else -1)
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._run()
                return True
            if k in (Qt.Key.Key_Tab, Qt.Key.Key_Right) and self._game is None and (
                    k == Qt.Key.Key_Tab or self.edit.cursorPosition() == len(self.edit.text())):
                e = self.current()               # (not on every key: typing is coalesced)
                if e is not None and e.game:
                    self._open_game(e.game)
                    return True
            if k == Qt.Key.Key_Backspace and self._game is not None and not self.edit.text():
                self.open()
                return True
        return False

    def mousePressEvent(self, ev):
        if not self.panel.geometry().contains(ev.position().toPoint()):
            self.close_palette()
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.fillRect(self.rect(), QColor(0, 0, 0, 115))
        pt.end()



def page_entries(win) -> list[Entry]:
    """Pages, System sections and the commands the window has."""
    E = Entry
    out = []
    names = {win.HOME: ("Home", G['home']), win.LIBRARY: ("Library", G['library']),
             win.DEALS: ("Deals", G['deals']), win.NEWS: ("News", G['news']),
             win.PROTON: ("Proton builds", G['proton']),
             win.DOWNLOADS: ("Downloads", G['download']),
             win.SETTINGS: ("Settings", G['settings'])}
    for key, (title, glyph) in names.items():
        b = win.nav.get(key) if hasattr(win, 'nav') else None
        if b is not None and b.isHidden():
            continue
        out.append(E('page', title, "page", glyph, lambda k=key: win.go(k), key=f"page:{key}"))
    for key, title, glyph in (('activity', "Activity", G['activity']),
                              ('storage', "Storage · Clean up", G['storage']),
                              ('health', "Health · Doctor", G['health']),
                              ('play', "Play history", G['history'])):
        out.append(E('page', title, "System", glyph, lambda k=key: win.go(k) if k != 'play'
                     else (win.go(win.SYSTEM), win.system.show_section('play')),
                     key=f"page:{key}", keywords="system"))
    for key, title, glyph, fn, kw in (
            ('install', "Install a repack…", G['plus'], win.open_install, "add game"),
            ('import', "Add another game (installer or folder)…", G['plus'],
             lambda: (win.open_install(), win.install._browse_installer()), "gog import"),
            ('refresh', "Refresh the library", G['refresh'], win.refresh_library, "reload"),
            ('surprise', "Surprise me", G['dice'], win.surprise, "random pick"),
            ('theatre', "Theatre mode", G['tv'], lambda: win.set_theatre(True), "tv couch"),
            ('sizes', "Measure disk usage", G['storage'],
             lambda: win.run(['--list', '--sizes'], "Measuring disk usage"), "size"),
            ('doctor', "Run the health check", G['health'],
             lambda: (win.go('health'), win.health.refresh()), "doctor"),
            ('report', "Report a problem", G['shield_alert'], win.open_report,
             "bug crash issue github"),
            ('debug', "Show the debug log", G['log'],
             lambda: (win.go('activity'), win.activity.show_debug(True)), "console")):
        out.append(E('command', title, "", glyph, fn, key=f"cmd:{key}", keywords=kw))
    return out


def setting_entries(st, open_at) -> list[Entry]:
    """Each Settings category, and each of its rows that applies here and
    has a key; Enter opens Settings there (`open_at(cat, row)`), the row
    scrolled to and lit. Nothing from the lazy page's placeholder."""
    if not isinstance(st, SettingsPage):
        return []
    out = []
    for key, cat in st.categories.items():
        glyph = G.get(cat.glyph, G['settings'])
        out.append(Entry('setting', cat.title, "Settings", glyph,
                         lambda k=key: open_at(k), key=f"set:{key}",
                         keywords="settings " + cat._keys))
        for row in cat.rows:
            short = row.key.partition('.')[2]
            title = row.title.text()
            if not row.available or not short or not title:
                continue
            out.append(Entry('setting', title, cat.title, glyph,
                             lambda k=key, r=short: open_at(k, r), key=f"set:{key}.{short}",
                             keywords=row._keys))
    return out


def category_entries(groups, open_category) -> list[Entry]:
    """The Library's categories and collections (the hub's groups); Enter
    opens the category's page. A key keeps its own ':'s ('cat:genre:RPG')."""
    out, seen = [], set()
    for grp in groups:
        for c in grp.cats:
            if c.key in seen:
                continue
            seen.add(c.key)
            out.append(Entry('category', c.title, grp.title, c.glyph,
                             lambda k=c.key: open_category(k), key=f"cat:{c.key}",
                             keywords=c.kind))
    return out


def deal_hint(g: dict) -> str:
    """"-40% · €11.99 · lowest ever", or the price alone off sale."""
    p = g.get('price') or {}
    cut = p.get('cutPct') if p.get('onSale') else 0
    parts = [f"-{cut}%" if cut else '', p.get('currentStr') or '',
             "lowest ever" if cut and p.get('atHistoricalLow') else '']
    return "  ·  ".join(x for x in parts if x)


def deal_entries(items: list[dict], open_wish) -> list[Entry]:
    """Wishlist games from the Deals data already loaded (on sale first)."""
    return [Entry('deal', g['title'], deal_hint(g), G['deals'],
                  lambda it=g: open_wish(it), key=f"deal:{g.get('appid') or g['title']}",
                  boost=1.0 if (g.get('price') or {}).get('onSale') else 0.0)
            for g in items if g.get('title')]


def news_entries(items: list[dict], open_story) -> list[Entry]:
    """Stories from the News data already loaded."""
    out = []
    for it in items:
        if not it.get('title'):
            continue
        hint = "  ·  ".join(x for x in (it.get('source') or '', fmt_relative(it.get('date')) or '')
                            if x)
        out.append(Entry('news', it['title'], hint, G['news'], lambda i=it: open_story(i),
                         key=f"news:{it.get('link') or it['title']}"))
    return out


def game_hint(g: dict) -> str:
    src = g.get('source', 'nexus')
    if g.get('installed', True) is False:             # owned on a store, not installed
        return f"{STORE_NAMES.get(src, src.title())}  ·  not installed"
    return {'nexus': "Repack", 'steam': "Steam", 'heroic': "Heroic"}.get(src, '')


def game_entries(games: list[dict]) -> list[Entry]:
    """One per game (owned ones too, while the Library shows them; one per
    duplicate set); Enter (or Tab) lists its actions."""
    return [Entry('game', g.get('display_name', g['slug']), game_hint(g), G['gamepad'], None, g,
                  keywords=g['slug'].replace('-', ' '), key=f"game:{g['slug']}")
            for g in games if not g.get('hidden') and not g.get('dup_of')]


def action_entries(win, game: dict) -> list[Entry]:
    from .actions import action_glyph, game_actions
    out = [Entry('action', a.label, a.sub, action_glyph(a),
                 lambda k=a.key: win.on_game_action(k, win.game(game['slug']) or game),
                 enabled=a.enabled, key=a.key)
           for a in game_actions(game)]
    return out


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .fmt import fmt_relative  # noqa: E402
from .settings import SettingsPage  # noqa: E402
from .widgets import glyph_pixmap  # noqa: E402
