"""The library side of the window: the grid/list/shelves, search and
filters, selection, collections, and loading the library from the CLI."""

import json
import random
import time

from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLineEdit, QMenu, QPushButton, QSlider,
    QStackedWidget, QVBoxLayout, QWidget)

from nexus import categories, facts, net, paths as NX, smart
from nexus.facts import NEXUS_GENRES

from .common import alive, COLLECTION_LOOK, COLLECTION_NAMES, MAX_COLLECTION_NAME
from .deal_model import taste as deal_taste
from .theme import G, SP


# Chips for the stores in nexus/sources: hidden until the library has a
# game from one.
STORE_CHIPS = ('epic', 'gog')
# The status filter's "Play together…" entry (w-83): picking it opens the
# picker and the filter stays where it was.
PICK_FRIENDS = '__play_together__'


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
        for text, key in (("Recently played", 'played'), ("Name", 'name'),
                          ("Most played", 'most'), ("Recently added", 'added'),
                          ("Size on disk", 'size')):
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
    # ---- collections ----
    def _mirror_collections(self):
        """The names (in order) and looks, for what can't see prefs: menus,
        Home, Theatre."""
        COLLECTION_NAMES[:] = list(self.prefs.collections)
        COLLECTION_LOOK.clear()
        COLLECTION_LOOK.update({n: dict(v) for n, v in self.prefs.collection_look.items()})

    def _collections_changed(self):
        """After a collection was made, renamed, deleted, moved, recoloured,
        pinned or a game moved in or out: game dicts, chips, top-bar pins,
        Home, Theatre and the details panel."""
        self._mirror_collections()
        self._collections_stamp = getattr(self, '_collections_stamp', 0) + 1   # Ctrl+K's memo
        for g in self._games:
            g['collections'] = self.prefs.collections_of(g['slug'])
        self._rebuild_collection_chips()
        self._home_sig = None                   # a new look or order redraws Home's rows
        if not self._chip.startswith('col:') or self._chip in self.chips:
            self.apply_filter()
        else:
            self._set_chip('all')               # its collection is gone
        if self._theatre:
            self.theatre.set_facts(self._smart_facts())
            self.theatre.set_games([g for g in self._games if not g.get('hidden')])
        self._sync_selection()
        self._sync_cat_tabs()

    def ask_collection_name(self, title: str, initial: str, on_done, look: dict | None = None):
        """A collection's name and look in one modal (w-67): the text field
        (with a pad, A brings the on-screen keyboard over it), then its
        colour and icon (`look`, the current one when renaming). Nothing
        applies until Save: `on_done(name, {'color', 'icon'})`."""
        m = self._modal()
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(int(SP['2'] * m.scale))
        ed = QLineEdit(initial)
        ed.setMaxLength(MAX_COLLECTION_NAME)
        ed.setMinimumHeight(int(40 * m.scale))
        ed.setAccessibleName("Collection name")
        lay.addWidget(ed)
        picker = CollectionLookPicker(look or {}, m.scale)
        lay.addWidget(picker)
        self.open_modal(title, body, "Save",
                        lambda: on_done(ed.text().strip(),
                                        {'color': picker.color, 'icon': picker.icon}),
                        glyph=G['collection'], can_submit=lambda: bool(ed.text().strip()))
        picker.picked.connect(m.touched)

    def _create_collection(self, cname, slug=None, look: dict | None = None):
        """Make `cname` (or find it), with `slug` in it; `look` is the new
        collection's colour and icon (one that already existed keeps its own)."""
        new = self.prefs.find_collection(cname) is None
        made = self.prefs.add_collection(cname)
        if made is None:
            return
        if slug and slug not in self.prefs.collections[made]:
            self.prefs.toggle_member(made, slug)
        if look and new and any(look.values()):
            self.prefs.set_collection_look(made, **look)
        self._collections_changed()
        g = self.game(slug) if slug else None
        self.toast(f"Added {g['display_name']} to “{made}”." if g else
                   f"Made the collection “{made}”.", 'success', None, 2500)

    def _manage_collection(self, cname, focus: str = ''):
        """A collection's sheet: rename, pin, move up / down, its colour and
        icon (picked inline, applied at once), delete. `focus` is the row to
        start on (Move up again after a move, for a run of presses)."""
        if cname not in self.prefs.collections:
            return
        sheet = self.theatre_sheet if self._theatre else self.sheet
        names = list(self.prefs.collections)
        i = names.index(cname)
        key = categories.COL + cname
        pinned = key in self.prefs.category_pins
        rows = [("Rename…", G['pencil'], lambda: self.ask_collection_name(
                    "Rename collection", cname,
                    lambda new, look: self._rename_collection(cname, new, look),
                    self.prefs.look_of(cname))),
                ("Unpin its Library tab" if pinned else "Pin as a Library tab",
                 G['pin_off' if pinned else 'pin'], lambda: self._pin_collection(cname, not pinned))]
        if i > 0:
            rows.append(("Move up", G['arrow_up'],
                         lambda: self._move_collection(cname, -1, sheet=True)))
        if i < len(names) - 1:
            rows.append(("Move down", G['arrow_down'],
                         lambda: self._move_collection(cname, 1, sheet=True)))
        picker = CollectionLookPicker(self.prefs.look_of(cname), sheet.scale)
        picker.picked.connect(lambda what, key: self._set_collection_look(cname, what, key))
        rows += [picker,
                 ("Delete collection", G['trash'], lambda: self.confirm(
                     f"Delete “{cname}”?", "Its games stay in your library — only the "
                     "collection goes.", "Delete collection",
                     lambda: self._delete_collection(cname)), 'danger')]
        texts = [r[0] for r in rows if isinstance(r, tuple)]
        n = len(self.prefs.collections.get(cname, []))
        sheet.choose(cname, rows, sub=f"{n} game{'s' if n != 1 else ''}",
                     focus=texts.index(focus) if focus in texts else 0)
        self._update_hints()

    def _move_collection(self, cname, delta, sheet=False):
        """Up (-1) or down (+1) one place: chips, menus, Home and Theatre
        follow. From the sheet it opens again on the same row, so A moves it
        on; at an end it lands on the other direction."""
        if self.prefs.move_collection(cname, delta):
            self._collections_changed()
        if sheet:
            names = list(self.prefs.collections)
            i = names.index(cname)
            up = delta < 0 and i > 0 or delta > 0 and i == len(names) - 1
            self._manage_collection(cname, "Move up" if up else "Move down")

    def _set_collection_look(self, cname, what, key):
        if self.prefs.set_collection_look(cname, **{what: key}):
            self._collections_changed()

    def _pin_collection(self, cname, on):
        """The sheet's Pin: the collection as a Library tab (w-118; the
        top-bar pins of w-52 are gone)."""
        key = categories.COL + cname
        if (key in self.prefs.category_pins) == on:
            return
        if on and self._pin_state(key) == 'full':
            self.toast(f"{categories.PIN_MAX} tabs are pinned — unpin one first.",
                       'warn', None, 4000)
            return
        self._toggle_pin(key)
        self.toast(f"“{cname}” is a Library tab now." if on else
                   f"Unpinned “{cname}”.", 'success' if on else 'info', None, 2500)

    def _rename_collection(self, old, new, look: dict | None = None):
        made = self.prefs.rename_collection(old, new)
        if made is None:
            self.toast(f"There's already a collection called “{new}”.", 'warn', None, 3500)
            return
        if look is not None:
            self.prefs.set_collection_look(made, **look)
        if self._chip == f'col:{old}':
            self._chip = f'col:{made}'
        self._collections_changed()
        self._save_library_state()

    def _delete_collection(self, cname):
        self.prefs.delete_collection(cname)
        self._collections_changed()
        self.toast(f"Deleted the collection “{cname}”.", 'info', None, 2500)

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
        games[:] = categories.sort_games(games, self.sort.currentData())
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

    # ---- Steam friends (w-81) ----
    def _friends_of(self, g: dict):
        """g['friends']: the public friends who own it, most played first."""
        ids = FRIENDS.owner_ids_of(g)
        if ids:
            g['friends'] = ids
        else:
            g.pop('friends', None)

    def _load_friends(self):
        """What the CLI knows of your Steam friends (it asks Steam itself
        when its copy is stale), kept 5 minutes; only with Show friends on."""
        if not self.config.get('friends_enabled'):
            FRIENDS.reset()
            if self._chip == 'friends':
                self._set_chip('all')
            self._drop_together()
            self._sync_presence()
            return
        self._friends_loading = True          # before: a memo answers right here
        cli_json(FRIENDS_ARGS, self._friends_done, 90000, ttl=300)

    def _reload_friends(self):
        """Ask again, past both memos (Settings saved, Retry on Home)."""
        _CLI_MEMO.pop(tuple(FRIENDS_ARGS), None)
        _CLI_MEMO.pop(tuple(PRESENCE_ARGS), None)
        self._load_friends()

    @staticmethod
    def _older_answer(data) -> bool:
        """A memo of the plain call can be older than what presence already
        brought: keep the newer one (who plays what, its time)."""
        if not isinstance(data, dict) or not FRIENDS.data:
            return False
        new, cur = _ts(data.get('updated')), _ts(FRIENDS.data.get('updated'))
        return new is not None and cur is not None and new < cur \
            and data.get('me') == FRIENDS.data.get('me')

    def _friends_done(self, data, _err):
        self._friends_loading = False
        if not self._older_answer(data):
            FRIENDS.set_answer(data)          # None (it failed): the last answer stays
        if data is not None and not FRIENDS.usable():
            if self._chip == 'friends':
                self._set_chip('all')
            self._drop_together()
        self._sync_presence()

    def _drop_together(self):
        """Friends are off or unusable: a Play together filter (in use, or
        restored and waiting) goes back to Any status."""
        if str(self._smart_want or '').startswith(smart.FRIENDS_KEY):
            self._smart_want = None
            self._save_library_state()
        if str(self.filter.currentData() or '').startswith(smart.FRIENDS_KEY):
            self._clear_filter()

    def _friends_changed(self):
        """New friends data: who owns what, the chip, badges and tooltips,
        Home's Friends playing now and Theatre's row and drawer."""
        for g in getattr(self, '_games', None) or ():
            self._friends_of(g)
        self._store_chips()
        self.apply_filter()
        for v in (self.library, self.home, getattr(self, 'homeview', None)):
            if v is not None:
                v.refresh_friends()
        if hasattr(self, 'dashboard'):
            self.dash_update('friends')
        if hasattr(self, 'theatre'):
            self._feed_theatre_friends()
            self.theatre.refresh_friends()

    # ---- who is playing now (w-82) ----
    def _presence_wanted(self) -> bool:
        """Presence is asked only while it is on screen: desktop Home, or
        Theatre's Home tab (a game page over it counts), with the window
        active. Never with a refused key or a private friends list (asking
        again can't help), nor without Steam set up (Game-db friends alone,
        w-84, have no presence)."""
        if not self.config.get('friends_enabled') or not FRIENDS.usable() \
                or FRIENDS.error_kind() in ('bad-key', 'private-list', 'no-key', 'no-account'):
            return False
        if not self.isActiveWindow() or self.isMinimized():
            return False
        if self._theatre:
            return self.theatre.tabs.current() == 'home'
        return self.current() == self.HOME

    def _sync_presence(self, *_):
        """Home came up or went away (a page, a tab, Theatre, the window's
        focus): start or stop the presence timer; ask now when the last
        answer is over a minute old."""
        self._sync_home_feed()
        timer = getattr(self, '_presence_timer', None)
        if timer is None:
            return                            # still being built
        if not self._presence_wanted():
            timer.stop()
            return
        self.dash_update('friends')           # stale presence leaves at once
        self._feed_theatre_friends()
        if not timer.isActive():
            timer.start()
        age = FRIENDS.age()
        if age is None or age > PRESENCE_AGE:
            self._ask_presence()

    def _home_feed(self):
        return getattr(getattr(self, 'dashboard', None), 'feed', None)

    def _sync_home_feed(self):
        """Home's clock (midnight, hour) runs only while desktop Home shows:
        not on another page, in Theatre or minimised (w-138). `isVisible()`
        stays true while minimised, so the window state decides."""
        feed = self._home_feed()
        if feed is not None:
            feed.set_live(not self._theatre and self.current() == self.HOME
                          and not self.isMinimized())

    def _poke_home(self, *events):
        feed = self._home_feed()
        if feed is not None:
            feed.poke(*events)

    def _presence_tick(self):
        if not self._presence_wanted():
            self._presence_timer.stop()
            return
        self._ask_presence()

    def _ask_presence(self):
        if getattr(self, '_friends_loading', False):
            return                            # the plain call brings presence too
        cli_json(PRESENCE_ARGS, self._presence_done, 60000, ttl=55)

    def _presence_done(self, data, _err):
        if not self._older_answer(data):
            FRIENDS.set_answer(data)
        # Minutes moved on even when nobody changed game.
        self.dash_update('friends')
        self._feed_theatre_friends()
        if not self._presence_wanted():
            self._presence_timer.stop()

    def _feed_theatre_friends(self):
        """Theatre's Friends playing now row (only while Theatre is on)."""
        th = getattr(self, 'theatre', None)
        if th is None or not self._theatre:
            return
        th.set_friends(playing_now(self._games))

    def _in_own(self):
        """The Installed / Not installed / Everything switch as a test on a
        game (Installed while owned games are off)."""
        own = self.prefs.owned_view if self.prefs.show_owned else 'installed'
        return {'installed': is_installed, 'owned': lambda g: not is_installed(g),
                'all': lambda g: True}[own]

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
            repacks=self.config.get('repacks', True) is not False, heroic=has('heroic'))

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
        if categories.kind_of(key) in ('fav', 'collection', 'store'):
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
from .actions import build_game_menu, game_actions  # noqa: E402
from .art import anim_ms, ART  # noqa: E402
from .dashboard import _game_store_id, _visible_games, mark_duplicates  # noqa: E402
from ..features import has  # noqa: E402
from .friends import (_ts, FRIENDS, FRIENDS_ARGS, PlayTogetherForm, playing_now,  # noqa: E402
    PRESENCE_AGE, PRESENCE_ARGS, source_of)
from .gameinfo import can_quick_play, is_installed  # noqa: E402
from .jobs import _CLI_MEMO, cli_json  # noqa: E402
from .category import (BROWSE_TAB, CategoryHub, CategoryPage, CategoryTabs, GAMES_TAB,  # noqa: E402
    NO_GAMES)
from .letters import first_by_letter, LetterJump  # noqa: E402
from .library import (featured_games, HomeView, KeepPlace, LibraryView, ListView,
    surprise_pick, vibe_pools)  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .setup import found_counts  # noqa: E402
from .shelfedit import ShelfForm  # noqa: E402
from .theatre import _search_norm  # noqa: E402
from .tiles import GameTile  # noqa: E402
from .widgets import (amp, FlowLayout, icon_button, label, SegmentedControl,  # noqa: E402
    set_glyph_icon)
from .popover import Popover  # noqa: E402
from .topbar import CollectionChip, CollectionLookPicker  # noqa: E402
