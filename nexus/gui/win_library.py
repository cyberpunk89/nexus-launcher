"""The library side of the window: building the page, the views, search and
sort, selection, and loading the library from the CLI. Collections, friends and
category pages are mixins of their own (win_collections, win_friends,
win_categories)."""

import json
import random
import time

from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QPushButton, QSlider, QStackedWidget,
    QVBoxLayout, QWidget)

from nexus import categories, facts, net, paths as NX, smart
from nexus.picks import featured_games, surprise_pick, vibe_pools

from .common import alive, COLLECTION_NAMES
from .deal_model import taste as deal_taste
from .theme import G, SP


# Chips for the stores in nexus/sources: hidden until the library has a
# game from one.
STORE_CHIPS = ('epic', 'gog')


class LibraryMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    def _search_typed(self, text):
        if text and self._category_open():
            self.close_category()                 # a search is over the whole library
        if text and self.current() != self.LIBRARY:
            self.go(self.LIBRARY)
            self.search.setFocus()
        self._search_timer.start()

    def _wire_view(self, v):
        v.clicked.connect(self._tile_clicked)
        v.play.connect(lambda g: self.on_game_action('launch', g))
        v.menu.connect(self._show_menu)
        v.pending_clicked.connect(self._open_job)
        v.activated.connect(self._tile_activated)
        v.double.connect(self._tile_double)
        if isinstance(v, HomeView):                 # category rows: Library and Home
            v.show_filter.connect(self._open_shelf_key)
            v.shelf_menu.connect(self._smart_menu)
            v.hidden_menu.connect(self._smart_hidden_menu)
            v.new_shelf.connect(self._new_shelf)
            v.open_hub.connect(self._open_hub)

    def _see_all(self, chip, sort):
        """A source row's "See all" (Library Shelves, Home): that store's
        category page; All and Not installed keep the plain grid."""
        key = categories.from_chip(chip)
        if key is not None and self.open_category(key, sort):
            return
        if self._category_open():
            self.close_category()
        self.go(self.LIBRARY)
        self.search.clear()
        self.filter.setCurrentIndex(0)
        i = self.sort.findData(sort)
        if i >= 0:
            self.sort.setCurrentIndex(i)
        if self._view == 'home':
            self.set_view('grid', save=False)
        own = 'owned' if chip == 'owned' else 'installed'
        self.own_seg.set_current(own, animate=False)
        self.prefs.owned_view = own
        self._set_chip(chip if chip in self.chips else 'all')

    def _show_group(self, game, group: str):
        """The game rail's Collections or Maintenance card (w-145): the
        options sheet with only that group."""
        self._show_menu(game, QPoint(), group=group)

    def _build_library(self):
        self._facts_stamp = None              # (mtime, size) of facts.json last read
        self._facts_idx = facts.read_index()
        self._smart_sig = None                # what the Smart group was built from
        self._smart_temp = None               # a key shown only while in use (a genre)
        self._smart_want = None               # a restored key waiting for its entry
        # Theatre is built by now: its game rail's group cards open the sheet (w-145).
        self.theatre.menu_group.connect(self._show_group)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        self._lib_bar = bar                     # hidden while a category page shows
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(SP['5'], SP['4'], SP['5'], 0)
        bl.setSpacing(SP['2'])
        bl.addWidget(label("Library", "PageTitle"))
        # Soft tags (w-117): how many games show, and what the filter is.
        self.count_label = label("", "SoftTagAccent")
        bl.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.filter_tag = label("", "SoftTag")
        bl.addWidget(self.filter_tag, 0, Qt.AlignmentFlag.AlignVCenter)
        bl.addStretch()
        self.filter = QComboBox()
        for text, key in (("Any status", 'all'), ("Update pending", 'update'),
                          ("With launch options", 'options'), ("Not in Steam", 'no-steam'),
                          *((("Not in Heroic", 'no-heroic'),) if has('heroic') else ()),
                          ("Hidden games", 'hidden')):
            self.filter.addItem(text, key)
        self.filter.currentIndexChanged.connect(self._filter_changed)
        self._filter_last = 'all'                 # the last real choice (Play together reverts to it)
        self._smart_from = self.filter.count()    # the Smart group starts here
        self.btn_clear_filter = icon_button(G['close'], "Clear filter", 34, "Ghost", round_=True)
        self.btn_clear_filter.clicked.connect(self._clear_filter)
        self.btn_clear_filter.setVisible(False)
        # A shelf you built, shown as the filter: edit its rules (w-51);
        # Play together's filter: pick again (w-83).
        self.btn_edit_shelf = icon_button(G['pencil'], "Edit this shelf", 34, "Ghost",
                                          round_=True)
        self.btn_edit_shelf.clicked.connect(self._edit_current_filter)
        self.btn_edit_shelf.setVisible(False)
        self.sort = QComboBox()
        for text, key in categories.SORT_MENU:
            self.sort.addItem(text, key)
        self.sort.currentIndexChanged.connect(self._sort_changed)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(140, 260)
        self.size_slider.setFixedWidth(90)
        self.size_slider.setToolTip("Tile size")
        self.size_slider.setValue(self.prefs.tile)
        # Applied a moment after it stops moving: drag, arrows and D-pad alike.
        self._tile_timer = QTimer(self)
        self._tile_timer.setSingleShot(True)
        self._tile_timer.setInterval(250)
        self._tile_timer.timeout.connect(self._tile_size_changed)
        self.size_slider.valueChanged.connect(self._tile_timer.start)
        self.view_seg = SegmentedControl('pill', 34)
        for key, glyph, tip in (('home', G['shelves'], "Browse — rows by category"),
                                ('grid', G['grid'], "Grid"),
                                ('list', G['list'], "List")):
            self.view_seg.add(key, glyph=glyph, tip=tip)
        self.view_seg.changed.connect(self.set_view)
        refresh = icon_button(G['refresh'], "Refresh (Ctrl+R)", 34, "Ghost", round_=True)
        refresh.clicked.connect(self.refresh_library)
        self.btn_refresh = refresh
        dice = icon_button(G['dice'], "Surprise me — pick from what's shown (Ctrl+D)", 34,
                           "Ghost", round_=True)
        dice.clicked.connect(lambda: self.surprise(self._shown_games))
        self.btn_surprise = dice
        dice.hide()                               # w-117: both live in the ⋮ menu
        refresh.hide()
        # Filter (w-117): the status, the store and collection chips and
        # Installed / Not installed / Everything, in a popover; the button
        # says what is on. Tab and the pad's View reach it.
        self.btn_filter = QPushButton("Filter")
        self.btn_filter.setObjectName("FilterButton")
        self.btn_filter.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.btn_filter, G['tune'], 15, 'subtext', hover_role='text')
        self.btn_filter.clicked.connect(self._toggle_filter)
        self.btn_lib_menu = icon_button(G['more'], "More", 34, "Ghost", round_=True)
        self.btn_lib_menu.clicked.connect(self._library_menu)
        # Right-anchored, with the view switch before ⋮: controls that hide
        # per view are on its left, so the switch itself never moves.
        for w in (self.btn_edit_shelf, self.btn_clear_filter, self.btn_filter, self.sort,
                  self.size_slider, self.view_seg, self.btn_lib_menu):
            bl.addWidget(w)
        lay.addWidget(bar)

        self.filter_pop = Popover(self.desk if hasattr(self, 'desk') else page, 460)
        self.filter_pop.closed.connect(self._filter_closed)
        fb = self.filter_pop.body
        fb.addWidget(label("STATUS", "SectionKicker"))
        fb.addWidget(self.filter)
        fb.addSpacing(SP['2'])
        fb.addWidget(label("STORES", "SectionKicker"))
        chips = QWidget()                         # wraps inside the card's width
        self._lib_chips = chips
        cl = FlowLayout(chips, 0, SP['1_5'])
        self.chips = {}
        # One chip per store. Heroic is Linux-only; a store source's chip
        # (Epic, GOG) shows once the library has a game from it (_store_chips).
        for key, text in (('all', "All"), ('nexus', "Repacks"), ('steam', "Steam"),
                          *((('heroic', "Heroic"),) if has('heroic') else ()),
                          ('epic', "Epic"), ('gog', "GOG"), ('favorite', "★ Favourites"),
                          ('friends', "Friends own")):
            c = QPushButton(text)
            c.setObjectName("Chip")
            c.setCheckable(True)
            c.clicked.connect(lambda _=False, k=key: self._set_chip(k))
            cl.addWidget(c)
            self.chips[key] = c
        # Games a friend whose game details are public owns (w-81): shown
        # once friends data says so (_store_chips).
        set_glyph_icon(self.chips['friends'], G['friends'], 14, 'subtext', on_role='accent')
        self.chips['friends'].setToolTip("Games your Steam friends own")
        FRIENDS.changed.connect(self._friends_changed)
        self.chips['all'].setChecked(True)
        self._chip = 'all'
        self._store_chips()
        fb.addWidget(chips)
        self._col_head = label("COLLECTIONS", "SectionKicker")
        fb.addSpacing(SP['2'])
        fb.addWidget(self._col_head)
        self._col_host = QWidget()
        self._col_chips = FlowLayout(self._col_host, 0, SP['1_5'])   # one per collection
        fb.addWidget(self._col_host)
        self._rebuild_collection_chips()
        # Installed / not installed (owned on Steam, Epic, GOG) / everything.
        self.own_seg = SegmentedControl('pill', 30)
        for key, text in (('installed', "Installed"), ('owned', "Not installed"),
                          ('all', "Everything")):
            self.own_seg.add(key, text)
        self.own_seg.set_current(self.prefs.owned_view, animate=False)
        self.own_seg.changed.connect(self._set_owned_view)
        self._own_head = label("SHOW", "SectionKicker")
        fb.addSpacing(SP['2'])
        fb.addWidget(self._own_head)
        fb.addWidget(self.own_seg, 0, Qt.AlignmentFlag.AlignLeft)
        self.own_seg.setVisible(self.prefs.show_owned)
        self._own_head.setVisible(self.prefs.show_owned)
        reset = QPushButton("Show everything again")
        reset.setObjectName("Ghost")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self._reset_filters)
        self.btn_filter_reset = reset
        fb.addSpacing(SP['1'])
        fb.addWidget(reset, 0, Qt.AlignmentFlag.AlignRight)
        # Pinned categories as tabs (w-100): Browse, the pins, All
        # categories; shown with a pin, on Browse, a page and the hub alike.
        # w-118: they ride in the top bar's page_tabs slot while the Library shows.
        self.cat_tabs = CategoryTabs(36)
        self.cat_tabs.wanted = False
        self.cat_tabs.picked.connect(self._cat_tab_picked)
        self.topbar.mount_page_tabs(self.LIBRARY, self.cat_tabs)
        self._grid_view = self.prefs.view if self.prefs.view in ('grid', 'list') else 'grid'
        self._restore_library_state()
        self.filter.currentIndexChanged.connect(self._save_library_state)

        self.views = QStackedWidget()
        self.library = LibraryView()
        self.library.tile_width = self.prefs.tile
        self.home = HomeView('shelves')
        self.listview = ListView()
        self._views = {'grid': self.library, 'home': self.home, 'list': self.listview}
        for v in (self.home, self.library, self.listview):
            self._wire_view(v)
            self.views.addWidget(v)
        self.home.see_all.connect(self._see_all)
        # A category's own page (w-98): one more view, outside _views (the
        # toolbar's view switch never picks it).
        self._cat_key: str | None = None
        self._browse_place = None                 # Browse's place, put back on leaving
        self.catpage = CategoryPage(self.prefs)
        self._wire_view(self.catpage)
        self.catpage.back.connect(self.close_category)
        self.catpage.open_key.connect(self.open_category)
        self.catpage.play_lead.connect(self._play_lead)
        self.catpage.pick.connect(self._pick_in_category)
        self.catpage.cat_menu.connect(self._category_menu)
        self.catpage.shown_changed.connect(self._category_shown)
        self.catpage.pin_asked.connect(self._toggle_pin)
        self.views.addWidget(self.catpage)
        # All categories (w-99): the hub, routed as the place key categories.HUB.
        self.cathub = CategoryHub()
        self.cathub.back.connect(self.close_category)
        self.cathub.open_key.connect(self.open_category)
        self.views.addWidget(self.cathub)
        # All games' A-Z strip (w-116), on the grid's right while it is
        # sorted by name.
        self.letters = LetterJump()
        self.letters.jump.connect(self._letter_jump)
        self.letters.hide()
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, SP['2'], 0)
        body.setSpacing(0)
        body.addWidget(self.views, 1)
        body.addWidget(self.letters)
        lay.addLayout(body, 1)
        # A game page's genre or Co-op chip (DetailsPanel.filter_library,
        # when that panel has it) opens that category's page.
        sig = getattr(self.details, 'filter_library', None) if hasattr(self, 'details') else None
        if sig is not None:
            sig.connect(self._open_from_game_page)
            self.details.studio_ok = self._studio_page_ok     # its studio chips (w-114)
            self.details.studio_counts = self._studio_page_counts   # and Studio tile (w-134)
        # Clicking the Library tab while on a category page: back to Browse.
        tab = self.tabs.item(self.LIBRARY) if hasattr(self, 'tabs') else None
        if tab is not None:
            tab.pressed.connect(self._library_tab_pressed)
            tab.clicked.connect(self._library_tab_clicked)
        # The agent (or, on Windows, this window) fills the facts index in
        # the background: look for a new one now and then, cheaply (a stat).
        self._facts_timer = QTimer(self)
        self._facts_timer.setInterval(60000)
        self._facts_timer.timeout.connect(self._facts_tick)
        self._facts_timer.start()
        self.set_view(self.prefs.view, save=False)
        return page

    # ---- views / selection ----
    @property
    def view(self):
        return self._views[self._view]

    def _shown_view(self):
        """The view on screen: Shelves give way to the grid while a search
        or filter is on, so this isn't always `view`."""
        return self.views.currentWidget()

    def set_view(self, key, save=True):
        self._view = key if key in self._views else 'home'
        if self._view != 'home':
            self._grid_view = self._view          # All games opens the last of these
        self.view_seg.set_current(self._view)
        self.views.setCurrentWidget(self.view)
        self.size_slider.setVisible(self._view == 'grid')
        self.sort.setVisible(self._view != 'home')
        if save:
            self.prefs.view = self._view
            self.prefs.save()
        if self._games or save:
            self.apply_filter()

    def _sort_changed(self):
        self.listview.reset_sort()
        self._save_library_state()
        self.apply_filter()

    def _tile_size_changed(self):
        if self.size_slider.value() == self.prefs.tile:
            return
        self.prefs.tile = self.size_slider.value()
        self.prefs.save()
        self.library.tile_width = self.prefs.tile
        self.apply_filter()

    def _set_show_owned(self, on: bool):
        self.prefs.show_owned = on
        self.prefs.save()
        self.own_seg.setVisible(on)
        self._own_head.setVisible(on)
        self.filter_pop.refit()
        self.reload_library()

    def _set_owned_view(self, key):
        if self.own_seg.current() != key:
            self.own_seg.set_current(key, animate=False)
        self.prefs.owned_view = key
        self.prefs.save()
        self.apply_filter()

    def _rebuild_collection_chips(self):
        """One chip per collection, in their order. A chip that's still
        wanted is kept (re-added in place, its look refreshed), so focus and
        a sheet's way back to it survive a move or a recolour."""
        old = {k: self.chips.pop(k) for k in [k for k in self.chips if k.startswith('col:')]}
        for c in old.values():
            self._col_chips.removeWidget(c)
        for name in self.prefs.collections:
            c = old.pop(f'col:{name}', None)
            if c is None:
                c = CollectionChip(name)
                c.clicked.connect(lambda _=False, k=f'col:{name}': self._set_chip(k))
                c.manage.connect(self._manage_collection)
                c.move.connect(self._move_collection)
            else:
                c.set_look()
            c.setChecked(self._chip == f'col:{name}')
            self._col_chips.addWidget(c)               # (re)added, so in order
            self.chips[f'col:{name}'] = c
        for c in old.values():
            c.hide()
            c.deleteLater()
        self._col_head.setVisible(bool(self.prefs.collections))
        self._col_host.setVisible(bool(self.prefs.collections))
        self._col_chips.invalidate()
        self.filter_pop.refit()

    def _store_chips(self):
        """Show a store source's chip only when the library has its games
        (or it's the chip in use, so a restored filter stays reachable)."""
        have = {g.get('source') for g in getattr(self, '_games', None) or ()}
        if 'steam' in self.chips:           # Windows without Steam: no chip, unless in use
            self.chips['steam'].setVisible(
                has('proton') or 'steam' in have or self._chip == 'steam'
                or NX.STEAM_ROOT.is_dir())
        for key in STORE_CHIPS:
            if key in self.chips:
                self.chips[key].setVisible(key in have or key == self._chip)
        if 'friends' in self.chips:
            self.chips['friends'].setVisible(self._chip == 'friends' or FRIENDS.usable() and any(
                g.get('friends') for g in getattr(self, '_games', None) or ()))

    def _set_chip(self, key):
        key = key if key in self.chips else 'all'
        self._chip = key
        for k, c in self.chips.items():
            c.setChecked(k == key)
        self._store_chips()
        self._save_library_state()
        self.apply_filter()

    def _restore_library_state(self):
        st = self.prefs.library_state
        status = st.get('status')
        if isinstance(status, str) and status.startswith(smart.KEY_PREFIXES):
            self._smart_want = status             # its entry comes with the library
        # All games starts on Name A-Z until a sort is chosen (w-116).
        for box, key in ((self.sort, 'sort'), (self.filter, 'status')):
            i = box.findData(st.get(key, 'name' if key == 'sort' else None))
            if i >= 0:
                box.blockSignals(True)
                box.setCurrentIndex(i)
                box.blockSignals(False)
        chip = st.get('chip')
        if chip in self.chips:
            self._chip = chip
            for k, c in self.chips.items():
                c.setChecked(k == chip)
            self._store_chips()

    def _save_library_state(self, *_):
        status = self.filter.currentData()
        if status == PICK_FRIENDS:                    # an action, not a filter
            return
        if status == 'all' and self._smart_want:      # not restored yet: keep it
            status = self._smart_want
        st = {'sort': self.sort.currentData(), 'status': status,
              'chip': self._chip, 'details_w': self.prefs.library_state.get('details_w')}
        if st != self.prefs.library_state:
            self.prefs.library_state = st
            self.prefs.save()

    def _split_moved(self, *_):
        if self.details.isVisible():
            self._split_timer.start()

    def _save_details_width(self):
        if self.details.isVisible() and self.details.width() > 0:
            self.prefs.library_state = {**self.prefs.library_state,
                                        'details_w': self.details.width()}
            self.prefs.save()

    def _tile_clicked(self, game, mods):
        slug = game.get('slug')
        if not slug:
            return
        order = [g['slug'] for g in self._shown_games] if self._showing(self.LIBRARY) else []
        anchor = getattr(self, '_sel_anchor', None)
        if mods & Qt.KeyboardModifier.ShiftModifier and anchor in order and slug in order:
            a, b = sorted((order.index(anchor), order.index(slug)))
            rng = order[a:b + 1]                       # the games in between, as shown
            keep = self.selected if mods & Qt.KeyboardModifier.ControlModifier else []
            self.selected = [*[s for s in keep if s not in rng], *rng]
        elif mods & Qt.KeyboardModifier.ControlModifier:
            self.selected = [s for s in self.selected if s != slug] if slug in self.selected \
                else [*self.selected, slug]
            self._sel_anchor = slug
        else:
            self.selected = [slug]
            self._sel_anchor = slug
        self._sync_selection()

    def _sync_selection(self):
        by = {g['slug']: g for g in self._games}
        self.selected = [s for s in self.selected if s in by]
        self._shown_view().mark_selected(set(self.selected))
        self.homeview.mark_selected(set(self.selected))
        self._selection_changed([by[s] for s in self.selected])

    def clear_selection(self):
        self.selected = []
        self._sync_selection()

    def _selected_repack(self) -> dict | None:
        g = self.game(self.selected[0]) if len(self.selected) == 1 else None
        return g if g is not None and g.get('source', 'nexus') == 'nexus' \
            and self.current() in (self.HOME, self.LIBRARY) else None

    def _rename_selected(self):
        g = self._selected_repack()
        if g is not None:
            self.details.open_section('files')
            self.details.ed_name.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.details.ed_name.selectAll()

    def _uninstall_selected(self):
        # Line edits keep Delete for themselves (Qt gives them the key first).
        if self._showing(self.STORAGE):
            self.storage.ask_uninstall()            # its selected rows (w-48)
            return
        g = self._selected_repack()
        if g is not None:
            self.on_game_action('uninstall', g)

    def _notes_changed(self, slug: str, text: str):
        if text.strip():
            self.prefs.notes[slug] = text
        else:
            self.prefs.notes.pop(slug, None)
        self.prefs.save()
        g = self.game(slug)
        if g is not None:
            g['notes'] = text

    def _tile_activated(self, game):
        """Enter / A on a game: open its page and put focus on Play, the way a
        console launcher does; a second press plays. (Settings → Controls can
        make it play straight away.)"""
        if self.prefs.controls['pad_a'] == 'play' and can_quick_play(game):
            self.on_game_action('launch', game)
            return
        self._open_on_play(game)

    def _tile_double(self, game):
        """A double click: plays (Settings → Controls can make it open the
        game's page instead). Something that can't play right now — running,
        busy, not installed — opens the page."""
        if self.prefs.controls['double_click'] == 'play' and can_quick_play(game):
            self.on_game_action('launch', game)
            return
        self._open_on_play(game)

    def _reveal_game(self, slug):
        """Show one game in the Library, selected. The search and filters
        stay as they are when the game is already in what they show (a
        category page too: otherwise it closes)."""
        self.go(self.LIBRARY)
        if self._hub_open() or self._category_open() and slug not in self.catpage.games \
                and not any(g.get('slug') == slug for g in self.catpage.cat.games):
            self.close_category()
        view = self._shown_view()
        if slug not in getattr(view, 'tiles', {}) and slug not in getattr(view, 'games', {}):
            self.search.clear()
            self.filter.setCurrentIndex(0)
            g = self.game(slug)
            if g is not None and self.prefs.show_owned and not is_installed(g) \
                    and self.prefs.owned_view == 'installed':
                self._set_owned_view('all')
            self._set_chip('all')
        self.selected = [slug]
        self._sync_selection()
        self._shown_view().reveal(slug)

    # ---- library ----
    # ---- surprise me ----
    def surprise(self, pool=None, g=None):
        """Pick a game (from `pool`, else everything installed) and open its
        page with Play focused; the toast offers another pick. `g`: a pick
        already decided (the wheel's)."""
        games = pool if pool is not None else self._games
        g = g or surprise_pick(games, random, tuple(self._surprise_recent))
        if g is None:
            self.toast("Nothing to pick from here — every game shown is running, hidden "
                       "or not installed." if games else "Install a game first.", 'info',
                       None, 3500)
            return
        self._surprise_recent = [*self._surprise_recent, g['slug']][-3:]
        if self._theatre:
            self.theatre.open_game(g)
        else:
            if not (self._showing(self.HOME) or self._showing(self.LIBRARY)):
                self.go(self.HOME)
            self._open_on_play(g)
        self.toast(f"How about {g.get('display_name') or g['slug']}?", 'info',
                   ("Pick again", lambda p=pool: self.surprise(p)), 6000)

    def _on_stage(self) -> bool:
        it = next((i for i in self.prefs.dashboard if i.get('id') == 'stage'), None)
        return not (it is None or it.get('hidden') or not self.dashboard.stage.art.games)

    def _vibe_pool(self, vibe: str) -> list[dict]:
        pools = vibe_pools(_visible_games(self), self._smart_facts(), linux=has('proton'))
        return pools.get(vibe) or pools.get('any') or []

    def pick_for(self, vibe: str = 'any'):
        """Decide Spin's pick (w-142: the wheel decides first, then spins to
        it): from the vibe's pool, never a recent pick or the game already on
        the Stage while there's anything else. None when there is none."""
        pool = self._vibe_pool(vibe)
        if self._on_stage():
            on_stage = self.dashboard.stage.art.game.get('slug')
            pool = [x for x in pool if x.get('slug') != on_stage] or pool
        return surprise_pick(pool, random, tuple(self._surprise_recent))

    def spin(self, vibe: str = 'any', g=None):
        """Pick for me's Spin (w-91): a pick from the vibe's pool (never a
        recent pick or the game already on the Stage, while there's anything
        else) goes on the Stage, the page goes to the top and Play takes
        focus. It launches nothing. Without the Stage: Surprise me. `g`: a
        pick already decided (the wheel's, w-142)."""
        stage = self.dashboard.stage
        if not self._on_stage():
            self.surprise(self._vibe_pool(vibe), g)
            return
        g = g or self.pick_for(vibe)
        if g is None or not stage.show_pick(g, vibe):
            return
        self._surprise_recent = [*self._surprise_recent, g['slug']][-3:]
        view = self.homeview
        focus_and_reveal(stage.art.btn)
        bar = view.verticalScrollBar()
        if anim_ms(300) and bar.value():
            anim = QPropertyAnimation(bar, b'value', view)
            anim.setDuration(anim_ms(300))
            anim.setStartValue(bar.value())
            anim.setEndValue(0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        else:
            bar.setValue(0)

    def refresh_library(self):
        """The Refresh button / Ctrl+R: rescan, and retry art that failed."""
        ART.forget_failures()
        self.reload_library()

    def reload_library(self):
        """Fetch the library from the CLI in the background. One scan at a
        time: asking again while one is out queues exactly one more, so a
        late answer can't overwrite a newer one."""
        if self._lib_inflight:
            self._lib_again = True
            return
        self._lib_inflight = True
        self.btn_refresh.setEnabled(False)
        cli_json(self._library_args(), self._on_library)

    def _library_args(self):
        # Every copy: the window applies its own "show it once" setting.
        return (['--library', '--json', '--every-copy']
                + (['--owned'] if self.prefs.show_owned else []))

    # The last scan, painted at start-up while the real one runs: the window
    # shows the library at once instead of "Loading…". Games from it can't
    # be played until the fresh scan confirms them (g['stale']).
    LIB_CACHE = NX.LIBRARY_CACHE

    def _paint_cached_library(self):
        try:
            blob = json.loads(self.LIB_CACHE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(blob, dict) or blob.get('args') != self._library_args() \
                or not isinstance((blob.get('data') or {}).get('games'), list):
            return
        self._on_library(blob['data'], '', cached=True)

    def _save_library_cache(self, data):
        net.save_json(self.LIB_CACHE, {'args': self._library_args(), 'data': data})

    def _scan_inputs(self) -> tuple:
        """What turns a scan's rows into self._games and the views besides
        the rows themselves (the prefs, the facts index, ProtonDB tiers,
        repack updates, installs asked for or running)."""
        p = self.prefs
        return (tuple(sorted(p.favorites)), tuple(sorted(p.hidden)), repr(p.notes),
                repr(p.overrides), repr(p.collections), p.controls['dedupe'],
                repr(self._protondb), repr(self._repack_updates),
                tuple(sorted(self._install_req)), tuple(sorted(self.jobs.busy_slugs())),
                self._library_args(), self._facts_stamp, id(self._facts_idx),
                repr(p.smart_shelves), repr(p.smart_hidden), repr(p.category_pins))

    def _same_scan(self, data, cached: bool) -> bool:
        """This answer holds the rows (and the inputs) of the last real one
        that was turned into the views: reloading changes nothing on show."""
        seen = getattr(self, '_scan_seen', None)
        return (not cached and seen is not None and self._loaded and not self._load_error
                and not self._filter_dirty and data.get('games') == seen[0]
                and self._scan_inputs() == seen[1])

    def _sync_live(self):
        """After a scan that changed nothing: tiles show playing / starting
        and Home picks its Stage again, without rebuilding Browse."""
        pending = [j for j in self.jobs.jobs if j.kind == 'install' and j.active]
        self._pending_ids = tuple(id(j) for j in pending)
        self._refresh_home(None, pending)
        for view in (self.library, self.view):
            for t in view.findChildren(GameTile):
                t._sync_buttons()
                t.update()

    def _on_library(self, data, err, cached=False):
        same = False
        if cached:
            if self._loaded:                 # the real scan already answered
                return
        else:
            self._lib_inflight = False
            if self._lib_again:
                self._lib_again = False
                self._lib_retry.start()
            else:
                self.btn_refresh.setEnabled(True)
            if data is not None:
                self._save_library_cache(data)
        if data is None:
            # Keep showing what we had: an empty library would also read as
            # "every game stopped" to the running-state poll.
            self._load_error = err or 'unknown error'
            if self._loaded:
                self.toast(f"Couldn't refresh the library — {self._load_error}", 'error',
                           ("Retry", self.reload_library), 10000)
        elif self._same_scan(data, cached):
            # Nothing the scan or its inputs say changed (w-122): keep the
            # games the tiles already hold; only the live state (playing,
            # busy) is read again, and the views are not rebuilt.
            self._load_error = ''
            self._disk = data.get('disk')
            self._disks = data.get('disks') or ([self._disk] if self._disk else [])
            busy = self.jobs.busy_slugs()
            self._busy = frozenset(g['slug'] for g in self._games if g['slug'] in busy)
            self._mark_states()
            same = True
        else:
            raw = [dict(g) for g in data.get('games', [])]       # before we add to them
            if not cached:
                self._poke_home('library')        # w-138: widgets fed by the library
            self._games, self._load_error = data.get('games', []), ''
            for g in self._games:
                g['stale'] = cached
            self._disk = data.get('disk')
            self._disks = data.get('disks') or ([self._disk] if self._disk else [])
            self._loaded = True
            self.newspage.set_games(self._games)
            busy = self.jobs.busy_slugs()
            self._busy = frozenset(g['slug'] for g in self._games if g['slug'] in busy)
            self._mark_states()
            for g in self._games:
                g['install_requested'] = g['slug'] in self._install_req and not is_installed(g) \
                    and not g.get('installing')
                g['display_name'] = ' '.join((g.get('display_name') or g['slug']).split())
                ov = self.prefs.overrides.get(g['slug'])
                if ov:
                    g['store_name'] = g['display_name']
                    g['display_name'] = ov['name']
                g['favorite'] = g['slug'] in self.prefs.favorites
                g['notes'] = self.prefs.notes.get(g['slug'], '')
                g['hidden'] = g['slug'] in self.prefs.hidden
                g['collections'] = self.prefs.collections_of(g['slug'])
                # ProtonDB tiers already known (_load_protondb), here rather
                # than after the views are filled: Home compares the tiers to
                # decide whether to rebuild, and rebuilt on every refresh.
                tier = self._protondb.get(str(g.get('appid')))
                if tier:
                    g['protondb'] = tier
                self._friends_of(g)
                # Repacks record when Nexus installed them; Steam games when
                # their manifest was written — one "added" date for both.
                g['added_at'] = g.get('added_at') or g.get('installed_at')
                if g['slug'] in self._repack_updates and g.get('source', 'nexus') == 'nexus':
                    g['repack_update'] = self._repack_updates[g['slug']]
                    g['update_pending'] = True
                if g.get('repack_online'):             # FitGirl posted a newer one
                    g['update_pending'] = True
                if g.get('store_update'):              # the store has a newer build
                    g['update_pending'] = True
            mark_duplicates(self._games, self.prefs.controls['dedupe'])
            self._store_chips()
            self._scan_seen = None if cached else (raw, self._scan_inputs())
            for g in [] if cached else self._games:
                if g['slug'] in self._watch_finish and is_installed(g):
                    self._install_req.pop(g['slug'], None)
                    self._ready_at[g['slug']] = time.time()
                    if self._theatre:                  # a pad can't reach a toast
                        self.theatre.moment(f"{g['display_name']} is ready to play", g,
                                            f"game:{g['slug']}")
                    else:
                        self.toast(f"{g['display_name']} is installed — ready to play.",
                                   'success',
                                   ("Play", lambda g=g: self.on_game_action('launch', g)), 8000)
            if not cached:
                self._watch_finish = set()
            if not self._steam_resumed and not cached:
                self._steam_resumed = True
                self._resume_steam_pending()
                self._resume_steam_base()
        self._sync_system()
        if same:
            self._sync_live()
        else:
            self.apply_filter()
        self._sync_selection()
        if cached:
            return
        self._load_protondb()
        self._watch_installs()
        self._load_friends()
        self.dealspage.set_taste(deal_taste(self._games, self._smart_facts()))   # w-146
        if data is not None and not self._feed_timer.isActive():
            self._feed_timer.start(8000)            # first check soon, then every 6 h
        if data is not None and not getattr(self, '_art_filled', False) \
                and self.config.get('api_key'):
            # Once a day, quietly fill missing hero/logo/banner art (the CLI
            # skips it when it already ran today); reload only if it found any.
            self._art_filled = True
            QTimer.singleShot(6000, lambda: alive(self) and cli_json(
                ['--fill-art', '--if-stale', '--json'], self._art_fill_done, 600000))
        if not self._deals_warmed:
            # One cached call each (45 min; the free list 2 h): keeps the sidebar
            # badge and the details panel's deal line warm without opening the
            # Deals page. Game-db's part only runs with Game-db on.
            self._deals_warmed = True
            QTimer.singleShot(2500, self.dealspage.refresh)
        if self._showing(self.STORAGE):
            self.storage.set_library([g for g in self._games if is_installed(g)], self._disks)
        if self._showing('history'):
            self.playhistory.refresh(games=self._games)
        if data is not None and self.current() == self.SETUP:
            self.setup.set_found(found_counts(self._games))     # Found here (w-104)

    def apply_filter(self):
        if self._loaded and not self._showing(self.LIBRARY) and not self._theatre:
            # Off screen, the Library's views wait: a game starting or a job
            # finishing only rebuilds what's visible (Home); go(LIBRARY)
            # catches up.
            self._filter_dirty = True
            pending = [j for j in self.jobs.jobs if j.kind == 'install' and j.active]
            self._pending_ids = tuple(id(j) for j in pending)
            empty = (f"Couldn't load the library — {self._load_error}"
                     if self._load_error and not self._games else None)
            self._refresh_home(empty, pending)
            return
        self._filter_dirty = False
        self._sync_facts()
        self._rebuild_smart_filter()
        if self._category_open():
            # The page shows its own games; Browse catches up when it closes.
            pending = [j for j in self.jobs.jobs if j.kind == 'install' and j.active]
            self._pending_ids = tuple(id(j) for j in pending)
            self._refresh_category()
            self._sync_cat_tabs()
            self._refresh_home(f"Couldn't load the library — {self._load_error}"
                               if self._load_error and not self._games else None, pending)
            return
        q = self.search.text().strip().lower()
        status = self.filter.currentData() or 'all'
        if status == PICK_FRIENDS:                    # never a filter (_filter_changed reverts)
            status = 'all'
        self._filter_last = status
        together = status.startswith(smart.FRIENDS_KEY)
        self.btn_clear_filter.setVisible(status != 'all')
        self.btn_edit_shelf.setVisible(smart.is_user(status) or together)
        self.btn_edit_shelf.setToolTip("Change who you play with" if together
                                       else "Edit this shelf")
        if status.startswith(smart.KEY_PREFIXES):
            hit = {g['slug'] for g in self._smart_games(
                status, [g for g in self._games if not g.get('hidden')])}
            smart_keep = lambda g: g['slug'] in hit
        else:
            smart_keep = None
        keep = smart_keep or {
            'all': lambda g: not g.get('hidden'),
            'hidden': lambda g: g.get('hidden'),
            'update': lambda g: g.get('update_pending') and not g.get('hidden'),
            'options': lambda g: g.get('launch_options') and not g.get('hidden'),
            'no-steam': lambda g: g.get('source', 'nexus') == 'nexus' and not g.get('steam')
            and not g.get('hidden'),
            'no-heroic': lambda g: g.get('source', 'nexus') == 'nexus' and not g.get('heroic')
            and not g.get('hidden'),
        }[status]
        own = self.prefs.owned_view if self.prefs.show_owned else 'installed'
        in_own = self._in_own()
        chip = self._chip
        in_chip = (lambda g: True) if chip == 'all' else \
            (lambda g: g.get('favorite')) if chip == 'favorite' else \
            (lambda g: g.get('friends')) if chip == 'friends' else \
            (lambda g, n=chip[4:]: n in (g.get('collections') or ())) \
            if chip.startswith('col:') else \
            (lambda g: g.get('source', 'nexus') == chip)
        # Every word of the query, punctuation aside: "witcher 3" finds
        # "The Witcher® 3: Wild Hunt" (Theatre's search matches the same way).
        words = _search_norm(q).split()

        def found(g):
            name = _search_norm(g.get('display_name') or '') + ' ' + g.get('slug', '')
            return all(w in name for w in words)
        games = [g for g in self._games if keep(g) and in_chip(g) and in_own(g)
                 and (not words or found(g)) and not (g.get('dup_of') and status != 'hidden')]
        self._shown_games = games                  # what "Surprise me" picks from here
        # A search or status filter reads better as a grid than as shelves.
        if self._view == 'home' and (q or status != 'all' or own != 'installed'):
            self.views.setCurrentWidget(self.library)
            target = self.library
        else:
            self.views.setCurrentWidget(self.view)
            target = self.view
        self.sort.setVisible(target is not self._views['home'])
        games[:] = categories.sort_games(games, self.sort.currentData(), self._smart_facts())
        if self._load_error and not self._games:
            empty = f"Couldn't load the library — {self._load_error}"
        elif not self._loaded:
            empty = "Loading your library…"
        elif self._games and not games:
            empty = "No games match the search or filter."
        else:
            empty = None
        pending = [j for j in self.jobs.jobs if j.kind == 'install' and j.active]
        self._pending_ids = tuple(id(j) for j in pending)
        hidden = status == 'hidden'
        n, total = len(games), len([g for g in self._games if bool(g.get('hidden')) == hidden
                                    and in_own(g)])
        self.count_label.setText(f"{n} of {total}" if n != total else
                                 f"{n} game{'s' if n != 1 else ''}")
        self._sync_filter_text()
        badge = chip == 'friends' or together       # avatars on tiles only while filtering
        self.library.set_friends_badge(badge)
        self.home.set_friends_badge(badge)
        if isinstance(target, HomeView):            # rows are rebuilt: keep the place
            with KeepPlace(target, scroll=True):
                target.set_games(games, empty, pending)
                if games:
                    target.set_groups(*self._browse_groups(games))
        else:
            target.set_games(games, empty, pending)
        target.set_jobs(self.jobs)
        target.mark_selected(set(self.selected))
        self._sync_letters(target, games)
        self._sync_cat_tabs()
        self._refresh_home(empty, pending)

    def _in_own(self):
        """The Installed / Not installed / Everything switch as a test on a
        game (Installed while owned games are off)."""
        own = self.prefs.owned_view if self.prefs.show_owned else 'installed'
        return {'installed': is_installed, 'owned': lambda g: not is_installed(g),
                'all': lambda g: True}[own]

    def _refresh_home(self, empty=None, pending=()):
        """Home shows the whole library, so it only rebuilds when the library
        (or a playing/favourite/job state) changes — not on every search key."""
        everything = [g for g in self._games if not g.get('hidden')]
        visible = [g for g in everything if is_installed(g)]
        self._sync_facts()
        struct = (self._loaded, self._load_error, tuple(id(j) for j in pending),
                  tuple(COLLECTION_NAMES), self._facts_stamp, repr(self.prefs.smart_shelves),
                  tuple((g['slug'], g.get('favorite'), tuple(g.get('collections') or ()),
                         g.get('last_played'), is_installed(g),
                         bool(g.get('installing')), g.get('install_requested'),
                         g.get('update_pending'), g.get('protondb')) for g in everything))
        live = tuple((g['slug'], g.get('playing'), g.get('launching')) for g in everything)
        sig = (struct, live)
        if sig == self._home_sig:
            return
        if self._home_sig is not None and self._home_sig[0] == struct:
            # Only "playing" / "starting" moved (a game launched or quit): the
            # tiles show it on their next paint, the Stage and Theatre's
            # spotlight re-pick (a running game is pinned); nothing is rebuilt
            # (Theatre included — its rows don't depend on it).
            self._home_sig = sig
            views = (self.homeview, self.theatre) if self._theatre else (self.homeview,)
            for view in views:
                for t in view.findChildren(GameTile):
                    t._sync_buttons()
                    t.update()
            if self._theatre:
                self.theatre.hero.set_games(featured_games(visible))
            self.dashboard.refresh(['stage'])
            return
        self._home_sig = sig
        if self._theatre:
            with KeepPlace(self.theatre):
                self.theatre.set_facts(self._smart_facts())   # Play together's modes (w-83)
                self.theatre.set_games(everything)
        with KeepPlace(self.homeview):
            self.homeview.set_games(visible, empty if not visible else None, pending)
            self.dashboard.refresh()
        self.homeview.set_jobs(self.jobs)
        self.homeview.mark_selected(set(self.selected))

    def dash_update(self, *kinds):
        """Coalesce dashboard refreshes (job output can arrive many times a
        second)."""
        self._dash_pending.update(kinds)
        self._dash_timer.start()

    def _flush_dashboard(self):
        kinds, self._dash_pending = self._dash_pending, set()
        try:
            self.dashboard.refresh(kinds)
        except RuntimeError:
            pass

    def _selection_changed(self, games):
        if not games or self.current() not in (self.HOME, self.LIBRARY):
            self.details.setVisible(False)
            return
        self.details.show_games(games)
        if not self.details.isVisible():
            self.details.setVisible(True)
            # 30 % of the window, 440-560 px, until you drag it (420-640);
            # the Library keeps 4 columns at 1366 px and 6 at 1920 (w-54).
            total = self.split.width()
            d = self.details
            saved = self.prefs.library_state.get('details_w')
            # A width dragged before w-54 (340-440 px) is below today's
            # least: the new default suits it better than its old value.
            w = (min(d.MAX_W, int(saved)) if saved and int(saved) >= d.MIN_W
                 else d.default_width(self.width()))
            w = max(min(w, total - 300), d.MIN_W)
            self.split.setSizes([max(total - w, 300), w])

    def _show_menu(self, game, pos, stage=None, group=None):
        """The game menu: the desktop QMenu for mouse and keyboard; for a
        controller (and anything in Theatre) the ActionSheet instead. `stage`
        ('pin' or 'unpin') comes from the Stage's ⋮ only (w-90); `group`
        (a submenu's name) from the Ribbon's game rail: only that group."""
        if self._theatre:
            acts = game_actions(game, theatre=True)
            if group:
                acts = [a for a in acts if a.sub == group]
            self.theatre_sheet.open(game, acts, theatre=True)
        elif self.input.mode == 'pad':
            self.sheet.open(game, game_actions(game, stage=stage))
        else:
            m = build_game_menu(self, game, self.on_game_action, stage=stage)
            m.exec(pos if not pos.isNull() else QCursor.pos())
            m.deleteLater()                      # its closures hold the game dict
            return
        self._update_hints()


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from ..features import has  # noqa: E402
from .actions import build_game_menu, game_actions  # noqa: E402
from .art import anim_ms, ART  # noqa: E402
from .category import CategoryHub, CategoryPage, CategoryTabs  # noqa: E402
from .dashboard import _visible_games, mark_duplicates  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .gameinfo import can_quick_play, is_installed  # noqa: E402
from .home_view import HomeView  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .jobs import cli_json  # noqa: E402
from .letters import LetterJump  # noqa: E402
from .library import KeepPlace, LibraryView, ListView  # noqa: E402
from .popover import Popover  # noqa: E402
from .setup import found_counts  # noqa: E402
from .theatre import _search_norm  # noqa: E402
from .tiles import GameTile  # noqa: E402
from .topbar import CollectionChip  # noqa: E402
from .widgets import FlowLayout, icon_button, label, SegmentedControl, set_glyph_icon  # noqa: E402
from .win_categories import PICK_FRIENDS  # noqa: E402
