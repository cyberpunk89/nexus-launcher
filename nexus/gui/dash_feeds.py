"""Home's widgets fed from outside: news, the wishlist's deals and friends."""

from datetime import datetime

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget)

from nexus import gamedb, storeinfo

from .common import alive, has_wishlist
from .fmt import fmt_ago, fmt_relative
from .home_feed import today
from .theme import FS, G, GLYPH_H, GRAD, P, PERSON_H, PILL_H, R, scaled, SP
from .dash_base import ClickRow, DashWidget, game_row, open_url


class NewsWidget(DashWidget):
    KIND, TITLE, GLYPH, GRAD, LINK = 'news', "News", G['news'], 'aurora', 'news'

    def why(self, hub):
        page = getattr(hub, 'newspage', None)
        items = (getattr(page, 'data', None) or {}).get('items') or []
        by_app = getattr(page, 'games_by_appid', None)
        mine = {a for a, g in (by_app if isinstance(by_app, dict) else {}).items()
                if not g.get('hidden') and not g.get('dup_of')}
        n = sum(1 for it in items if it.get('kind') == 'steam' and it.get('appid') in mine)
        return f"{n} stor{'ies' if n != 1 else 'y'} about your games" if n else ''

    def fill(self, hub):
        self.clear()
        if not hub.config.get('news', True):
            self.body.addWidget(label("The News page is off (Settings).", "Muted", wrap=True))
            return
        items = (getattr(hub.newspage, 'data', {}) or {}).get('items', [])
        if not items:
            if not self._error(hub.newspage.error, lambda: hub.newspage.refresh(force=True)):
                self.body.addWidget(label("Loading headlines…", "Muted"))
                hub.newspage.refresh()            # once; cached by the CLI
            return
        n = {'small': 3, 'tall': 6, 'wide': 4, 'full': 6}[self.size_]
        by_app = getattr(hub.newspage, 'games_by_appid', None)
        by_app = by_app if isinstance(by_app, dict) else {}
        mine = {a for a, g in by_app.items() if not g.get('hidden') and not g.get('dup_of')}
        items = your_games_first(items, mine, n, today())      # w-167
        ready = {a for a in mine if by_app[a].get('update_pending')}
        for it in items[:n]:
            self.body.addWidget(self._story_row(it, hub, ready))
        self.add_more(items[n:], lambda it: self._story_row(it, hub, ready))

    def _story_row(self, it, hub, ready=frozenset()):
        """Thumbnail, headline, source · time; opens the story in the News
        page's reader."""
        w = ClickRow()
        w.clicked.connect(lambda: (hub.go(hub.NEWS), hub.newspage.open_item(it)))
        lay = QHBoxLayout(w)
        lay.setContentsMargins(SP['1'], SP['1'], SP['1'], SP['1'])
        lay.setSpacing(SP['2_5'])
        art = NewsArt(it, 64, 36, R['sm'] - 2, hub.newspage._image_for)
        art.load()                       # a handful of rows: fine to load now
        lay.addWidget(art, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = plain_label(it.get('title', ''), None, wrap=True)
        t.setStyleSheet(f"color: {P['text']}; font-size: {FS['xs']}px;")
        col.addWidget(t)
        role = news_style(it)[0]
        sub = label(" · ".join(x for x in (it.get('source'), fmt_relative(it.get('date')))
                               if x), None)
        sub.setStyleSheet(f"color: {P[role]}; font-size: {FS['2xs']}px;")
        extra = [t, sub]
        if it.get('kind') == 'steam' and it.get('appid') in ready:
            line = QHBoxLayout()                 # "· Update ready", in the warning colour
            line.setSpacing(0)
            line.addWidget(sub)
            tag = label(" \u00b7 ", None)
            tag.setStyleSheet(f"color: {P[role]}; font-size: {FS['2xs']}px;")
            note = label("Update ready", None)
            note.setStyleSheet(f"color: {P['warning']}; font-size: {FS['2xs']}px;")
            for x in (tag, note):
                line.addWidget(x)
                extra.append(x)
            line.addStretch()
            col.addLayout(line)
        else:
            col.addWidget(sub)
        lay.addLayout(col, 1)
        for x in extra:
            x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        return w


class WishTile(ClickRow):
    """One Wishlist game as store art (Wide and Full): the 'why' pill on the
    art (-40%, in 12 days), the title and the price line."""

    def __init__(self, row: dict, on_click, friend: str = ''):
        super().__init__()
        self.row = row
        self.clicked.connect(on_click)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['1'])
        self.art = FlexArt(R['sm'])
        self.art.round_all = True
        self.art.top_left = [(row['pill'], row['role'])]
        self.art.set_url(row['g'].get('headerImage'))
        lay.addWidget(self.art)
        self.title = plain_label(row['g'].get('title') or '', None)
        self.title.setStyleSheet(f"color: {P['text']}; font-size: {FS['xs']}px;")
        self.sub = plain_label(" · ".join(x for x in (row['line'], friend) if x), None)
        self.sub.setStyleSheet(f"color: {P['muted']}; font-size: {FS['2xs']}px;")
        for x in (self.title, self.sub):
            x.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(x)
        self.setToolTip(" · ".join(x for x in (row['g'].get('title'), row['why']) if x))


class TileGrid(QWidget):
    """Tiles in as many columns as fit (at most `max_cols`, at least two), placed
    by hand so the card's height follows its width. Tiles keep Steam's art
    shape, so a tile's height is a function of its width."""
    MIN_W = 132

    def __init__(self, tiles, max_cols: int):
        super().__init__()
        self.tiles = list(tiles)
        self.max_cols = max_cols
        self.gap_x, self.gap_y = SP['3'], SP['4']
        for t in self.tiles:
            t.setParent(self)
        pol = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        pol.setHeightForWidth(True)
        self.setSizePolicy(pol)

    def columns(self, width: int) -> int:
        fit = (width + self.gap_x) // (scaled(self.MIN_W) + self.gap_x)
        return max(2, min(self.max_cols, fit))

    def _rows(self, width: int):
        cols = self.columns(width)
        tw = max(1, (width - (cols - 1) * self.gap_x) // cols)
        heights = []
        for i in range(0, len(self.tiles), cols):
            heights.append(max(t.heightForWidth(tw) for t in self.tiles[i:i + cols]))
        return cols, tw, heights

    def heightForWidth(self, w: int) -> int:
        _c, _tw, heights = self._rows(w)
        return sum(heights) + self.gap_y * max(len(heights) - 1, 0)

    def sizeHint(self) -> QSize:
        w = 2 * scaled(self.MIN_W) + self.gap_x
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self) -> QSize:
        # No height floor: at its narrowest the grid is many rows tall, and the
        # card (whose minimum is summed from it) would be stretched that far.
        return QSize(2 * scaled(self.MIN_W) + self.gap_x, 0)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.place()

    def place(self):
        cols, tw, heights = self._rows(self.width())
        y = 0
        for r, h in enumerate(heights):
            for c, t in enumerate(self.tiles[r * cols:(r + 1) * cols]):
                t.setGeometry(c * (tw + self.gap_x), y, tw, h)
                t.show()
            y += h + self.gap_y


class DealsWidget(DashWidget):
    """Wishlist (w-163; it was Wishlist deals and Upcoming): one ranked list of
    the wishlist games on sale and the unreleased ones (gamedb.wishlist_rows),
    each saying why it is there ("-40% today", "Out in 12 days · pre-order").
    Small and Tall are rows; Wide and Full are store-art tiles, four and six
    across, with the why as a pill on the art. A friend line ("Cara owns it")
    only while Friends is on. From the summary the Deals page already holds
    (Game-db's, or the Steam wishlist): no calls of its own. With neither, or
    with nothing on sale and nothing coming, the card is not on Home (Customise
    says what it needs)."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'deals', "Wishlist", G['deals'], 'dawn', 'deals'
    ROWS = {'small': 5, 'tall': 9}
    TILES = {'wide': 8, 'full': 12}
    ACROSS = {'wide': 4, 'full': 6}
    NEEDS = "Needs Steam or Game-db · Open Settings"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tiles: TileGrid | None = None
        self.count = label("", "Muted")                  # "5 on sale · 4 coming"
        if self.head_lay is not None:
            at = self.head_lay.indexOf(self.open_btn) if self.LINK else self.head_lay.count()
            self.head_lay.insertWidget(at, self.count)

    def has_content(self, hub):
        if not has_wishlist(hub):
            return False
        page = hub.dealspage
        return not page._loaded or bool(gamedb.wishlist_rows(page._data()))

    def needs_note(self, hub):
        return "" if has_wishlist(hub) else self.NEEDS

    def clear(self):
        self.tiles = None
        super().clear()

    @staticmethod
    def _friend(hub, g: dict) -> str:
        if not hub.config.get('friends_enabled') or not g.get('appid'):
            return ''
        names = [r.get('name') for r in FRIENDS.owners(g['appid']) if r.get('name')]
        return f"{_and(names, 2)} {'owns' if len(names) == 1 else 'own'} it" if names else ''

    def _open(self, hub, row: dict):
        g = row['g']
        if row['kind'] == 'sale':
            hub.go(hub.DEALS)
            return
        page = hub.dealspage
        base = page._base()
        url = g.get('steamUrl') or (gamedb.detail_url(base, g['appid'])
                                    if base and g.get('appid') else '')
        page._open(url)

    def _row(self, hub, row: dict) -> ClickRow:
        why = " · ".join(x for x in (row['why'], self._friend(hub, row['g'])) if x)
        right = []
        if row['price']:
            price = label(row['price'], None)
            hot = row['kind'] == 'sale'
            price.setStyleSheet(f"color: {P['text' if hot else 'subtext']}; "
                                f"font-size: {FS['xs']}px;" + (" font-weight: 600;" if hot else ""))
            right.append(price)
        w = game_row(row['g'], right, lambda _=False, r=row: self._open(hub, r), sub=why)
        w.sub_label.setStyleSheet(f"color: {P[row['role']]}; font-size: {FS['2xs']}px;")
        w.setToolTip(" · ".join(x for x in (row['g'].get('releaseDateText'), row['line'],
                                            row['why']) if x))
        return w

    def _tile(self, hub, row: dict) -> WishTile:
        return WishTile(row, lambda _=False, r=row: self._open(hub, r),
                        self._friend(hub, row['g']))

    def _counts(self, rows, d) -> str:
        sales = sum(r['kind'] == 'sale' for r in rows)
        parts = [f"{sales} on sale"] * bool(sales) + \
            [f"{len(rows) - sales} coming"] * bool(len(rows) - sales)
        radar = d.get('radar') or {}
        if self.size_ == 'full' and sales and radar.get('totalSavings'):
            parts.append(f"save ~{radar['totalSavings']:.0f} {d.get('currency') or ''}".strip())
        return " · ".join(parts)

    def fill(self, hub):
        self.clear()
        self.count.setText("")
        if not has_wishlist(hub):
            # Off Home (has_content); Customise still shows the card, so say why.
            self.body.addWidget(label(self.NEEDS, "Muted", wrap=True))
            return
        page = hub.dealspage
        d = page._data()
        if not d:
            if not self._error(page.error, page.retry):
                self.body.addWidget(label("Loading your wishlist…", "Muted"))
                page.refresh()
            return
        rows = gamedb.wishlist_rows(d)
        if not rows:
            self.body.addWidget(label("Nothing on your wishlist is on sale or coming soon.",
                                      "Muted", wrap=True))
            return
        self.count.setText(self._counts(rows, d))
        if self.size_ in self.TILES:
            n = self.TILES[self.size_]
            self.tiles = TileGrid([self._tile(hub, r) for r in rows[:n]],
                                  self.ACROSS[self.size_])
            self.body.addWidget(self.tiles)
            if len(rows) > n:
                self.body.addWidget(label(f"+{len(rows) - n} more on the Deals page", "Muted"))
            return
        n = self.ROWS.get(self.size_, 5)
        for r in rows[:n]:
            self.body.addWidget(self._row(hub, r))
        tail = None
        if len(rows) > n:
            tail = label(f"+{len(rows) - n} more on the Deals page", "Muted")

        def counted(k):                                 # the line says what is left
            tail.setText(f"+{len(rows) - n - k} more on the Deals page" if len(rows) - n - k
                         else "All on the Deals page")
        self.add_more(rows[n:], lambda r: self._row(hub, r), on_count=counted)
        if tail is not None:
            self.body.addWidget(tail)


class PresenceCard(ClickRow):
    """One game friends are in right now (Friends playing now, full size):
    the Steam header art with their avatars over its corner, the game and
    an "In your library" pill, then who and how long."""
    W = 248

    def __init__(self, entry: dict):
        super().__init__()
        self.appid = entry['appid']
        self.setFixedWidth(self.W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['1_5'], SP['1_5'], SP['1_5'], SP['2'])
        lay.setSpacing(SP['1'])
        aw = self.W - 2 * SP['1_5']
        ah = int(aw * 215 / 460)                   # Steam's header is 460 x 215
        self.art = DealArt(aw, ah, R['sm'])
        self.art.round_all = True
        self.art.set_url(entry.get('headerImage'))
        lay.addWidget(self.art)
        d = 30
        self.stack = AvatarStack(entry['people'], d, 3, ring='surface', parent=self.art)
        self.stack.move(SP['2'], ah - d - SP['2'])
        row = QHBoxLayout()
        row.setSpacing(SP['1_5'])
        self.title = plain_label(entry['title'], None)
        self.title.setStyleSheet(f"color: {P['text']}; font-size: {FS['xs']}px; "
                                 f"font-weight: 600;")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setFixedHeight(PILL_H)             # the same with or without the pill
        row.addWidget(self.title, 1)
        self.pill = _pill("In your library", 'accent') if entry.get('slug') else None
        if self.pill is not None:
            row.addWidget(self.pill)
        lay.addLayout(row)
        self.sub_label = label(who_text(entry), "Muted")
        self.sub_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.sub_label)
        for x in (self.title, self.sub_label, *([self.pill] if self.pill else [])):
            x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setToolTip("Open its page" if entry.get('slug') else
                        "Not in your library · opens its Steam page ↗")


class FriendsWidget(DashWidget):
    """Friends playing now (w-82): one card per game a Steam friend is in,
    the most friends first (full: a strip of cards, wide: rows). In the
    layout only while somebody plays (or Steam refused the key); Customise
    shows its other states: set up, looking, nobody in a game, all
    private. Presence is asked by the window (_sync_presence); this only
    reads FRIENDS.

    w-161: the option `lead` 'auto' (default) draws the digest's ladder
    (friends_ladder: Now, Play together, Friends' picks, quiet); 'now' keeps
    the card above: only games friends are in."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'friends', "Friends", G['friends'], 'aurora', None
    PICK_ROWS = 3
    WIDE_ROWS = 4
    SMALL_ROWS = 2
    PRIVATE_TIP = ("Private: their game details aren't public on Steam. “Friends only” "
                   "counts as private for apps.")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sig = None
        self._filling = False
        self.state = ''
        self.cards: list[ClickRow] = []
        self._subs: dict[int, QLabel] = {}
        self.footer: QLabel | None = None
        self.head: QLabel | None = None
        self._clock: float | None = None      # the gallery's sample time (preview_seed)

    @property
    def ladder(self) -> bool:
        return self.options.get('lead', 'auto') != 'now'

    def title_for(self, size):
        return "Friends playing now" if not self.ladder and size != 'small' else self.TITLE

    def preview_seed(self, hub):
        # The sample answer is stamped when the gallery opens: read it as of then.
        self._clock = float((hub.friends or {}).get('updated') or 0) + 5 or None

    def why(self, hub):
        if not hub.config.get('friends_enabled'):
            return ''
        n = sum(len(e['people']) for e in self._entries(hub, None))
        return f"{n} friend{'s' if n != 1 else ''} playing now" if n else ''

    @staticmethod
    def _entries(hub, limit: int | None = 0):
        """playing_now over the library; limit 0: MAX_CARDS, None: all."""
        return playing_now(getattr(hub, '_games', None) or (),
                           limit=MAX_CARDS if limit == 0 else limit)

    def has_content(self, hub):
        if self.ladder:
            return friends_ladder.has_content(self, hub)
        if not hub.config.get('friends_enabled') or not FRIENDS.steam_usable():
            return False
        if self.size_ == 'small':                # who's online: shown with any public friend
            return FRIENDS.error_kind() == 'bad-key' or bool(FRIENDS.steam_public())
        return FRIENDS.error_kind() == 'bad-key' or bool(self._entries(hub))

    def _state_of(self, hub) -> str:
        # Steam friends only (w-84): Game-db friends have no presence.
        if not hub.config.get('friends_enabled') or (
                FRIENDS.data is not None and not FRIENDS.steam_usable()):
            return 'setup'
        if FRIENDS.data is None:
            return 'loading'
        if FRIENDS.error_kind() == 'bad-key':
            return 'bad-key'
        if not FRIENDS.steam():
            return 'none'
        if not FRIENDS.steam_public():
            return 'private'
        return 'live'

    def fill(self, hub):
        if self._filling:
            return
        self._filling = True
        try:
            self._fill(hub)
        finally:
            self._filling = False

    def _fill(self, hub):
        if self.ladder:
            friends_ladder.fill(self, hub)
            return
        state = self._state_of(hub)
        if self.size_ == 'small':
            self._fill_small(hub, state)
            return
        entries = self._entries(hub, None if self.size_ == 'wide' else MAX_CARDS) \
            if state == 'live' else []
        sig = (self.size_, state, len(FRIENDS.private()),
               tuple((e['appid'], e['slug'], e['title'],
                      tuple((r['steamid'], r.get('name'), r.get('avatar'))
                            for r in e['people'])) for e in entries))
        if sig == self._sig:
            for e in entries:                       # only the minutes moved on
                sub = self._subs.get(e['appid'])
                if sub is not None:
                    sub.setText(who_text(e))
            self._set_footer()
            return
        self._sig = sig
        f = QApplication.focusWidget()
        focus_appid = next((c.appid for c in self.cards if c is f), None)
        self.clear()
        self.cards, self._subs, self.footer, self.state = [], {}, None, state
        if state == 'setup':
            self.body.addWidget(label("See what your Steam friends are playing and who owns "
                                      "your games. Nexus only reads what Steam shows; it "
                                      "shares nothing.", "Muted", wrap=True))
            b = QPushButton("Set up in Settings")
            b.clicked.connect(lambda: hub._open_settings('accounts', 'friends'))
            self.body.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
            return
        if state == 'loading':
            self.body.addWidget(label("Looking for your friends…", "Muted"))
            return
        if state == 'bad-key':
            self._error("Steam refused the key", hub._reload_friends)
            return
        if state == 'none':
            self.body.addWidget(label("No friends on this Steam account.", "Muted"))
            return
        if state == 'private':
            private = FRIENDS.private()
            self.body.addWidget(AvatarStack(private, 28, 5, ring='surface'))
            n = len(private)
            self.body.addWidget(label(
                f"None of your {n} friend{'s' if n != 1 else ''} show{'s' if n == 1 else ''} "
                "their game details on Steam, so Nexus can't see what they play.",
                "Muted", wrap=True))
            self.body.addWidget(label("A friend can change it under Steam › Edit Profile › "
                                      "Privacy Settings › Game details: Public.", "Muted",
                                      wrap=True))
            return
        if not entries:
            self.body.addWidget(label("No friends are in a game right now.", "Muted"))
            self._set_footer(new=True)
            return
        if self.size_ == 'full':
            host = QWidget()
            flow = FlowLayout(host, margin=0, spacing=SP['3'])
            for e in entries:
                card = PresenceCard(e)
                card.clicked.connect(lambda e=e: self._open(hub, e))
                flow.addWidget(card)
                self.cards.append(card)
                self._subs[e['appid']] = card.sub_label
            self.body.addWidget(host)
        else:
            def friend_row(e):
                right = [AvatarStack(e['people'], 22, 3, ring='surface')]
                if e['slug']:
                    right.append(_pill("In your library", 'accent'))
                row = game_row({'title': e['title'], 'headerImage': e['headerImage']}, right,
                               lambda e=e: self._open(hub, e), sub=who_text(e))
                row.appid = e['appid']
                row.setToolTip("Open its page" if e['slug'] else
                               "Not in your library · opens its Steam page ↗")
                self._subs[e['appid']] = row.sub_label       # its minutes move on, grown or not
                return row
            for e in entries[:self.WIDE_ROWS]:       # `cards`: the base rows (grown ones come and go)
                self.body.addWidget(friend_row(e))
                self.cards.append(self.body.itemAt(self.body.count() - 1).widget())
            self._tail_more(entries[self.WIDE_ROWS:], friend_row, "")
        self._set_footer(new=True)
        card = next((c for c in self.cards if c.appid == focus_appid), None) \
            if focus_appid is not None else None
        if card is not None:
            QTimer.singleShot(0, lambda c=card: alive(c) and focus_and_reveal(c))

    def _fill_small(self, hub, state: str):
        """Small (w-91): who's online as an avatar stack, "3 online · 2 in a
        game", and the first two in a game as rows (an owned game opens its
        page, another its Steam page). The other states as wide and full."""
        entries = self._entries(hub, None) if state == 'live' else []
        playing = [(r, e) for e in entries for r in e['people']]
        online = FRIENDS.online() if state == 'live' else []
        pub = FRIENDS.steam_public() if state == 'live' else []
        first = [r for r, _e in playing] + [r for r in online
                                           if all(r is not p for p, _e in playing)]
        stack = first + [r for r in pub if all(r is not o for o in first)]
        err = FRIENDS.error_kind()
        err = err if err in ('offline', 'rate-limited', 'private-list') else None
        fresh = FRIENDS.fresh()
        t = _ts((FRIENDS.data or {}).get('updated'))
        sig = ('small', state, err, fresh, len(FRIENDS.private()),
               tuple((r.get('steamid'), r.get('name'), r.get('avatar')) for r in stack),
               tuple(r.get('steamid') for r in online),
               tuple((r.get('steamid'), e['appid'], e['slug'], e['title']) for r, e in playing),
               datetime.fromtimestamp(t).strftime('%H:%M') if err and t else None)
        if sig == self._sig:
            return                              # nothing new: keep the rows (and pad focus)
        self._sig = sig
        f = QApplication.focusWidget()
        focus_sid = next((getattr(c, 'steamid', None) for c in self.cards if c is f), None)
        self.clear()
        self.cards, self._subs, self.footer, self.state = [], {}, None, state
        if state == 'setup':
            self.body.addWidget(label("See what your Steam friends play.", "Muted", wrap=True))
            b = QPushButton("Set up in Settings")
            b.clicked.connect(lambda: hub._open_settings('accounts', 'friends'))
            self.body.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
            return
        if state == 'loading':
            self.body.addWidget(label("Looking for your friends…", "Muted"))
            return
        if state == 'bad-key':
            self._error("Steam refused the key", hub._reload_friends)
            return
        if state == 'none':
            self.body.addWidget(label("No friends on this Steam account.", "Muted", wrap=True))
            return
        d = scaled(PERSON_H)
        if state == 'private':
            private = FRIENDS.private()
            n = len(private)
            self.body.addWidget(AvatarStack(private, d, 5, dim=True, ring='surface'))
            self.body.addWidget(label(
                f"All {n} friends keep their game details private." if n != 1 else
                "Your friend keeps their game details private.", "Muted", wrap=True))
            return
        live = bool(online) and fresh and not err
        stack_w = AvatarStack(stack, d, 5, dim=not live, ring='surface')
        if FRIENDS.private():
            stack_w.setToolTip(self.footer_text())
        self.body.addWidget(stack_w)
        if err:
            head = "Steam isn't answering"
        elif not fresh:
            head = "Checking who's online…"
        elif not online:
            head = "No friends online"
        else:
            n = len({r.get('steamid') for r, _e in playing})
            head = f"{len(online)} online" + (f" · {n} in a game" if n else '')
        self.body.addWidget(label(head, "StatValue"))
        if err:
            if t is not None:
                self.body.addWidget(label(
                    f"As of {datetime.fromtimestamp(t).strftime('%H:%M')}", "Muted"))
            return
        def person_row(re_):
            r, e = re_
            row = ClickRow()
            row.steamid, row.appid = r.get('steamid'), e['appid']
            row.clicked.connect(lambda e=e: self._open(hub, e))
            row.setToolTip("Open its page" if e['slug'] else
                           "Not in your library · opens its Steam page ↗")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(SP['1'], SP['1'], SP['1'], SP['1'])
            lay.setSpacing(SP['2'])
            lay.addWidget(Avatar(r, scaled(GLYPH_H), live=True), 0,
                          Qt.AlignmentFlag.AlignVCenter)
            text = ElideLabel(f"{r.get('name') or ''} in {e['title']}", "DashSub")
            text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(text, 1)
            return row
        for re_ in playing[:self.SMALL_ROWS] if live else ():
            self.body.addWidget(person_row(re_))
            self.cards.append(self.body.itemAt(self.body.count() - 1).widget())
        if live:
            self._tail_more(playing[self.SMALL_ROWS:], person_row, " in a game")
        row = next((c for c in self.cards if c.steamid == focus_sid), None) \
            if focus_sid is not None else None
        if row is not None:
            QTimer.singleShot(0, lambda c=row: alive(c) and focus_and_reveal(c))

    def _tail_more(self, rest: list, build, suffix: str):
        """The rows past the base ones: shown as far as the card is tall
        enough (w-155), and a "+N more" line that says how many are left
        (the line stays, so the card's natural height never depends on it)."""
        if not rest:
            return
        line = label("", "Muted")

        def counted(k):
            line.setText(f"+{len(rest) - k} more{suffix}" if len(rest) - k
                         else "That's everyone")
        counted(0)
        self.add_more(rest, build, on_count=counted)
        self.body.addWidget(line)

    def footer_text(self) -> str:
        """'3 friends are private on Steam · updated 1 min ago'; 'as of
        14:02' when Steam isn't answering (the cards are its last word)."""
        n = len(FRIENDS.private())
        parts = [f"{n} friend{'s are' if n != 1 else ' is'} private on Steam"] if n else []
        t = _ts((FRIENDS.data or {}).get('updated'))
        if t is not None:
            if FRIENDS.error_kind() in ('offline', 'rate-limited', 'private-list'):
                parts.append(f"as of {datetime.fromtimestamp(t).strftime('%H:%M')}")
            else:
                parts.append(f"updated {fmt_ago(t)}")
        text = " · ".join(parts)
        return text[:1].upper() + text[1:]

    def _set_footer(self, new: bool = False):
        if new:
            self.footer = label("", "Muted")
            self.footer.setToolTip(self.PRIVATE_TIP)
            self.body.addWidget(self.footer)
        if self.footer is not None:
            self.footer.setText(self.footer_text())

    @staticmethod
    def _open(hub, entry: dict):
        """A game you own: its page. One you don't: its Steam store page."""
        if entry.get('slug'):
            hub._reveal_game(entry['slug'])
        else:
            open_url(storeinfo.STORE_PAGE.format(appid=entry['appid']))


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .deals import _pill, DealArt, FlexArt  # noqa: E402
from . import friends_ladder  # noqa: E402
from .friends import (_and, _ts, Avatar, AvatarStack, FRIENDS, MAX_CARDS,  # noqa: E402
    playing_now, who_text)  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .newspage import news_style, NewsArt, your_games_first  # noqa: E402
from .widgets import FlowLayout, label, plain_label  # noqa: E402
