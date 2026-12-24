"""The Home dashboard page: the widgets on their grid, customising and layouts."""

import time
from contextlib import contextmanager
from datetime import datetime

from PyQt6.QtCore import pyqtSignal, QEvent, Qt, QTimer
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QPushButton,
    QRadioButton, QStyle, QToolButton, QVBoxLayout, QWidget)

from nexus import smart
from nexus.dupes import DUP_ORDER, mark_duplicates  # noqa: F401  (one rule, CLI too)
from nexus.features import has

from .common import alive
from .layouts import (dash_preset, HomeHistory, HomeSnap, layout_for, MAX_LAYOUTS, MY_HOME,
    OLD_HOME, PRESET_DENSITY, PRESET_LABELS, PROMPT_MAX)
from .grid_flow import drop_before
from .home_feed import HomeFeed, today  # noqa: F401
from .widget_spec import dash_tables, OPTION_BAR, SPEC, SPECS, WidgetSpec  # noqa: F401
from .theme import G, scaled, SP
from .dash_base import DASH_DENSITY, DashWidget, DENSITY_LABELS, GlyphBadge, SIZE_LABELS
from .dash_feeds import DealsWidget, FriendsWidget, NewsWidget
from .dash_play import PickWidget, SaveWidget, WeekWidget
from .dash_shelves import (CollectionsWidget, FavouritesWidget, InstalledWidget, SmartShelfWidget,
    UpdatesWidget)
from .dash_stage import StageWidget
from .dash_system import SystemWidget
from .home_layout import (_dash_options, _dash_shelf, ADD_END, ADD_KEEP, dash_add, dash_cols,
    dash_grid, dash_move, dash_normalize, DASH_OPTIONS, dash_shelf_label, DASH_SIZES, DASH_SPAN,
    fed, FED_BY)
from .dash_base import _game_store_id, _visible_games, ClickRow, game_row, open_url  # noqa: F401
from .dash_feeds import WishTile  # noqa: F401
from .dash_stage import StageArt  # noqa: F401
from .home_facts import (last_unlock, pick_note, SAVE_EMPTY, save_rows,  # noqa: F401
    system_badge, system_status, widgets_say)  # noqa: F401
from .home_layout import (DASH_BG_LABELS, dash_default, DASH_DEFAULT_SIZE,  # noqa: F401
    dash_kind_defaults, DASH_KINDS, DASH_MERGED, DASH_MERGED_SHOWN, dash_pack,
    DASH_PLACE_AFTER, dash_place_first, DASH_ROWS, DASH_STYLE_LABELS, DASH_VERSION,
    FORYOU_FEEDS, stage_height)  # noqa: F401


DOCKED_3 = 1050                         # least Home width for 3 columns beside the panel (w-157)


# --------------------------------------------------------------------------
# Dashboard — the Stage and glanceable widgets on Home, laid out by the user
# --------------------------------------------------------------------------


from .foryou import ForYouWidget  # noqa: E402  (it builds on DashWidget)
from .widget_gallery import DropSlot, MIME as GALLERY_MIME, parse_mime  # noqa: E402
from .insight_widgets import INSIGHT_WIDGETS  # noqa: E402  (so does this)
from .stats_widgets import STATS_WIDGETS  # noqa: E402
from .advent import AdventWidget  # noqa: E402
from .event_widget import EventWidget  # noqa: E402

DASH_WIDGETS = {cls.KIND: cls for cls in (
    StageWidget, SaveWidget, ForYouWidget, FriendsWidget, PickWidget, SystemWidget, NewsWidget,
    InstalledWidget, SmartShelfWidget,
    DealsWidget,
    WeekWidget, *INSIGHT_WIDGETS, *STATS_WIDGETS, AdventWidget, EventWidget, FavouritesWidget, CollectionsWidget,
    UpdatesWidget)}


class StatsAsk(QFrame):
    """The install count ask at the top of Home (w-102), for people who
    upgraded or skipped setup: two equal buttons, then never again. The
    window decides when it shows (MainWindow._sync_stats_ask) and saves the
    answer; this only says which button was pressed."""
    answered = pyqtSignal(bool)
    details = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Card")
        row = QHBoxLayout(self)
        row.setContentsMargins(SP['4'], SP['3'], SP['4'], SP['3'])
        row.setSpacing(SP['3'])
        row.addWidget(GlyphBadge(G['shield'], 'dusk', 32), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(SP['0_5'])
        text.addWidget(label("Count this install anonymously?", "RowTitle", wrap=True))
        text.addWidget(label("At most once a day: the Nexus version, the system and the "
                             "language. No id, no games, no paths. Nothing is sent until you "
                             "say yes.", "Muted", wrap=True))
        row.addLayout(text, 1)
        self.btn_what = QPushButton("What is sent")
        self.btn_what.setObjectName("Ghost")
        self.btn_what.clicked.connect(self.details)
        self.btn_no = QPushButton("Don't")
        self.btn_no.clicked.connect(self._no)
        self.btn_yes = QPushButton("Count me")
        self.btn_yes.clicked.connect(self._yes)
        for b in (self.btn_what, self.btn_no, self.btn_yes):
            row.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        self.btn_no.setMinimumWidth(96)
        self.btn_yes.setMinimumWidth(96)

    def _yes(self):
        self.answered.emit(True)

    def _no(self):
        self.answered.emit(False)


class Dashboard(QWidget):
    """Home's widget grid, the Stage first. Columns follow the window width;
    "Customise" turns on per-widget edit bars (move ←↑↓→, size, hide) and an
    "Add widgets" row for hidden ones — all buttons, so a controller can do
    it too. The layout is saved in library.json."""

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self.feed = HomeFeed(self)                # midnight, hour, insights (w-138)
        self.editing = False
        self.selected: str | None = None          # Customise: the card whose bar shows (w-159)
        self._more: Popover | None = None
        self.widgets: dict[str, DashWidget] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        # The install count ask (w-102): above everything, hidden unless asked.
        self.ask = StatsAsk()
        lay.addWidget(self.ask)                   # in the layout first, then hidden
        self.ask.hide()
        # Customise sits in a slim row under the grid (w-85): the Stage is the
        # top of Home, with no title above it. While customising the button is
        # hidden: the panel docked at Home's right has Done (w-157).
        foot = QHBoxLayout()
        foot.addStretch()
        self.density = 'comfortable'
        self.btn_edit = QPushButton("Customise")
        self.btn_edit.setObjectName("Ghost")
        self.btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.btn_edit, G['customise'], 16)
        self.btn_edit.clicked.connect(lambda: self.set_editing(True))
        foot.addWidget(self.btn_edit)
        self.history = HomeHistory()              # Undo (w-157)
        # Switch by time: checked when Home shows (go), at most once a minute.
        self.clock = datetime.now
        self.mono = time.monotonic
        self._time_at: float | None = None
        self._last_match: str | None = None
        self.grid = MasonryLayout()               # the Packed grid (w-154)
        self.grid.set_spacing(SP['4'], SP['5'])
        lay.addLayout(self.grid)
        lay.addLayout(foot)
        self._cols = 0
        self._laid_editing = False                # the editing flag the last relayout used
        self._laying = False                      # inside relayout (w-101)
        self._relayout_pending = False            # ... and asked for another
        self._cols_timer = QTimer(self)           # a column check for the next pass
        self._cols_timer.setSingleShot(True)
        self._cols_timer.setInterval(0)
        self._cols_timer.timeout.connect(self._check_cols)
        self._view = getattr(hub, 'homeview', None)
        self._skipped: set | None = None          # what the last relayout left out
        for kind, cls in DASH_WIDGETS.items():
            w = cls()
            w.setParent(self)                 # never a window of its own, even unplaced
            w.hide()
            w.go.connect(hub.go)
            w.edit.connect(self._edit)
            w.pressed.connect(self.select)
            self.widgets[kind] = w
        for w in self.widgets.values():
            w.bind(hub)
        self.foryou.attach(self, self.stage)
        self.stage.moved.connect(self._stage_moved)
        # Customise Home (w-92, w-157): the panel docked at Home's right, built
        # after the cards so Tab goes from them into it. It has a parent from
        # the start; the window moves it beside the scroll area (HomePage).
        self.panel = CustomisePanel(self)
        self.panel.hide()
        self.layouts_bar = self.panel.layouts_bar
        self.gallery = self.panel.gallery                 # the Widgets tab (w-158)
        # Dragging a gallery tile onto Home (w-158): one dashed slot card, built
        # once, laid out by the grid where the flow would put the widget.
        self.setAcceptDrops(True)
        self.drop_slot = DropSlot(self)
        self.drop_slot.hide()
        self._drop: tuple | None = None           # (kind, size, before id or None)
        self._drop_base = None                    # Home's placement without the slot
        self._scroll_dir = 0
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(30)
        self._scroll_timer.timeout.connect(self._autoscroll)
        self.add_row_host = self.gallery                  # its old name (tests)
        self.gallery.add.connect(lambda k, z: self.add_widget(k, z))
        self.gallery.reveal.connect(self.reveal)
        self.gallery.settings.connect(lambda: self.hub._open_settings('accounts', 'deals'))
        # Previews render only while the Widgets tab shows (w-158).
        self.panel.tab.connect(lambda k: self.gallery.cache.pause(k != 'widgets'))
        bar = self.layouts_bar
        bar.preset.connect(self.pick_preset)
        bar.switch.connect(self.switch_layout)
        bar.save_as.connect(self._save_as)
        bar.adopt_old.connect(self.adopt_old_home)
        bar.rename.connect(self._rename)
        bar.delete.connect(self._delete)
        bar.edit_rule.connect(self._edit_rule)
        bar.density.connect(self._pick_density)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self.panel.undo.connect(self.undo)
        self.panel.reset.connect(self._reset)
        self.panel.done.connect(self._done)
        self.panel.folded.connect(self._panel_folded)
        self.set_density(getattr(hub.prefs, 'density', 'comfortable'))
        self.panel.hide()
        if self._view is not None:
            # Last, once everything it reads exists: the view's size, not
            # ours, sets the columns (w-101).
            self._view.installEventFilter(self)

    def insights_consumers(self) -> set:
        """The shown widgets that read the insights payload."""
        # Pick for me reads the payload only in style 'today' (w-164).
        shown = {i['id'] for i in self.items if not i['hidden']
                 and (i['id'] != 'pick' or i.get('style') == 'today')}
        return FED_BY.get('insights', set()) & shown

    @property
    def stage(self) -> StageWidget:
        return self.widgets['stage']

    @property
    def foryou(self) -> 'ForYouWidget':
        return self.widgets['foryou']

    def _stage_moved(self):
        """For you now never shows the Stage's game: ask again. Your save
        follows the Stage; Pick for me says what's on it (w-91)."""
        update = getattr(self.hub, 'dash_update', None)
        if update is not None:
            update('foryou')
        self.refresh(['save', 'pick'])

    @property
    def items(self):
        return self.hub.prefs.dashboard

    def _skip(self):
        """Shelf widgets with nothing in them stay out of the layout (except
        while editing, so they can still be arranged)."""
        if self.editing:
            return set()
        return {k for k, w in self.widgets.items() if not w.has_content(self.hub)}

    # ---- data ----
    def refresh(self, kinds=None):
        if kinds is not None:
            kinds = fed(kinds)                   # what the feeds say moved with them
        self.feed.ask(kinds)                     # ask first: the answer is there for the fill
        for k, w in self.widgets.items():
            if kinds is None or k in kinds:
                it = next((i for i in self.items if i['id'] == k), None)
                w.size_ = it['size'] if it else 'small'
                w.options = _dash_options(k, it or {})
                if it and not it['hidden']:
                    w.fill(self.hub)
        if kinds is not None and set(kinds) <= {'friends', 'stage', 'foryou', 'save', 'pick'}:
            # Presence ticks and every page or focus change ask for Friends
            # playing now, a game starting or quitting for the Stage: lay
            # out again only when one comes or goes.
            if self._skip() != self._skipped:
                self.relayout(force=True)
        elif kinds is None or {'stage', 'friends', 'installed', 'smart', 'favourites',
                               'collections', 'updates', 'deals'} & set(kinds):
            self.relayout(force=True)
        elif 'foryou' in kinds and self._skip() != self._skipped:
            self.relayout(force=True)            # the Strip came or went
        elif fed(['insights']) & set(kinds) and self._skip() != self._skipped:
            self.relayout(force=True)            # an insight widget came or went (w-139)
        self.foryou.sync_pill()
        if self.editing and (kinds is None or 'insights' in kinds):
            self._sync_gallery()                 # Recommended reads the payload (w-158)

    # ---- layout ----
    # Columns come from the width Home's scroll area offers, never from our
    # own width (w-101). The scroll area makes us as wide as its viewport or
    # our minimum, whichever is more, and the vertical bar comes and goes
    # with our height: both follow the column count. Near a breakpoint one
    # column came out wide enough for two and two narrow enough for one, and
    # resizeEvent -> relayout flipped them forever on the UI thread.
    def avail_width(self) -> int:
        """Home's width for the grid: the scroll area as if the vertical bar
        were always there, less the page margins. Nothing in the grid moves it."""
        view = self._view
        host = view.widget() if view is not None else None
        if host is None or not host.isAncestorOf(self):
            return self.width()
        w = view.maximumViewportSize().width()
        bar = view.verticalScrollBar()
        if view.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded and \
                not view.style().styleHint(QStyle.StyleHint.SH_ScrollBar_Transient, None, bar):
            w -= bar.sizeHint().width()
        m = host.layout().contentsMargins() if host.layout() is not None else None
        if m is not None:
            w -= m.left() + m.right()
        return w if w > 0 else self.width()

    def cols_width(self) -> int:
        """The width the column count comes from: Home's, plus the dock while
        customising, so opening the panel does not drop a column. The dock's
        width is a constant of its state, never a measured size (w-101)."""
        w = self.avail_width()
        docked = self.editing and self._view is not None \
            and self.panel.parentWidget() is not self
        # Three cards still fit (edit bars set their least width) down to
        # DOCKED_3 px beside the panel; narrower, Home counts what it has.
        return w + self.panel.dock_width() if docked and w >= scaled(DOCKED_3) else w

    def eventFilter(self, obj, ev):
        if obj is self._view:
            if ev.type() == QEvent.Type.Resize:
                self._check_cols()
            elif ev.type() == QEvent.Type.StyleChange:
                # Size (Appearance) moves the bar and margins without a
                # resize: look again once the restyle is done.
                self._cols_timer.start()
        return False

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._check_cols()

    def _check_cols(self):
        if not self._relayout_pending and dash_cols(max(self.cols_width(), 1)) == self._cols:
            return
        if self._laying:
            # A resize that relayout itself caused: look again on the next
            # pass rather than lay out inside a layout.
            self._cols_timer.start()
            return
        self.relayout()

    def relayout(self, force=False):
        if self._laying:
            self._relayout_pending = True
            self._cols_timer.start()
            return
        self._laying, self._relayout_pending = True, False
        try:
            self._relayout()
        finally:
            self._laying = False

    def _relayout(self):
        cols = dash_cols(max(self.cols_width(), 1))
        self._cols = cols
        self._laid_editing = self.editing
        self._skipped = self._skip()
        placed = dash_grid(self.items, cols, self._skipped)
        on = {k for k, *_ in placed}
        cards = []
        for k, r, c, span, rows in placed:
            it = next(i for i in self.items if i['id'] == k)
            self.widgets[k].options = _dash_options(k, it)
            self.widgets[k].selected = self.editing and k == self.selected
            self.widgets[k].set_editing(self.editing, it['size'], None if 'shelf' not in it
                                        else dash_shelf_label(self.hub, it['shelf']))
            cards.append((k, self.widgets[k], min(DASH_SPAN.get(it['size'], 1), cols),
                          self.widgets[k].grows, 0, it['size'] == 'tall', k == 'stage'))
        if self._drop is not None and self.editing:
            kind, size, before = self._drop
            cards = [c for c in cards if c[0] != kind]
            at = next((n for n, c in enumerate(cards) if c[0] == before), len(cards))
            cards.insert(at, ('_drop', self.drop_slot, min(DASH_SPAN.get(size, 1), cols), False, 0,
                              size == 'tall', False))
        # dash_grid walks the list, so cards are in reading order for grid_flow.
        self.grid.set_cards(cols, cards)
        dragged = self._drop[0] if self._drop is not None and self.editing else None
        for k, w in self.widgets.items():
            w.setVisible(k in on and k != dragged)
        self.drop_slot.setVisible(dragged is not None)
        self._sync_gallery()
        self.foryou.sync_pill(cols)

    @property
    def placed(self):
        """Where the Packed grid put each card (grid_flow.Placed, px from the
        grid's top)."""
        return self.grid.placed

    def _sync_gallery(self):
        """The gallery follows Home while customising: ticks, sizes, counts,
        the selected card and what to recommend (hidden widgets that have a
        reason in data already in hand)."""
        if not self.editing:
            return
        g = self.gallery
        g.sync(self.items)
        hidden = {i['id'] for i in self.items if i.get('hidden')} | \
            (set(self.widgets) - {i['id'] for i in self.items})
        reasons = {}
        for k in hidden:
            try:
                reasons[k] = self.widgets[k].why(self.hub)
            except Exception:                      # a reason is a nicety: never break Home
                reasons[k] = ''
        g.set_reasons(reasons)
        needs = {}
        for k, w in self.widgets.items():
            try:
                needs[k] = w.needs_note(self.hub)
            except Exception:                      # a note is a nicety: never break Home
                needs[k] = ''
        g.set_needs(needs)
        g.set_selected(self.selected)

    # ---- adding (w-158) ----
    def add_widget(self, kind: str, size: str, before=ADD_KEEP):
        """The gallery adds `kind` at `size` (its saved place, or `before` a
        card, or ADD_END): one Undo step. The new card is selected and Home
        scrolls to it; the focus stays where it was (the tile, now ticked)."""
        if kind not in self.widgets:
            return
        with self._undoable():
            self.hub.prefs.dashboard = dash_add(self.items, kind, size, before)
            self.refresh([kind])
            self.relayout(force=True)
            self.hub.prefs.save()
        self.select(kind)
        self._scroll_to(kind)

    # ---- dropping a gallery tile on Home (w-158) ----
    @staticmethod
    def _drag_widget(ev):
        md = ev.mimeData()
        if md is None or not md.hasFormat(GALLERY_MIME):
            return None
        return parse_mime(bytes(md.data(GALLERY_MIME)).decode('utf-8', 'replace'))

    def dragEnterEvent(self, ev):
        got = self._drag_widget(ev) if self.editing else None
        if got is None:
            ev.ignore()
            return
        ev.acceptProposedAction()
        self.drop_slot.set_widget(*got)

    def _drop_target(self, kind: str, pos) -> str | None:
        """The card a drop at `pos` (our coordinates) goes before, from the
        last placement; the slot and the dragged widget never count."""
        gr = self.grid.geometry()
        cols = max(1, self.grid._cols)                # the columns `placed` was laid out on
        gap = self.grid.horizontalSpacing()
        colw = (gr.width() - (cols - 1) * gap) / cols
        # From Home as it was before the slot came in: the slot's own room
        # would move the target under a resting pointer (and back, forever).
        if self._drop_base is None:
            self._drop_base = [p for p in self.placed if p.id != '_drop']
        return drop_before(self._drop_base, cols, colw, gap, pos.x() - gr.x(), pos.y() - gr.y(),
                           skip=(kind, '_drop'))

    def dragMoveEvent(self, ev):
        got = self._drag_widget(ev) if self.editing else None
        if got is None:
            ev.ignore()
            return
        ev.acceptProposedAction()
        kind, size = got
        pos = ev.position().toPoint()
        before = self._drop_target(kind, pos)
        if self._drop != (kind, size, before):            # lay out only when the target moves
            self._drop = (kind, size, before)
            self.drop_slot.set_widget(kind, size)
            self.relayout(force=True)
        self._edge_scroll(pos)

    def dragLeaveEvent(self, ev):
        self._clear_drop()
        ev.accept()

    def dropEvent(self, ev):
        got = self._drag_widget(ev) if self.editing else None
        if got is None:
            self._clear_drop()
            ev.ignore()
            return
        kind, size = got
        before = self._drop[2] if self._drop is not None and self._drop[:2] == got \
            else self._drop_target(kind, ev.position().toPoint())
        ev.acceptProposedAction()
        self._drop = self._drop_base = None
        self._scroll_timer.stop()
        self.drop_slot.hide()
        self.add_widget(kind, size, ADD_END if before is None else before)

    def _clear_drop(self):
        self._scroll_timer.stop()
        self._drop_base = None
        if self._drop is not None:
            self._drop = None
            self.relayout(force=True)
        self.drop_slot.hide()

    def _edge_scroll(self, pos):
        """Near the top or bottom of Home's view, scroll it while dragging."""
        view = self._view
        if view is None or not hasattr(view, 'viewport'):
            return
        y = self.mapTo(view.viewport(), pos).y() if view.viewport().isAncestorOf(self) else -1
        edge = scaled(48)
        h = view.viewport().height()
        self._scroll_dir = -1 if 0 <= y < edge else 1 if h - edge < y <= h else 0
        if self._scroll_dir and not self._scroll_timer.isActive():
            self._scroll_timer.start()
        elif not self._scroll_dir:
            self._scroll_timer.stop()

    def _autoscroll(self):
        view = self._view
        if not self._scroll_dir or view is None or self._drop is None:
            self._scroll_timer.stop()
            return
        bar = view.verticalScrollBar()
        bar.setValue(bar.value() + self._scroll_dir * scaled(18))

    def reveal(self, kind: str):
        """An on-Home tile: select its card and scroll Home to it."""
        self.select(kind)
        self._scroll_to(kind)

    def _scroll_to(self, kind: str):
        w = self.widgets.get(kind)
        view = self._view
        if w is None or view is None or not w.isVisibleTo(self):
            return
        if hasattr(view, 'ensureWidgetVisible') and view.widget() is not None \
                and view.widget().isAncestorOf(w):
            view.ensureWidgetVisible(w, 0, SP['6'])

    # ---- editing ----
    def set_editing(self, on: bool):
        self.foryou.close_list()
        f = QApplication.focusWidget()
        if not on:
            if f is not None and self.panel.isAncestorOf(f):
                self.btn_edit.show()
                self.btn_edit.setFocus(Qt.FocusReason.OtherFocusReason)   # before the panel hides
        elif f is None or f is self.btn_edit or self.isAncestorOf(f):
            f = self.btn_edit                  # it is about to hide: focus goes to the panel
        self.editing = on
        self.selected = None
        self.more_menu.close_popover(restore=False)
        if on:
            self.history.clear()
            self.panel.open()
            self.feed.ask_once()                  # Recommended reads the payload (w-158)
            self.panel.set_can_undo(False)
            self._sync_layouts()
            self.layouts_bar.set_density(self.density)
        self.panel.setVisible(on)
        if on and f is self.btn_edit:             # into the panel before the button hides (w-60)
            self.panel.default_focus().setFocus(Qt.FocusReason.OtherFocusReason)
        self.btn_edit.setVisible(not on)
        self._settle()
        if self._laid_editing != on:              # the view's resize may have laid out already
            self.relayout(force=True)
        if on:
            self._sync_gallery()
            self.gallery.cache.pause(False)       # the panel opens on Widgets
            self.gallery.open()                   # previews: missing or stale ones, lazily
        else:
            self.gallery.stop()
            self.hub.prefs.save()

    def _settle(self):
        """Give Home's page its new layout now, so the view has its new size
        and the column check runs once, not a frame later."""
        page = self.panel.parentWidget()
        if page is not None and page is not self and page.layout() is not None:
            page.layout().activate()

    def _panel_folded(self, _on: bool):
        self._settle()
        self._sync_sub()

    def _done(self):
        self.set_editing(False)

    # ---- undo (w-157) ----
    def _snap(self) -> HomeSnap:
        pr = self.hub.prefs
        return HomeSnap(tuple(dict(i) for i in self.items), self.density, pr.active, pr.base,
                        getattr(pr, 'preset', None))

    @contextmanager
    def _undoable(self):
        """A change to Home: the state before it is kept for Undo, unless
        nothing changed."""
        before = self._snap()
        try:
            yield
        finally:
            if self._snap() != before:
                self.history.push(before)
                self.panel.set_can_undo(True)

    def undo(self):
        """Take back the last change: items, density and the layout and preset
        Home was on. The "Before ..." layout a preset saved stays."""
        snap = self.history.pop()
        if snap is None:
            return
        pr = self.hub.prefs
        pr.active = snap.active if pr.layout(snap.active) is not None else None
        pr.base = snap.base if pr.layout(snap.base) is not None else None
        pr.preset = snap.preset
        self.apply_layout([dict(i) for i in snap.items], snap.density)
        self._sync_layouts()
        self.panel.set_can_undo(self.history.can_undo())

    def _sync_sub(self):
        pr = self.hub.prefs
        where = pr.active if pr.layout(pr.active) is not None \
            else PRESET_LABELS.get(getattr(pr, 'preset', None), "Your Home")
        self.panel.set_sub(f"{where} · {DENSITY_LABELS[self.density]}")

    # ---- the on-card bar (w-159) ----
    def select(self, kind: str | None):
        """Customise: this card's bar shows, no other. Not an edit (no Undo)."""
        if not self.editing or kind == self.selected or (kind is not None and kind not in self.widgets):
            return
        self.selected = kind
        if self.more_menu.isVisible():
            self.more_menu.close_popover(restore=False)
        self.relayout(force=True)

    def _focus_changed(self, _old, new):
        """Pad and keyboard: focus landing inside a card selects it (the menu's own widgets don't)."""
        if not self.editing or new is None or self._more is not None and self._more.isAncestorOf(new):
            return
        for k, w in self.widgets.items():
            if w.isVisible() and w.isAncestorOf(new):
                self.select(k)
                return

    @property
    def more_menu(self) -> 'Popover':
        if self._more is None:
            self._more = Popover(getattr(self.hub, 'desk', None) or self, 260)
        return self._more

    def _open_more(self, kind: str):
        """The More menu of a card: Style and Background radios, Size radios,
        its smart shelf, Hide. Every pick is one `_edit` (so one Undo step)."""
        w = self.widgets[kind]
        it = next(i for i in self.items if i['id'] == kind)
        pop = self.more_menu
        clear_layout(pop.body)
        card = pop.card
        for g in card.findChildren(QButtonGroup):
            g.deleteLater()

        def radios(head, action, pairs, cur):
            pop.body.addWidget(label(head, "SectionKicker"))
            group = QButtonGroup(card)                     # one choice each, not one for the card
            for value, text in pairs:
                r = QRadioButton(text, card)
                group.addButton(r)
                r.setChecked(value == cur)
                r.toggled.connect(lambda on, a=f"{action}={value}": on and self._edit(kind, a))
                pop.body.addWidget(r)
        for key, (prefix, _tip) in OPTION_BAR.items():
            pairs = SPEC[kind].options.get(key)
            if pairs is not None:
                radios({'style': "STYLE", 'bg': "BACKGROUND"}.get(key, prefix.upper()), key, pairs,
                       it.get(key) if it.get(key) in dict(pairs) else pairs[0][0])
        sizes = DASH_SIZES.get(kind, ('small',))
        if len(sizes) > 1:
            radios("SIZE", 'size', [(z, SIZE_LABELS[z]) for z in sizes], it['size'])
        if w.shelf_label is not None:
            b = QPushButton(f"Shelf: {w.shelf_label}", card)
            b.setObjectName("Ghost")
            b.setToolTip("Change which smart shelf this shows")
            b.clicked.connect(lambda _=False: (self._edit(kind, 'shelf'), self._open_more(kind)))
            pop.body.addWidget(b)
        hide = QPushButton("Hide this widget", card)
        hide.setObjectName("Ghost")
        set_glyph_icon(hide, G['eye_off'], 14)
        hide.clicked.connect(lambda _=False: (pop.close_popover(restore=False), self._edit(kind, 'hide')))
        pop.body.addWidget(hide)
        pop.open_at(w.btn_more)

    def _edit(self, kind, action):
        if action == 'more':
            self._open_more(kind)
            return
        with self._undoable():
            self._edit_now(kind, action)
        if action == 'hide' and self.selected == kind:
            self.selected = None
            self.relayout(force=True)

    def _edit_now(self, kind, action):
        items = self.items
        if action in ('left', 'right', 'up', 'down'):
            new = dash_move(items, kind, action, self._cols, self._skip(), self.placed)
        else:
            new = [dict(i) for i in items]
            it = next(i for i in new if i['id'] == kind)
            action, _, value = action.partition('=')          # 'style=number': that value, not the next
            if action == 'size':
                sizes = DASH_SIZES[kind]
                it['size'] = value if value in sizes else sizes[(sizes.index(it['size']) + 1) % len(sizes)]
            elif action == 'shelf':
                rules = [r for r in smart.WIDGET_RULES if r != 'linux' or has('proton')] + \
                    [smart.USER + s['id'] for s in self.hub.prefs.user_shelves()]   # w-51
                cur = _dash_shelf(it.get('shelf'))
                it['shelf'] = rules[(rules.index(cur) + 1) % len(rules)] if cur in rules \
                    else rules[0]
            elif action in OPTION_BAR:
                vals = DASH_OPTIONS[kind][action]
                cur = it.get(action) if it.get(action) in vals else vals[0]
                nxt = value if value in vals else vals[(vals.index(cur) + 1) % len(vals)]
                if action == 'bg':
                    slug = self.stage.art.game.get('slug')
                    if nxt == 'pinned' and not slug:      # nothing shown to pin: skip it
                        nxt = vals[(vals.index(nxt) + 1) % len(vals)]
                    if nxt == 'pinned':
                        it['pin'] = slug                  # Pinned art pins the game shown
                    else:
                        it.pop('pin', None)
                it[action] = nxt
            elif action == 'hide':
                it['hidden'] = True
            elif action == 'show':
                it['hidden'] = False
        self.hub.prefs.dashboard = new
        self.refresh([kind]) if action in ('size', 'show', 'shelf', *OPTION_BAR) else None
        self.relayout(force=True)
        self.hub.prefs.save()
        # Keep the controller's focus on the widget that moved.
        w = self.widgets.get(kind)
        btn = getattr(w, f'btn_{action}', None) if action in OPTION_BAR else None
        if btn is not None and btn.isVisibleTo(w):
            QTimer.singleShot(0, lambda: alive(btn) and focus_and_reveal(btn))
        if w is not None and w.isVisible() and action in ('left', 'right', 'up', 'down'):
            btn = next((b for b in w.editbar.findChildren(QToolButton)
                        if b.toolTip().lower().endswith(action)), None)
            QTimer.singleShot(0, lambda: btn and alive(btn) and focus_and_reveal(btn))

    def set_density(self, name: str):
        """Comfortable or Compact (DASH_DENSITY): Home's grid, cards, Stage
        and margins only; the Library's shelves and other pages keep theirs."""
        self.density = name if name in DASH_DENSITY else 'comfortable'
        d = DASH_DENSITY[self.density]
        self.grid.set_spacing(d['grid_h'], d['grid_v'])
        for w in self.widgets.values():
            w.set_density(d)
        view = getattr(self.hub, 'homeview', None)
        if view is not None and getattr(view, 'mode', None) == 'home':
            view.lay.setContentsMargins(d['home_side'], d['home_top'], d['home_side'], SP['6'])
        self.layouts_bar.set_density(self.density)
        self._sync_sub()

    def _pick_density(self, name: str):
        """The panel's Density switch."""
        with self._undoable():
            self.hub.prefs.density = name
            self.set_density(name)
            self.hub.prefs.save()

    def _reset(self):
        """The preset Home last started from, with its density (Cinematic when
        none was picked). Undo brings the old Home back."""
        pr = self.hub.prefs
        key = pr.preset if getattr(pr, 'preset', None) in PRESET_LABELS else 'cinematic'
        with self._undoable():
            self.apply_layout(dash_preset(key), PRESET_DENSITY.get(key))

    # ---- presets and saved layouts (w-92) ----
    def layouts_view(self, note: str = '') -> 'LayoutsView':
        pr = self.hub.prefs
        names = [lt['name'] for lt in pr.layouts]
        return LayoutsView([dict(lt) for lt in pr.layouts],
                           names.index(pr.active) if pr.active in names else None,
                           pr.old_home() is not None, note,
                           pr.preset if pr.preset in PRESET_LABELS else None)

    def _sync_layouts(self, note: str = ''):
        if self.editing:
            self.layouts_bar.show_view(self.layouts_view(note))
        self._sync_sub()

    def _focus_aside(self) -> QWidget:
        """Where focus goes when the widget that had it leaves Home: the
        panel's tab while customising, else the Customise button."""
        return self.panel.default_focus() if self.editing else self.btn_edit

    def apply_layout(self, layout, density: str | None = None):
        """Home shows `layout` (a saved layout's name, or a list of items)
        and its density when it has one. Every widget is already built: the
        ones whose size, hidden flag or options changed are filled again and
        the grid is laid out once more. Callers set prefs.active first (a
        save writes the items through to it)."""
        pr = self.hub.prefs
        if isinstance(layout, str):
            lt = pr.layout(layout)
            if lt is None:
                return
            layout, density = lt['items'], lt.get('density', density)
        new = dash_normalize([dict(i) for i in layout])
        old = {i['id']: i for i in self.items}
        changed = [i['id'] for i in new if old.get(i['id']) != i]
        f = QApplication.focusWidget()
        gone = [self.widgets[i['id']] for i in new if i['hidden'] and i['id'] in self.widgets]
        if f is not None and any(w.isAncestorOf(f) for w in gone):
            self._focus_aside().setFocus(Qt.FocusReason.OtherFocusReason)   # before it hides
        self.stage.clear_pick()
        pr.dashboard = new
        if density in DASH_DENSITY and density != self.density:
            pr.density = density
            self.set_density(density)
        if changed:
            self.refresh(changed)
        self.relayout(force=True)
        pr.save()

    def _note_full(self):
        self._sync_layouts(f"{MAX_LAYOUTS} layouts saved. Delete one first, so this Home"
                           " isn't lost.")

    def _refocus(self, w):
        QTimer.singleShot(0, lambda: alive(w) and w.isVisible() and focus_and_reveal(w))

    def _chip_of(self, name):
        names = [lt['name'] for lt in self.hub.prefs.layouts]
        btns = self.layouts_bar.layout_btns
        i = names.index(name) if name in names else None
        return btns[i] if i is not None and i < len(btns) else None

    def pick_preset(self, key: str):
        """Start from a preset; what Home showed is saved first."""
        pr = self.hub.prefs
        with self._undoable():
            if pr.keep_current(f"Before {PRESET_LABELS.get(key, key)}") == 'full':
                self._note_full()
                return
            pr.active = pr.base = None
            pr.preset = key
            self.apply_layout(dash_preset(key), PRESET_DENSITY.get(key))
        self._sync_layouts()
        self._refocus(self.layouts_bar.preset_btns.get(key))

    def switch_layout(self, index: int):
        """A layout chip: Home shows that layout; focus stays on the chip."""
        pr = self.hub.prefs
        if not 0 <= index < len(pr.layouts):
            return
        name = pr.layouts[index]['name']
        if name != pr.active:
            with self._undoable():
                pr.write_through()
                pr.active = pr.base = name
                self.apply_layout(name)
        self._sync_layouts()
        self._refocus(self._chip_of(name))

    def _save_as(self):
        def done(name):
            lt = self.hub.prefs.save_as(name)
            if lt is None:
                self._note_full()
                return
            self._sync_layouts()
            self._refocus(self._chip_of(lt['name']))
        self.hub.modal.prompt("Save as a layout", '', "Save", done, max_len=PROMPT_MAX,
                              text="Saves what Home shows now: widgets, sizes, styles and"
                                   " density.")

    def adopt_old_home(self):
        """My old Home: the layout an older Nexus saved, as a layout (once)."""
        pr = self.hub.prefs
        raw = pr.old_home()
        if raw is None:
            return
        with self._undoable():
            if pr.keep_current(f"Before {OLD_HOME}") == 'full':
                self._note_full()
                return
            lt = pr.add_layout(OLD_HOME, dash_normalize(raw, version=1), save=False)
            if lt is None:
                self._note_full()
                return
            pr.v1_taken = True
            pr.active = pr.base = lt['name']
            self.apply_layout(lt['name'])
        self._sync_layouts()
        self._refocus(self._chip_of(lt['name']))

    def _rename(self):
        pr = self.hub.prefs
        name = pr.active
        if pr.layout(name) is None:
            return

        def done(new):
            got = pr.rename_layout(name, new)
            if got:
                self.history.rename(name, got)           # Undo follows the new name
            self._sync_layouts()
            if got:
                self._refocus(self.layouts_bar.btn_rename)
        self.hub.modal.prompt("Rename layout", name, "Rename", done, max_len=PROMPT_MAX)

    def _delete(self):
        pr = self.hub.prefs
        lt = pr.layout(pr.active)
        if lt is None:
            return
        name = lt['name']

        def done():
            pr.delete_layout(name)
            self.history.clear()               # no step may point at the layout that is gone
            self.panel.set_can_undo(False)
            self._sync_layouts()
        self.hub.modal.ask(f"Delete “{name}”?",
                           "Your Home stays as it is now; only this saved layout goes"
                           + (", with its time rule." if lt.get('rule') else "."),
                           "Delete", done)

    def _edit_rule(self):
        pr = self.hub.prefs
        lt = pr.layout(pr.active)
        if lt is None:
            return
        name, modal = lt['name'], self.hub.modal
        others = [(o['name'], o['rule']) for o in pr.layouts
                  if o is not lt and o.get('rule')]
        body, ok = time_rule_body(lt.get('rule'), others)
        body.changed.connect(modal.refresh)
        body.changed.connect(modal.touched)

        def done(rule):
            pr.set_rule(name, rule)
            self._sync_layouts()
            self._refocus(self.layouts_bar.btn_time)
        modal.open("Switch by time", body, "Save", lambda: done(body.rule()),
                   glyph=G['clock'], sub=f"Home switches to “{name}”", can_submit=ok,
                   extra=("Remove rule", G['close'], lambda: done(None))
                   if lt.get('rule') else None, extra_danger=False, focus=body.first())

    def _busy(self) -> bool:
        """Something on top of Home: the clock waits."""
        hub = self.hub
        for name in ('_open_modal', '_open_sheet'):
            fn = getattr(hub, name, None)
            if callable(fn) and fn() is not None:
                return True
        return self.editing or self.foryou.list_open()

    def time_check(self, now: datetime | None = None):
        """Home is showing: switch layouts by time of day. At most once a
        minute, never while customising or with something open on top, and
        only when the matching rule changed since the last look (a layout
        picked by hand sticks until then). Leaving every window goes back
        to the layout last picked by hand (base)."""
        if self._busy():
            return
        mono = self.mono()
        if self._time_at is not None and mono - self._time_at < 60:
            return
        self._time_at = mono
        pr = self.hub.prefs
        match = layout_for(pr.layouts, now or self.clock())
        if match == self._last_match:
            return
        prev, self._last_match = self._last_match, match
        if match is not None:
            if match == pr.active:
                return
            if pr.layout(pr.active) is None:
                # An unnamed Home: keep it as a layout to come back to.
                kept = pr.add_layout(MY_HOME, self.items, self.density, auto=True, save=False)
                if kept is None:
                    return
                pr.base = kept['name']
            pr.write_through()
            pr.active = match
            self.apply_layout(match)
        elif prev is not None and pr.layout(pr.base) is not None and pr.base != pr.active:
            pr.write_through()
            pr.active = pr.base
            self.apply_layout(pr.base)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .input import focus_and_reveal  # noqa: E402
from .customise_panel import CustomisePanel  # noqa: E402
from .popover import Popover  # noqa: E402
from .layouts_bar import LayoutsView, time_rule_body  # noqa: E402
from .widgets import clear_layout, label, MasonryLayout, set_glyph_icon  # noqa: E402
