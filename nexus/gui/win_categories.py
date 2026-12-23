"""The Library's category pages, page tabs, filters, smart rows and the shelves
you make, on the window (nexus/categories.py, nexus/smart.py)."""

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QMenu

from nexus import categories, facts, smart
from nexus.facts import NEXUS_GENRES

from .common import alive
from .theme import EVENT, G


# The status filter's "Play together…" entry (w-83): picking it opens the
# picker and the filter stays where it was.
PICK_FRIENDS = '__play_together__'


class CategoriesMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    # ---- category pages (w-98, nexus/categories.py, gui/category.py) ----
    def _category_open(self) -> bool:
        """A category page is the Library's view now."""
        return getattr(self, '_cat_key', None) is not None

    def open_category(self, key, sort: str | None = None, _history: bool = True) -> bool:
        """Show a category's page in the Library (See all, a row title, a
        game page's genre chip, More like this). False, and nothing
        changes, for a key that isn't a category here (a Play together key,
        a deleted collection, a removed shelf), for one with no games (but
        your shelves, and a genre while the facts index is still empty), or
        in Theatre (w-100: the caller falls back to the old filter).
        `sort` is the page's sort until one is chosen for it."""
        if self._theatre or not self._can_open(key):
            return False
        hub = key == categories.HUB
        before = self._place()
        if self.current() != self.LIBRARY:
            self.go(self.LIBRARY, _history=_history)
        elif _history and before != (self.LIBRARY, 'cat', key):
            self._push_place(before)
        if not self._category_open():
            # Browse's scroll and focus, for Back (the grid's or list's too).
            self._browse_place = KeepPlace(self.views.currentWidget()).take()
        self._cat_key = key
        self.filter_pop.close_popover(restore=False)
        self._lib_bar.hide()
        self._lib_chips.hide()
        self.letters.hide()
        self.views.setCurrentWidget(self.cathub if hub else self.catpage)
        self._refresh_category(sort)
        self._sync_cat_tabs()
        if self.input.mode in ('keyboard', 'pad'):
            QTimer.singleShot(0, self._focus_category)
        return True

    def close_category(self, _history: bool = True):
        """Back to Browse (the crumb, Escape, Back, a search), where it was."""
        if not self._category_open():
            return
        if _history:
            self._push_place(self._place())
        self._cat_key = None
        self._lib_bar.show()
        self._lib_chips.show()
        self.views.setCurrentWidget(self.view)
        self.apply_filter()                     # the tabs follow (_sync_cat_tabs)
        place, self._browse_place = self._browse_place, None
        if place is not None:
            place.put_back()

    def _hub_open(self) -> bool:
        """All categories is the Library's view now."""
        return getattr(self, '_cat_key', None) == categories.HUB

    def _open_hub(self, group: str = ''):
        """Browse's All categories, or a kicker's All genres (`group`: the
        hub scrolls there)."""
        if self.open_category(categories.HUB) and group:
            self.cathub.jump_to(group)

    def _can_open(self, key) -> bool:
        """A page opens on a category with games, a shelf of yours (even
        empty), or a Nexus genre before the facts index has any game. The
        hub opens when there is a category to show."""
        if key == categories.HUB:
            return categories.any_category(self._category_pool(), self._smart_facts(),
                                           self._prefs_view(), has('proton'),
                                           FRIENDS.public_ids())
        if not categories.is_key(key):
            return False
        if self._category_for(key, keep_empty=False) is not None:
            return True
        if key in self.prefs.category_pins and self._category_for(key) is not None:
            return True                         # a pinned tab: its page says it is empty
        return categories.kind_of(key) == 'genre' and key[len('genre:'):] in NEXUS_GENRES \
            and not self._smart_facts()

    def _studio_page_ok(self, key: str) -> bool:
        """A game page's studio chip shows: the studio has a page here (not
        in Theatre). Counted from _studio_counts, not a scan per chip."""
        if self._theatre or categories.kind_of(key) not in categories.STUDIO_KINDS:
            return False
        return self._studio_counts().get(key, 0) >= categories.STUDIO_MIN

    def _studio_page_counts(self) -> dict | None:
        """The Studio tile's numbers: {studio key: games}; none in Theatre."""
        return None if self._theatre else self._studio_counts()

    def _studio_counts(self) -> dict:
        """{studio key: games in the pool}, both roles, from one
        categories.studio_counts pass; made again only when the pool or
        the facts index changed."""
        pool, facts_ = self._category_pool(), self._smart_facts()
        sig = (id(facts_), self._facts_stamp, tuple(g.get('slug') for g in pool))
        cached = getattr(self, '_studio_count_cache', None)
        if cached is None or cached[0] != sig:
            cached = (sig, categories.studio_counts(pool, facts_))
            self._studio_count_cache = cached
        return cached[1]

    def _focus_category(self):
        """Keys or pad: the page's first tile (the hub's: the one opened
        last, or its jump's group), once laid out, unless something opened
        over it meanwhile (a palette, a modal, a sheet)."""
        if self._category_open() and self.current() == self.LIBRARY \
                and self.nav_scope() is self and not self.palette.isVisible():
            t = self._first_tile()
            if t is not None:
                focus_and_reveal(t)

    def _category_for(self, key, keep_empty: bool = True):
        return categories.category(key, self._category_pool(), self._smart_facts(),
                                   self._prefs_view(), linux=has('proton'),
                                   friends=FRIENDS.public_ids(), keep_empty=keep_empty)

    def _refresh_category(self, sort: str | None = None):
        """Fill the page from the library as it is now; a category that is
        gone (its collection deleted, its shelf removed) closes it. The hub
        shows every category of the pool, hidden rows too."""
        if self._hub_open():
            groups = self._hub_groups()
            if not groups:
                self.close_category(_history=False)
                return
            self.cathub.set_groups(groups)
            self._shown_games = []          # no game tiles here: Ctrl+D, ranges, Surprise
            return
        cat = self._category_for(self._cat_key)
        if cat is None:
            self.close_category(_history=False)
            return
        pool, facts, linux = self._category_pool(), self._smart_facts(), has('proton')
        if cat.kind in categories.STUDIO_KINDS:
            # A studio's page (w-114): its numbers and the other studios
            # you play; no cuts, More like this or studios strip.
            self.catpage.set_category(cat, categories.stats(cat, facts), categories.lead(cat),
                                      empty=self._category_empty(cat), facts=facts,
                                      studio=categories.studio_facts(cat, pool, facts),
                                      others=categories.other_studios(cat, pool, facts))
            self._after_category_fill(cat)
            return
        friends = FRIENDS.public_ids()
        groups = categories.categories(pool, facts, self._prefs_view(), linux, friends)
        cuts = categories.cuts(cat, facts, linux)
        cut_games = {c.key: smart.games_for(c.key, list(cat.games), facts, linux=linux)
                     for c in cuts}
        self.catpage.set_category(cat, categories.stats(cat, facts), categories.lead(cat),
                                  cuts, cut_games,
                                  categories.related(cat, [g for g in groups if g.key != 'studios']),
                                  self._category_empty(cat), default_sort=sort, facts=facts,
                                  studios=categories.studios_for(cat, groups))
        self._after_category_fill(cat)

    def _after_category_fill(self, cat):
        self.catpage.set_pin_state(self._pin_state(cat.key))
        self.catpage.set_jobs(self.jobs)
        self.catpage.mark_selected(set(self.selected))
        self._shown_games = self.catpage.shown_games()

    # ---- pinned categories (w-100) ----
    def _pinned_cats(self) -> list:
        """The pinned categories (categories.pinned, as Theatre's): one with
        no games keeps its tab; one that is no category here is left out
        and takes no place towards the 6."""
        return categories.pinned(self.prefs.category_pins, self._category_pool(),
                                 self._smart_facts(), self._prefs_view(), has('proton'),
                                 FRIENDS.public_ids())

    def _live_pins(self) -> set:
        return {c.key for c in self._pinned_cats()}

    def _pin_state(self, key: str) -> str:
        return categories.pin_state(self.prefs.category_pins, key, self._live_pins())

    def _toggle_pin(self, key: str):
        """Pin / Pinned on a page (desktop or Theatre): the category's tab
        comes or goes (nothing when 6 live ones are pinned already)."""
        pins = categories.toggle_pin(self.prefs.category_pins, key, self._live_pins())
        if pins == self.prefs.category_pins:
            return
        self.prefs.category_pins = pins
        self.prefs.save()
        if self._category_open() and not self._hub_open():
            self.catpage.set_pin_state(self._pin_state(self._cat_key))
        self._sync_cat_tabs()
        theatre = getattr(self, 'theatre', None)
        if theatre is not None:
            theatre.pins_changed()

    def _sync_cat_tabs(self):
        """The strip: Browse · All games │ the pins · All categories (w-116:
        always there, All games is a fixed tab); its current tab is the
        place the Library shows (none on a page that isn't pinned)."""
        cats = self._pinned_cats() if self.prefs.category_pins else []
        if self._category_open():
            key = self._cat_key
        else:
            key = BROWSE_TAB if self._view == 'home' else GAMES_TAB
        tabs = [(BROWSE_TAB, "Browse"), (GAMES_TAB, "All games")] \
            + [(c.key, c.title) for c in cats] + [(categories.HUB, "All categories")]
        self.cat_tabs.set_tabs(tabs, key, divider_after=GAMES_TAB)
        self.cat_tabs.wanted = True
        self.topbar.show_page_tabs(self.current())

    def _cat_tab_picked(self, key: str):
        if key in (BROWSE_TAB, GAMES_TAB):
            self.close_category()
            view = 'home' if key == BROWSE_TAB else self._grid_view
            if view != self._view:
                self.set_view(view)
        elif key == categories.HUB:
            self._open_hub()
        elif not self.open_category(key):
            self._sync_cat_tabs()               # it couldn't open: the tab goes back

    # ---- the header's Filter and ⋮ (w-117) ----
    OWN_WORDS = {'installed': "Installed", 'owned': "Not installed", 'all': "Everything"}

    def _filter_parts(self) -> tuple[str, str, str]:
        """(shown, store or collection, status) in words; the defaults are
        "Installed", "every store" and ''."""
        own = self.prefs.owned_view if self.prefs.show_owned else 'installed'
        chip = getattr(self, '_chip', 'all')
        if chip == 'all' or chip not in self.chips:
            where = "every store"
        elif chip.startswith('col:'):
            where = chip[len('col:'):]
        else:
            where = self.chips[chip].text().replace('★', '').strip()
        status = self.filter.currentData()
        what = self.filter.currentText() if status not in (None, 'all') else ''
        return self.OWN_WORDS.get(own, "Installed"), where, what

    def _sync_filter_text(self):
        """The soft tag says the whole filter; the button only what is
        changed from the defaults ("Filter" when nothing is)."""
        own, where, what = self._filter_parts()
        self.filter_tag.setText(amp(" · ".join(p for p in (own, where, what) if p)))
        changed = [p for p, d in ((own, "Installed"), (where, "every store"), (what, ''))
                   if p != d]
        text = " · ".join(changed) if changed else "Filter"
        short = text if len(text) <= 32 else text[:31].rstrip() + "…"
        self.btn_filter.setText(amp(short))
        self.btn_filter.setToolTip("Filter: " + " · ".join(p for p in (own, where, what) if p)
                                   + "  (View on a controller)")
        self.btn_filter.setProperty('active', bool(changed))
        self.btn_filter.style().unpolish(self.btn_filter)
        self.btn_filter.style().polish(self.btn_filter)

    def _toggle_filter(self):
        if self._category_open() or self.current() != self.LIBRARY:
            return
        self.filter_pop.toggle(self.btn_filter)
        self._update_hints()

    def _filter_closed(self):
        self._update_hints()

    def _reset_filters(self):
        """The popover's "Show everything again": Any status, All, Installed."""
        if self.filter.currentData() != 'all':
            self.filter.setCurrentIndex(0)
        if self.prefs.show_owned and self.prefs.owned_view != 'installed':
            self._set_owned_view('installed')
        if self._chip != 'all':
            self._set_chip('all')

    def _library_menu(self):
        """⋮: Pick for me, New shelf, the hidden rows, Refresh."""
        items = [("Pick for me", G['dice'], lambda: self.surprise(self._shown_games))]
        if self._view == 'home':
            head = self.home.head
            if head is not None and not head.btn_new.isHidden():
                items.append(("New shelf", G['plus'], self._new_shelf))
            n = len(self._hidden_keys())
            if n:
                items.append((f"{n} hidden…", G['eye'],
                              lambda: self._smart_hidden_menu(QPoint())))
        items.append(("Refresh", G['refresh'], self.refresh_library))
        if self.input.mode == 'pad':
            self.sheet.choose("Library", items)
            self._update_hints()
            return
        m = QMenu(self)
        for text, _glyph, fn in items:
            m.addAction(text).triggered.connect(lambda _=False, fn=fn: fn())
        b = self.btn_lib_menu
        m.exec(b.mapToGlobal(QPoint(0, b.height())))
        m.deleteLater()

    # ---- All games' A-Z strip (w-116) ----
    def _sync_letters(self, target, games):
        """Shown on the grid, outside a category page, sorted by name, with
        a game; the letters that have one are lit."""
        on = (target is self.library and not self._category_open() and bool(games)
              and self.sort.currentData() == 'name')
        if on:
            names = [g.get('display_name') or g.get('slug') or '' for g in games]
            self._letter_at = {ch: games[i]['slug']
                               for ch, i in first_by_letter(names).items()}
            self.letters.set_lit(self._letter_at)
        self.letters.setVisible(on)

    def _letter_jump(self, ch: str):
        """A letter: focus its first game (tile_for builds a far one)."""
        slug = getattr(self, '_letter_at', {}).get(ch)
        if slug is None:
            return
        t = self.library.tile_for(slug)
        if t is not None:
            focus_and_reveal(t)

    def _category_empty(self, cat) -> str:
        """The page's line when it has no game."""
        if cat.kind == 'shelf':
            return "No games match these rules yet"
        if self.prefs.show_owned and self.prefs.owned_view != 'all':
            if categories.category(cat.key, self._category_pool(every=True), self._smart_facts(), self._prefs_view(),
                                   linux=has('proton'), friends=FRIENDS.public_ids()):
                return "None of them are in this view. Everything shows them all."
        if smart.needs_facts(cat.key):
            return "Games show up here as Nexus learns about them."
        return NO_GAMES

    def _category_shown(self):
        """A cut, sort or view changed on the page: what Ctrl+D and a
        Shift-click range go by."""
        if self._category_open() and not self._hub_open():
            self._shown_games = self.catpage.shown_games()

    def _open_shelf_key(self, key: str):
        """A row's See all or title (Browse, Home's smart shelves): its
        page (a store's starts on Name, as its row used to be); a smart key
        with no page (Play together, Theatre) still filters the grid."""
        sort = 'name' if categories.kind_of(key) == 'store' else None
        if not self.open_category(key, sort) and str(key).startswith(smart.KEY_PREFIXES):
            self._show_filter(key)

    def _open_from_game_page(self, key: str):
        """A game page's genre or Co-op chip: that category's page (in
        Theatre, as before, the filter)."""
        if not self.open_category(key):
            self._show_filter(key, from_page=True)

    def _play_lead(self, g: dict):
        """Continue <game>: play it, or its page when it can't start now."""
        if can_quick_play(g):
            self.on_game_action('launch', g)
        else:
            self._open_on_play(g)

    def _pick_in_category(self):
        self.surprise(self.catpage.shown_games())

    def _category_menu(self, key: str, pos: QPoint):
        """The page's ⋮: a collection's own sheet; a smart, genre or user
        shelf's actions; a studio's Hide from Browse (w-114). (Favourites
        and stores have none.)"""
        kind = categories.kind_of(key)
        if kind in categories.STUDIO_KINDS:
            self._choose(self._smart_label(key), self._studio_actions(key), "", pos)
        elif kind == 'collection':
            self._manage_collection(categories.collection_name(key))
        elif kind in ('smart', 'genre', 'shelf'):
            self._choose(self._smart_label(key), self._shelf_actions(key),
                         self._smart_tip(key), pos)

    def _library_tab_pressed(self):
        self._tab_on_page = self.current() == self.LIBRARY and self._category_open()

    def _library_tab_clicked(self):
        if getattr(self, '_tab_on_page', False) and self._category_open():
            self.close_category()
        self._tab_on_page = False

    def _category_pool(self, every: bool = False) -> list[dict]:
        """What a category page lists from: the library as the Installed /
        Not installed / Everything switch shows it (`every`: whatever it
        shows), no hidden games, one tile per game."""
        in_own = (lambda g: True) if every else self._in_own()
        return [g for g in self._games if not g.get('hidden') and not g.get('dup_of')
                and in_own(g)]

    def _hub_groups(self) -> list:
        """Every category of the pool, grouped (the hub; uncapped, hidden
        rows included)."""
        return categories.categories(self._category_pool(), self._smart_facts(),
                                     self._prefs_view(), has('proton'), FRIENDS.public_ids())

    def _palette_groups(self) -> list:
        """The hub's groups for Ctrl+K (w-189), kept until the library list,
        the facts file, the collections (names, looks or who's in them), the
        shelves, the friends or the Installed / Not installed switch change:
        at 3,000 games they take ~100 ms."""
        sig = (self._facts_stamp, self._prefs_view(), self.prefs.show_owned,
               self.prefs.owned_view, getattr(self, '_collections_stamp', 0),
               self._friend_ids())
        memo = getattr(self, '_palette_memo', None)
        if memo is None or memo[0] is not self._games or memo[1] != sig:
            memo = self._palette_memo = (self._games, sig, self._hub_groups())
        return memo[2]

    @staticmethod
    def _friend_ids():
        ids = FRIENDS.public_ids()
        return None if ids is None else frozenset(ids)

    def _prefs_view(self) -> categories.PrefsView:
        return categories.PrefsView(
            collections=tuple(self.prefs.collections),
            looks={n: dict(v) for n, v in self.prefs.collection_look.items()},
            shelves=tuple(self.prefs.user_shelves()),
            repacks=self.config.get('repacks', True) is not False, heroic=has('heroic'),
            eras=bool(EVENT['knobs'].get('era_shelf')))

    # ---- smart shelves (nexus/smart.py) ----
    def _sync_facts(self) -> bool:
        """Read the facts index again when its file changed; True if it did."""
        try:
            st = facts.index_path().stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        if stamp == self._facts_stamp:
            return False
        self._facts_stamp = stamp
        self._facts_idx = facts.read_index()
        return True

    def _smart_facts(self) -> dict:
        return self._facts_idx.get('games') or {}

    def _facts_tick(self):
        if self._loaded and self._sync_facts():
            self.apply_filter()

    def _smart_note(self, games) -> str:
        """Browse's note while the facts index is still filling (how far it
        got); nothing once it is built."""
        idx = self._facts_idx
        missing = (idx.get('missing') or {}).get('steam')
        if idx.get('built') and not missing:
            return ''
        known = self._smart_facts()
        could = [g for g in games if _game_store_id(g)]
        have = sum(1 for g in could if g['slug'] in known)
        return "More appear as Nexus learns about your games" + (
            f" · {have} of {len(could)}" if could else '')

    def _browse_groups(self, games) -> tuple[list, str, int, bool]:
        """What HomeView.set_groups needs for Browse: the groups of
        nexus/categories.py over the games it shows, capped and without the
        rows you hid (categories.browse), the head's note, how many are
        hidden, and New shelf."""
        groups = categories.categories(games, self._smart_facts(), self._prefs_view(),
                                       has('proton'), FRIENDS.public_ids())
        return (categories.browse(groups, self.prefs.smart_hidden), self._smart_note(games),
                len(self._hidden_keys()), True)

    def _hidden_keys(self) -> list[str]:
        """What Browse's "N hidden" brings back: hidden rows that can still
        be a category here (a shelf of yours while not removed, a collection
        that still exists, no Linux rule without Proton), then the shelves
        you removed."""
        live = {smart.USER + s['id'] for s in self.prefs.user_shelves()}
        hid = [k for k in self.prefs.smart_hidden
               if (k in live if smart.is_user(k) else self._any_category(k) is not None)]
        return hid + [smart.USER + s['id'] for s in self.prefs.smart_shelves if s['removed']]

    def _smart_games(self, key: str, games: list[dict]) -> list[dict]:
        """The games under any smart key, yours included."""
        if smart.is_user(key):
            shelf = smart.find_user(self.prefs.smart_shelves, key)
            return smart.user_games(shelf, games, self._smart_facts(),
                                    friends=FRIENDS.public_ids()) if shelf else []
        return smart.games_for(key, games, self._smart_facts(), linux=has('proton'),
                               friends=FRIENDS.public_ids())

    def _any_category(self, key):
        """`key` as a category with no games (its title and tip), or None
        when it can't be one here."""
        if smart.is_user(key):
            return None
        if categories.kind_of(key) in categories.STUDIO_KINDS:
            return self._category_for(key)      # its title is the name its games credit
        return categories.category(key, [], {}, self._prefs_view(), linux=has('proton'),
                                   keep_empty=True)

    def _smart_label(self, key: str) -> str:
        together = smart.parse_friends_key(key)
        if together is not None:                      # w-83: 'Play together: Ana and Ben'
            return "Play together: " + smart.people_text(together[0], FRIENDS.names())
        shelf = smart.find_user(self.prefs.smart_shelves, key)
        if shelf:
            return smart.title_of(shelf)
        cat = self._any_category(key)
        return cat.title if cat is not None else smart.label(key)

    def _smart_tip(self, key: str) -> str:
        together = smart.parse_friends_key(key)
        if together is not None:
            ids, multi = together
            return smart.describe_rule({'field': 'friends', 'op': 'all_multi' if multi else 'all',
                                        'value': ids}, FRIENDS.names())
        shelf = smart.find_user(self.prefs.smart_shelves, key)
        if shelf:
            return smart.describe(shelf, names=FRIENDS.names())
        cat = self._any_category(key)
        return cat.tip if cat is not None else smart.tip(key)

    def _rebuild_smart_filter(self, want: str | None = None):
        """The status filter's Smart group: a separator, a "Smart" header,
        then every rule that matches a game and the top genres (hidden
        shelves too). A key in use that isn't among them (a genre chosen on
        a game page) gets a temporary entry. Rebuilt only when that list
        changes, without touching the current choice (or choosing `want`)."""
        cur = want or self.filter.currentData()
        if not want and self._smart_want and self._loaded:
            cur, self._smart_want = self._smart_want, None
        pool = [g for g in self._games if not g.get('hidden') and not g.get('dup_of')]
        keys = [smart.USER + s['id'] for s in self.prefs.user_shelves()] + \
            smart.filter_keys(pool, self._smart_facts(), linux=has('proton'))
        if self._smart_temp and self._smart_temp != cur:
            self._smart_temp = None
        if cur and cur.startswith(('smart:', 'genre:', smart.FRIENDS_KEY)) and cur not in keys:
            self._smart_temp = cur
        if self._smart_temp:
            keys.append(self._smart_temp)
        # "Play together…" (w-83): only with a public friend to pick.
        pick = bool(FRIENDS.public_ids())                # Steam friends (w-84)
        sig = (tuple((k, self._smart_label(k)) for k in keys), cur, pick)
        if sig == self._smart_sig:
            return
        self._smart_sig = sig
        box = self.filter
        box.blockSignals(True)
        while box.count() > self._smart_from:
            box.removeItem(box.count() - 1)
        if keys or pick:
            box.insertSeparator(box.count())
            box.addItem("Smart")
            box.model().item(box.count() - 1).setEnabled(False)
            for key in keys:
                box.addItem(f"  {self._smart_label(key)}", key)
                box.setItemData(box.count() - 1, self._smart_tip(key),
                                Qt.ItemDataRole.ToolTipRole)
            if pick:
                box.addItem("  Play together…", PICK_FRIENDS)
                box.setItemData(box.count() - 1, "Pick friends to see the games you all own",
                                Qt.ItemDataRole.ToolTipRole)
        i = box.findData(cur)
        box.setCurrentIndex(i if i >= 0 else 0)
        box.blockSignals(False)
        self.btn_clear_filter.setVisible(box.currentData() != 'all')

    def _show_filter(self, key: str, from_page: bool = False):
        """Show the Library filtered by a smart key: a smart shelf's "See
        all", or a game page's genre / Co-op chip (`from_page`, which also
        drops the source chip so the whole library is searched). The grid
        shows because a filter is on; ✕ or "Any status" goes back."""
        if not isinstance(key, str) or not key.startswith(smart.KEY_PREFIXES):
            return
        if self.current() != self.LIBRARY:
            self.go(self.LIBRARY)
        if self._category_open():
            self.close_category()                     # the plain grid, filtered
        self.search.clear()
        if from_page and self._chip != 'all':
            self._chip = 'all'
            for k, c in self.chips.items():
                c.setChecked(k == 'all')
            self._store_chips()
        self._smart_want = None
        if self.filter.findData(key) < 0:
            self._rebuild_smart_filter(want=key)      # a temporary entry, chosen
        i = self.filter.findData(key)
        if i >= 0 and i != self.filter.currentIndex():
            self.filter.setCurrentIndex(i)            # apply_filter and save
        else:
            self._save_library_state()
            self.apply_filter()

    def _clear_filter(self):
        """✕ next to the filter: back to "Any status" (Shelves come back in
        the Shelves view)."""
        self._smart_want = None
        self.filter.setCurrentIndex(0)

    # ---- Play together (w-83, friends.PlayTogetherForm) ----
    def _filter_changed(self, *_):
        """The status filter moved. "Play together…" is an action, not a
        filter: the combo goes back to what it showed (quietly) and the
        picker opens once the popup has closed."""
        if self.filter.currentData() == PICK_FRIENDS:
            box = self.filter
            i = box.findData(self._filter_last)
            box.blockSignals(True)
            box.setCurrentIndex(i if i >= 0 else 0)
            box.blockSignals(False)
            QTimer.singleShot(0, self._play_together)
            return
        self._filter_last = self.filter.currentData() or 'all'
        self.apply_filter()

    def _edit_current_filter(self):
        """The pencil by the filter: your shelf's rules, or Play together
        on the friends it is showing."""
        status = str(self.filter.currentData() or '')
        if smart.is_user(status):
            self._edit_shelf(status[len(smart.USER):])
        elif status.startswith(smart.FRIENDS_KEY):
            self._play_together(status)

    def _play_together(self, key: str | None = None, theatre: bool = False):
        """The Play together modal: pick friends, see how many games you all
        own. Show N games sets the filter `friends:<ids>[:multi]` (Theatre:
        its Library's Show); Save as shelf (desktop only) makes a shelf with
        a "Friends own (all of)" rule. `key` starts it on those friends."""
        if not alive(self) or not FRIENDS.public_ids():
            return
        parsed = smart.parse_friends_key(key) if key else None
        picked, multi = parsed if parsed else ([], True)
        m = self._modal()
        if theatre:
            pool = list(self.theatre.everything)          # what its Library shows for it
        else:
            in_own = self._in_own()
            pool = [g for g in self._shelf_pool() if in_own(g)]
        note = ("Not installed ones are in it too. " if any(not is_installed(g) for g in pool)
                else '') + "Games Nexus can't match to Steam can't be compared."
        steam = [r for r in FRIENDS.friends() if source_of(r) == 'steam']   # w-84
        form = PlayTogetherForm(steam, pool, self._smart_facts(), picked, multi,
                                note=note, scale=m.scale)
        self.open_modal(
            "Play together", form, form.primary_text,
            lambda: self._show_together(form.key(), theatre),
            glyph=G['friends'], sub="Pick friends to see the games you all own.", width=600,
            can_submit=form.can_show, focus=form.first_row(),
            extra=None if theatre else ("Save as shelf", G['sparkles'],
                                        lambda: self._save_together(form.shelf_draft())),
            extra_danger=False)
        m.btn_extra.setEnabled(bool(form.chosen()))
        # The form dies with the modal's body, first: bound methods on the
        # modal (and the hints), nothing that holds the form.
        form.primary.connect(m.set_primary)
        form.picked.connect(m.btn_extra.setEnabled)
        form.touched.connect(m.touched)
        form.relayout.connect(m.relayout)
        form.changed.connect(self._update_hints)

    def _show_together(self, key: str, theatre: bool = False):
        if not key:
            return
        if theatre:
            self.theatre.use_show(key)
            return
        self._show_filter(key, from_page=True)        # the whole library: the count's pool

    def _save_together(self, draft: dict):
        """Save as shelf: a shelf of yours with one friends rule."""
        if not draft['rules'][0]['value']:
            return
        if len(self.prefs.smart_shelves) >= smart.MAX_USER_SHELVES:
            self.toast(f"That's {smart.MAX_USER_SHELVES} shelves, the most Nexus keeps. "
                       "Remove one first.", 'warn', None, 5000)
            return
        self._save_shelf(draft, new=True)

    def _smart_menu(self, key: str, pos: QPoint):
        """A row's ⋮: See all, Save as collection, Hide this shelf; a shelf
        you built also has Edit and Remove; Favourites, a collection or a
        store only See all and Hide. The desktop menu, or the ActionSheet
        when a pad is driving."""
        name = self._smart_label(key)
        if categories.kind_of(key) in ('fav', 'collection', 'store', 'era'):
            acts = [("Hide this row", G['eye_off'], lambda: self._hide_smart(key))]
        else:
            acts = self._shelf_actions(key)
        items = [("See all", G['grid'], lambda: self._open_shelf_key(key)), *acts]
        self._choose(name, items, self._smart_tip(key), pos)

    def _shelf_actions(self, key: str) -> list[tuple]:
        """A smart or genre shelf's actions (and a shelf you built: Edit,
        Remove), for its ⋮ on a row and on its page."""
        items = [("Save as collection", G['collection'], lambda: self._save_smart(key)),
                 ("Hide this shelf", G['eye_off'], lambda: self._hide_smart(key))]
        if smart.is_user(key):
            sid = key[len(smart.USER):]
            items[0:0] = [("Edit shelf", G['pencil'], lambda: self._edit_shelf(sid))]
            items.append(("Remove shelf", G['trash'], lambda: self._remove_shelf(sid)))
        return items

    def _studio_actions(self, key: str) -> list[tuple]:
        """A studio page's ⋮ (w-114): only Hide from Browse."""
        return [("Hide from Browse", G['eye_off'], lambda: self._hide_smart(key))]

    def _choose(self, name: str, items: list[tuple], sub: str, pos: QPoint):
        """Items as the desktop menu, or the ActionSheet when a pad is driving."""
        if self.input.mode == 'pad':
            self.sheet.choose(name, items, sub=sub)
            self._update_hints()
            return
        m = QMenu(self)
        for text, _glyph, fn in items:
            m.addAction(amp(text)).triggered.connect(lambda _=False, fn=fn: fn())
        m.exec(pos if not pos.isNull() else QCursor.pos())
        m.deleteLater()

    def _smart_hidden_menu(self, pos: QPoint):
        """Browse's "N hidden": bring a hidden row or a removed shelf back."""
        removed = {smart.USER + s['id'] for s in self.prefs.smart_shelves if s['removed']}
        items = [(f"Bring back “{self._smart_label(k)}”", G['reset'],
                  lambda k=k: self._restore_shelf(k[len(smart.USER):])) if k in removed else
                 (f"Show “{self._smart_label(k)}” again", G['eye'],
                  lambda k=k: self._unhide_smart(k)) for k in self._hidden_keys()]
        if not items:
            return
        if self.input.mode == 'pad':
            self.sheet.choose("Hidden shelves", items)
            self._update_hints()
            return
        m = QMenu(self)
        for text, _glyph, fn in items:
            m.addAction(amp(text)).triggered.connect(lambda _=False, fn=fn: fn())
        m.exec(pos if not pos.isNull() else QCursor.pos())
        m.deleteLater()

    def _smart_pool(self) -> list[dict]:
        """The games the Shelves view makes its smart shelves from."""
        return [g for g in self._games if not g.get('hidden') and is_installed(g)
                and not g.get('dup_of')]

    def _save_smart(self, key: str):
        """"Save as collection": an ordinary collection named after the
        shelf, holding today's games (added to it if it exists)."""
        games = self._smart_games(key, self._smart_pool())
        cname = self.prefs.add_collection(self._smart_label(key))
        if not cname or not games:
            return
        slugs = self.prefs.collections[cname]
        added = [g['slug'] for g in games if g['slug'] not in slugs]
        slugs.extend(added)
        self.prefs.save()
        self._collections_changed()
        self.toast(f"Saved {len(games)} game{'s' if len(games) != 1 else ''} to the "
                   f"collection “{cname}”.", 'success', None, 4000)

    def _hide_smart(self, key: str):
        if key not in self.prefs.smart_hidden:
            self.prefs.smart_hidden.append(key)
            self.prefs.save()
        self.apply_filter()
        self.dash_update('smart')
        self.toast(f"Hid “{self._smart_label(key)}”.", 'info',
                   ("Undo", lambda: self._unhide_smart(key)), 6000)

    def _unhide_smart(self, key: str):
        if key in self.prefs.smart_hidden:
            self.prefs.smart_hidden.remove(key)
            self.prefs.save()
        self.apply_filter()

    # ---- shelves you build (w-51, gui/shelfedit.py) ----
    def _shelf_pool(self) -> list[dict]:
        """What the builder offers fields and values from: the library."""
        return [g for g in self._games if not g.get('hidden') and not g.get('dup_of')]

    def _new_shelf(self):
        """New shelf (the divider's button): the shelf modal on a blank
        draft. Nothing is made until Create shelf."""
        if len(self.prefs.smart_shelves) >= smart.MAX_USER_SHELVES:
            self.toast(f"That's {smart.MAX_USER_SHELVES} shelves, the most Nexus keeps. "
                       "Edit one instead.", 'warn', None, 5000)
            return
        fields = self._shelf_fields()
        self._shelf_modal(smart.from_template(smart.BLANK, fields), fields, new=True)

    def _edit_shelf(self, sid: str):
        """Edit shelf (the pencil by the filter, the ⋮ menu): the shelf
        modal on a copy; Save writes it, Remove shelf sits in the footer."""
        shelf = self.prefs.find_shelf(sid)
        if shelf is None or shelf['removed']:
            return
        self._shelf_modal(shelf, self._shelf_fields(), new=False)

    def _shelf_fields(self) -> list[str]:
        return smart.fields_offered(self._shelf_pool(), self._smart_facts(),
                                    linux=has('proton'))

    def _shelf_modal(self, shelf: dict, fields: list[str], new: bool):
        m = self._modal()
        in_own = self._in_own()
        pool = self._shelf_pool()
        form = ShelfForm(shelf, pool, [g for g in pool if in_own(g)], self._smart_facts(),
                         fields, new=new, scale=m.scale, friends=FRIENDS.public_ids(),
                         names=FRIENDS.names())
        sid = shelf.get('id')
        self.open_modal(
            "New shelf" if new else "Edit shelf", form,
            "Create shelf" if new else "Save",
            lambda: self._save_shelf(form.draft(), new),
            glyph=G['sparkles'] if new else G['pencil'],
            sub="Fills itself with the games that match your rules.", width=600,
            extra=None if new else ("Remove shelf", G['trash'],
                                    lambda: self._remove_shelf(sid)))
        # The form dies with the modal's body, first: bound methods on the
        # modal, nothing on the window.
        form.touched.connect(m.touched)
        form.relayout.connect(m.relayout)

    def _save_shelf(self, draft: dict, new: bool):
        """Save from the shelf modal: one write to library.json, then the
        Library, the filter menu and Home follow."""
        shelf = self.prefs.add_shelf(draft) if new else self.prefs.update_shelf(draft)
        if shelf is None:
            return
        key = smart.USER + shelf['id']
        self._smart_sig = None
        self.apply_filter()
        self.dash_update('smart')
        # Its row on Browse, scrolled into sight (the focus goes there too).
        row = self.home.row_for(key)
        if row is not None and self.current() == self.LIBRARY \
                and self.views.currentWidget() is self.home:
            QTimer.singleShot(0, lambda: alive(row) and focus_and_reveal(row.first_stop()))
        elif new:
            self.toast(f"Made the shelf “{smart.title_of(shelf)}”.", 'success',
                       ("Show", lambda: self.open_category(key)), 4000)

    def _remove_shelf(self, sid: str):
        """Remove: off the Library, the filter menu and Home; kept in
        library.json, so Undo (or "N hidden") brings it back."""
        shelf = self.prefs.find_shelf(sid)
        if shelf is None:
            return
        self.prefs.set_shelf_removed(sid, True)
        if self.filter.currentData() == smart.USER + sid:
            self._clear_filter()
        self.apply_filter()
        self.dash_update('smart')
        self.toast(f"Removed “{smart.title_of(shelf)}”. Your games stay.", 'info',
                   ("Undo", lambda: self._restore_shelf(sid)), 6000)

    def _restore_shelf(self, sid: str):
        self.prefs.set_shelf_removed(sid, False)
        self.apply_filter()
        self.dash_update('smart')


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from ..features import has  # noqa: E402
from .category import BROWSE_TAB, GAMES_TAB, NO_GAMES  # noqa: E402
from .dashboard import _game_store_id  # noqa: E402
from .friends import FRIENDS, PlayTogetherForm, source_of  # noqa: E402
from .gameinfo import can_quick_play, is_installed  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .letters import first_by_letter  # noqa: E402
from .library import KeepPlace  # noqa: E402
from .shelfedit import ShelfForm  # noqa: E402
from .widgets import amp  # noqa: E402
