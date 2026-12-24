"""The library side of the window: building the page, the views, search and
sort, selection, and loading the library from the CLI. Collections, friends and
category pages are mixins of their own (win_collections, win_friends,
win_categories)."""

import json
import random
import time

from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QPushButton, QSlider,
    QStackedWidget, QVBoxLayout, QWidget)

from nexus import categories, facets, facts, net, paths as NX, smart
from nexus.picks import featured_games, surprise_pick, vibe_pools

from .common import alive, COLLECTION_NAMES
from .deal_model import taste as deal_taste
from .theme import G, SP


# The header's scope (prefs.owned_view).
OWN_WORDS = {'installed': "Installed", 'all': "Everything"}
VIEWS = (('grid', G['grid'], "Grid"),
         ('list', G['list'], "List"))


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

    def _see_all(self, chip, sort):
        """A source row's "See all" (Library Shelves, Home): that store's
        category page, or Owned, not installed; All keeps the plain grid."""
        key = 'smart:owned' if chip == 'owned' else categories.from_chip(chip)
        if key is not None and self.open_category(key, sort):
            return
        if self._category_open():
            self.close_category()
        self.go(self.LIBRARY)
        self.search.clear()
        i = self.sort.findData(sort)
        if i >= 0:
            self.sort.setCurrentIndex(i)
        self._scope_to('all' if chip == 'owned' else 'installed')
        self.set_filter(facets.of_key(chip))

    def _show_group(self, game, group: str):
        """The game rail's Collections or Maintenance card (w-145): the
        options sheet with only that group."""
        self._show_menu(game, QPoint(), group=group)

    def _build_library(self):
        self._facts_stamp = None              # (mtime, size) of facts.json last read
        self._facts_idx = facts.read_index()
        self._facets = {}                     # the filter (nexus/facets.py)
        self._lens = None                     # a key laid over it (Play together, a shelf)
        self._facet_pool = []                 # what the panel counts over
        self._sections: list = []             # the grid's headings (facets.sections)
        # Theatre is built by now: its game rail's group cards open the sheet (w-145).
        self.theatre.menu_group.connect(self._show_group)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = StowRow()
        self._lib_bar = bar                     # hidden while a category page shows
        bl = bar.row
        bl.setContentsMargins(SP['5'], SP['4'], SP['5'], 0)
        bl.setSpacing(SP['2'])
        # Soft tags (w-117): how many games show, and what the filter is.
        self.count_label = label("", "SoftTagAccent")
        bl.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.filter_tag = label("", "SoftTag")
        bl.addWidget(self.filter_tag, 0, Qt.AlignmentFlag.AlignVCenter)
        bl.addStretch()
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
        for key, glyph, tip in VIEWS:
            self.view_seg.add(key, glyph=glyph, tip=tip)
        self.view_seg.changed.connect(self.set_view)
        # What the Library is about: what is installed, or everything you own.
        self.own_seg = SegmentedControl('pill', 34)
        for key, text in OWN_WORDS.items():
            self.own_seg.add(key, text)
        self.own_seg.set_current(self.prefs.owned_view, animate=False)
        self.own_seg.changed.connect(self._set_owned_view)
        refresh = icon_button(G['refresh'], "Refresh (Ctrl+R)", 34, "Ghost", round_=True)
        refresh.clicked.connect(self.refresh_library)
        self.btn_refresh = refresh
        dice = icon_button(G['dice'], "Surprise me — pick from what's shown (Ctrl+D)", 34,
                           "Ghost", round_=True)
        dice.clicked.connect(lambda: self.surprise(self._shown_games))
        self.btn_surprise = dice
        dice.hide()                               # w-117: both live in the ⋮ menu
        refresh.hide()
        # Filter: a panel of every value your games have, with counts (w-267),
        # in a popover; the button says how many are on. Tab and the pad's
        # View reach it.
        self.btn_filter = QPushButton("Filter")
        self.btn_filter.setObjectName("FilterButton")
        self.btn_filter.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.btn_filter, G['tune'], 15, 'subtext', hover_role='text')
        self.btn_filter.clicked.connect(self._toggle_filter)
        self.btn_lib_menu = icon_button(G['more'], "More", 34, "Ghost", round_=True)
        self.btn_lib_menu.clicked.connect(self._library_menu)
        # Right-anchored, with the view switch before ⋮: controls that hide
        # per view are on its left, so the switch itself never moves.
        for w in (self.btn_edit_shelf, self.btn_clear_filter, self.own_seg, self.sort,
                  self.btn_filter, self.size_slider, self.view_seg, self.btn_lib_menu):
            bl.addWidget(w)
        lay.addWidget(bar)
        self.own_seg.setVisible(self.prefs.show_owned)
        # A narrow window or the game panel open: these go, in this order; ⋮
        # offers the last two meanwhile.
        bar.gives = [self.filter_tag, self.size_slider, self.count_label,
                     self.sort, self.view_seg]

        self.filter_pop = Popover(self.desk if hasattr(self, 'desk') else page, 520)
        self.filter_pop.closed.connect(self._filter_closed)
        self.facet_panel = FacetPanel(self._facet_chip)
        self.facet_panel.toggled.connect(self._facet_toggled)
        self.facet_panel.reset.connect(self._clear_filter)
        self.facet_panel.close_asked.connect(self.filter_pop.close_popover)
        self.facet_panel.save_asked.connect(self._save_filter)
        self.btn_together = QPushButton("Play together…")      # w-83
        self.btn_together.setObjectName("Ghost")
        self.btn_together.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_together.setToolTip("Pick friends to see the games you all own")
        self.btn_together.clicked.connect(self._together_from_panel)
        self.facet_panel.foot_row.insertWidget(1, self.btn_together)
        self.filter_pop.body.addWidget(self.facet_panel)
        FRIENDS.changed.connect(self._friends_changed)
        # The Library's tabs: Ready · Categories │ the pinned categories
        # (w-100, w-269), on its two views and on a category's page alike.
        # w-118: they ride in the top bar's page_tabs slot while the Library shows.
        self.cat_tabs = CategoryTabs(36)
        self.cat_tabs.wanted = False
        self.cat_tabs.picked.connect(self._cat_tab_picked)
        self.topbar.mount_page_tabs(self.LIBRARY, self.cat_tabs)
        self._grid_view = self.prefs.view         # Ready's: the grid or the list
        self._restore_library_state()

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
        # Ready's foot: a few categories as cards (w-269).
        self.ready_foot = CategoryRow()
        self.ready_foot.opened.connect(self._open_shelf_key)
        self.ready_foot.card_menu.connect(self._smart_menu)
        self.ready_foot.show_all.connect(lambda: self.set_view('home'))
        self.library.set_foot(self.ready_foot)
        self.ready_foot.hide()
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
        # The grid's index on its right: A-Z by name (w-116), else the
        # sections' short names (w-268).
        self.letters = SectionIndex()
        self.letters.jump.connect(self._index_jump)
        self.library.section_changed.connect(self._section_changed)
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
        """The view on screen (a category's page isn't `view`)."""
        return self.views.currentWidget()

    def set_view(self, key, save=True):
        """Ready as the grid or the list, or 'home', the Categories tab.
        The Library always opens on Ready, so only its two are saved."""
        was, self._view = self.view, key if key in self._views else 'grid'
        held = self._page_has_focus()
        ready = self._view != 'home'
        self._lib_bar.want(self.size_slider, self._view == 'grid')
        for w in (self.sort, self.view_seg):
            self._lib_bar.want(w, ready)
        self.btn_filter.setVisible(ready)
        if ready:
            self._grid_view = self._view
            self.view_seg.set_current(self._view)
            if save:
                self.prefs.view = self._view
                self.prefs.save()
        elif self.search.text():
            self.search.clear()                   # it is Ready's, as the filter is
        if not self._category_open():
            self._show_view(held)
            if self.view is not was and self.views.isVisible():
                settle_in(self.view)
        if self._games or save:
            self.apply_filter()

    def _page_has_focus(self) -> bool:
        """The focus is in the Library page, not in the top bar."""
        focus = QApplication.focusWidget()
        return focus is not None and self.views.parentWidget().isAncestorOf(focus)

    def _show_view(self, held: bool):
        """The Library's own view in front. Categories takes the focus itself
        when the page held it (`held`, asked before anything was hidden): Qt
        would give it to a tile, far down the page, and scroll there."""
        take = held and self.view is self.home and self.views.currentWidget() is not self.home
        if take:
            self.home.setFocus()
        self.views.setCurrentWidget(self.view)
        if take:
            self.home.setFocus()

    def _sort_changed(self):
        self.listview.reset_sort()
        self._save_library_state()
        self.apply_filter()
        self.library.verticalScrollBar().setValue(0)      # another order: from its start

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
        self.reload_library()

    def _scope_to(self, key):
        """Installed or Everything, without a refresh."""
        if self.own_seg.current() != key:
            self.own_seg.set_current(key, animate=False)
        if self.prefs.owned_view != key:
            self.prefs.owned_view = key
            self.prefs.save()

    def _set_owned_view(self, key):
        self._scope_to(key)
        self.apply_filter()

    # ---- the filter (w-267, nexus/facets.py, gui/facetpanel.py) ----
    def set_filter(self, state: dict, lens: str | None = None):
        """Filter by `state` (facets.py), with `lens`, a smart key that no
        value stands for (Play together, a shelf of yours), over it."""
        self._facets, self._lens = facets.clean(state), lens
        self._save_library_state()
        if self._view == 'home' and (self._facets or lens):
            self.set_view(self._grid_view, save=False)      # Categories isn't filtered
        else:
            self.apply_filter()

    def _facet_toggled(self, group: str, value: str):
        self.set_filter(facets.toggle(self._facets, group, value), self._lens)

    def _drop_facet(self, group: str, value: str):
        """The value is gone (a collection, your friends): stop filtering by it."""
        if value in self._facets.get(group, ()):
            self.set_filter(facets.drop(self._facets, group, value), self._lens)

    def _facet_chip(self, group: str, value: str, text: str):
        """The panel's own chip for a collection: its look, its menu."""
        if group != 'yours' or not value.startswith(smart.COL):
            return None
        c = CollectionChip(text)
        c.manage.connect(self._manage_collection)
        c.move.connect(self._move_collection)
        return c

    def _feed_filter(self):
        """The panel's counts, over what the scope, the search and the lens leave."""
        self.btn_together.setVisible(bool(FRIENDS.public_ids()))
        self.facet_panel.set_save(self._unsavable())
        self.facet_panel.set_payload(
            facets.panel(self._facet_pool, self._smart_facts(), self._facets,
                         linux=has('proton'), collections=self.prefs.collections), self._facets)
        self.filter_pop.refit()

    def _restore_library_state(self):
        st = self.prefs.library_state
        # Ready reads by when you played, until another order is chosen.
        # Coming from Browse as the first view, no order was on show.
        i = self.sort.findData('played' if self.prefs.view_moved else st.get('sort', 'played'))
        if i >= 0:
            self.sort.blockSignals(True)
            self.sort.setCurrentIndex(i)
            self.sort.blockSignals(False)
        self._facets = facets.from_library_state(st)

    def _save_library_state(self, *_):
        st = {'sort': self.sort.currentData(), 'facets': self._facets,
              'details_w': self.prefs.library_state.get('details_w')}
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
        if self._category_open() and slug not in self.catpage.games \
                and not any(g.get('slug') == slug for g in self.catpage.cat.games):
            self.close_category()
        view = self._shown_view()
        if slug not in getattr(view, 'tiles', {}) and slug not in getattr(view, 'games', {}):
            self.search.clear()
            g = self.game(slug)
            if g is not None and self.prefs.show_owned and not is_installed(g):
                self._scope_to('all')
            self.set_filter({})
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
        if q and self._view == 'home':
            self.set_view(self._grid_view, save=False)      # a search lands on Ready
            return
        ready = self._view != 'home'
        state, lens = (self._facets, self._lens) if ready else ({}, None)
        together = str(lens or '').startswith(smart.FRIENDS_KEY)
        self.btn_clear_filter.setVisible(bool(state or lens))
        self.btn_edit_shelf.setVisible(smart.is_user(lens) or together)
        self.btn_edit_shelf.setToolTip("Change who you play with" if together
                                       else "Edit this shelf")
        in_own, facts_now, linux = self._in_own(), self._smart_facts(), has('proton')
        mine = [g for g in self._games if in_own(g)]
        # Every word of the query, punctuation aside: "witcher 3" finds
        # "The Witcher® 3: Wild Hunt" (Theatre's search matches the same way).
        words = _search_norm(q).split()

        def found(g):
            name = _search_norm(g.get('display_name') or '') + ' ' + g.get('slug', '')
            return all(w in name for w in words)
        pool = [g for g in mine if found(g)] if words else mine
        if lens:
            hit = {g['slug'] for g in self._smart_games(
                lens, [g for g in self._games if not g.get('hidden')])}
            pool = [g for g in pool if g['slug'] in hit]
        self._facet_pool = pool
        games = facets.apply(pool, facts_now, state, linux=linux)
        self._shown_games = games                  # what "Surprise me" picks from here
        target = self.view
        self.views.setCurrentWidget(target)
        games[:] = categories.sort_games(games, self.sort.currentData(), self._smart_facts())
        if self._load_error and not self._games:
            empty = f"Couldn't load the library — {self._load_error}"
        elif not self._loaded:
            empty = "Loading your library…"
        elif self._games and not games:
            empty = "No games match the search or filter."
            if words and self._scope() != 'all' and self.prefs.show_owned \
                    and any(found(g) for g in self._games if not g.get('hidden')):
                empty = "No installed game matches. Everything has one that does."
        else:
            empty = None
        pending = [j for j in self.jobs.jobs if j.kind == 'install' and j.active]
        self._pending_ids = tuple(id(j) for j in pending)
        # "3 of 14" says what a filter left of the scope; without one,
        # "14 of 219" says how much of it all is installed.
        whole = mine if words or state or lens or not self.prefs.show_owned else self._games
        n, total = len(games), len(facets.apply(whole, facts_now, {'show': state.get('show', [])}))
        self.count_label.setText(f"{n} of {total}" if n != total else
                                 f"{n} game{'s' if n != 1 else ''}")
        self._sync_filter_text()
        if self._filter_open():
            self._feed_filter()
        # Avatars on tiles only while friends are what you filter by.
        badge = 'friends' in state.get('yours', ()) or together
        self.library.set_friends_badge(badge)
        self.home.set_friends_badge(badge)
        if isinstance(target, HomeView):            # rows are rebuilt: keep the place
            with KeepPlace(target, scroll=True):
                target.set_games(games, empty, pending)
                if games:
                    target.set_groups(*self._browse_groups(games))
        elif target is self.library:
            self._sections = self._grid_sections(games)
            self._sync_ready_foot(not (words or state or lens) and bool(games))
            target.set_games(games, empty, pending, self._sections)
        else:
            target.set_games(games, empty, pending)
        target.set_jobs(self.jobs)
        target.mark_selected(set(self.selected))
        self._sync_index()
        self._sync_cat_tabs()
        self._refresh_home(empty, pending)
        self._tell_view_moved()

    def _scope(self) -> str:
        """The header's Installed / Everything (Installed while owned games
        are off)."""
        return self.prefs.owned_view if self.prefs.show_owned else 'installed'

    def _in_own(self):
        """The scope as a test on a game."""
        return is_installed if self._scope() == 'installed' else (lambda g: True)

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
from .category import CategoryPage, CategoryTabs  # noqa: E402
from .dash_base import _visible_games  # noqa: E402
from .dashboard import mark_duplicates  # noqa: E402
from .facetpanel import FacetPanel  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .gameinfo import can_quick_play, is_installed  # noqa: E402
from .home_view import HomeView  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .jobs import cli_json  # noqa: E402
from .letters import SectionIndex  # noqa: E402
from .library import KeepPlace, LibraryView, ListView  # noqa: E402
from .motion import settle_in  # noqa: E402
from .popover import Popover  # noqa: E402
from .setup import found_counts  # noqa: E402
from .shelves import CategoryRow  # noqa: E402
from .theatre import _search_norm  # noqa: E402
from .tiles import GameTile  # noqa: E402
from .topbar import CollectionChip  # noqa: E402
from .widgets import icon_button, label, SegmentedControl, set_glyph_icon, StowRow  # noqa: E402
