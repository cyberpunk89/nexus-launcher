"""The main window: construction, the top bar's pages and tabs, appearance,
settings and quitting. Everything else it does lives in its mixins
(win_library, win_nav, win_controller, win_play, win_downloads, win_actions)."""

import os
import time
from datetime import date, datetime
from functools import partial
from pathlib import Path

from PyQt6.QtCore import QEvent, QProcess, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (QApplication, QMainWindow, QSplitter, QSplitterHandle,
    QStackedWidget, QVBoxLayout, QWidget)

from nexus import __version__, events, freebies, gamedb, localdeals, paths as NX, platform, stats
from nexus.features import has
from nexus.platform import profile

from .. import smart, updates
from .common import alive, CONFIG_PATH, has_wishlist, HOME
from .fmt import fmt_size
from .restyle import Restyler
from . import effects, seasons
from .art import ART
from .theme import apply_appearance, EVENT, FS, G, LOOK, normalize_appearance, P, scaled, SP
from .topbar import _TabHandle, TopBar, Wordmark
from .ticket import TicketButton
from .snow import SnowLayer
from .win_categories import CategoriesMixin
from .win_collections import CollectionsMixin
from .win_friends import FriendsMixin
from .win_library import LibraryMixin
from .win_nav import NavigationMixin
from .win_controller import ControllerMixin
from .win_play import PlayMixin
from .win_downloads import DownloadsMixin
from .win_actions import ActionsMixin


class _PageHandle(QSplitterHandle):
    """The line between the pages and Details, painted from the live palette:
    the split is a container, so its stylesheet rule would keep the old
    border colour after a look change (w-111)."""

    def paintEvent(self, ev):
        p = QPainter(self)
        x = self.width() // 2                       # a 1px line in the middle of the handle
        p.fillRect(x, 0, 1, self.height(), QColor(P['border']))
        p.end()


class PageSplitter(QSplitter):
    def createHandle(self):
        return _PageHandle(self.orientation(), self)


class MainWindow(LibraryMixin, CategoriesMixin, CollectionsMixin, FriendsMixin, NavigationMixin,
                 ControllerMixin, PlayMixin, DownloadsMixin, ActionsMixin, QMainWindow):
    """The one window. Its parts live in mixins, one module each: win_library,
    win_categories, win_collections, win_friends, win_nav, win_controller,
    win_play, win_downloads and win_actions; what stays here is construction,
    the top bar, appearance, settings and quitting."""
    (HOME, LIBRARY, SYSTEM, SETTINGS, INSTALL, PROTON, NEWS, DEALS, ARTWORK) = (
        'home', 'library', 'system', 'settings', 'install', 'proton', 'news', 'deals',
        'artwork')

    DOWNLOADS = 'downloads'
    SETUP = 'setup'

    TABS = (HOME, LIBRARY, DEALS, NEWS)          # content tabs; the rest are icons

    # Sections reached by their old page keys: go(ACTIVITY) opens System on
    # Activity, go(UPCOMING) opens Deals on Upcoming.
    ACTIVITY, STORAGE, HEALTH, UPCOMING = 'activity', 'storage', 'health', 'upcoming'
    REPORT = 'report'

    PAGE_ALIASES = {ACTIVITY: (SYSTEM, 'activity'), STORAGE: (SYSTEM, 'storage'),
                    HEALTH: (SYSTEM, 'health'), REPORT: (SYSTEM, 'report'),
                    UPCOMING: (DEALS, 'upcoming'), 'history': (SYSTEM, 'play')}

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Nexus ({platform.PROFILE.title()})" if platform.PROFILE else "Nexus")
        self.setMinimumSize(720, 480)
        self.resize(1180, 760)
        self.config = load_config()
        self._theatre_wanted = False            # --theatre on a first run: after setup
        self.prefs = LibraryPrefs()
        self._events_cat = seasons.SEASONS           # tests swap the catalogue
        self._sync_event()
        self._disks = []
        self._loaded = False
        self._playing: set[str] = set()
        self._launching: dict[str, float] = {}       # slug -> monotonic start
        self._trying: dict[str, str] = {}            # slug -> Proton tried for one run
        self._busy: frozenset[str] = frozenset()     # slugs a job is changing
        self._lib_inflight = self._lib_again = self._steam_resumed = False
        self._handoff_query = self._filter_dirty = False
        self._page_focus = QTimer(self)
        self._page_focus.setSingleShot(True)
        self._page_focus.setInterval(0)
        self._page_focus.timeout.connect(self._focus_new_page)
        # Page history (go_back / go_forward): page ids, and (LIBRARY, 'cat',
        # key) for a category page (w-98, win_nav._place).
        self._back: list[str | tuple] = []
        self._forward: list[str | tuple] = []
        self._lib_retry = QTimer(self)               # the queued follow-up scan
        self._lib_retry.setSingleShot(True)
        self._lib_retry.setInterval(0)
        self._lib_retry.timeout.connect(self.reload_library)
        self._handoff: dict | None = None            # the launch whose window we focus
        self._return_to: dict[str, int] = {}         # slug -> Nexus window to come back to
        self._game_window: dict[str, int] = {}       # slug -> its window, for Resume
        self._session_start: dict[str, datetime] = {}   # play sessions the poll saw start
        self._session_base: dict[str, int] = {}      # play minutes before each
        self._view = 'home'
        self.jobs = JobManager()
        self.jobs.finished.connect(self._job_done)
        self.room = MakeRoom(self)                   # Make room before an install (w-192)
        self.updater = Updater(self)          # a newer Nexus: Health, Settings, the toast
        self.updater.changed.connect(self._update_changed)
        self.jobs.changed.connect(self._jobs_changed)
        self._quitting = False
        self._close_when_idle = False                # quitting once a base save is in (w-186)
        self.tray = None                             # Settings → Background (tray.py)
        self._tray_quit = False
        self._tray_told = False
        self._shown_games: list = []
        self._surprise_recent: list[str] = []
        self._mirror_collections()
        self._quit_deadline = 0.0
        self._quit_timer = QTimer(self)
        self._quit_timer.setInterval(100)
        self._quit_timer.timeout.connect(self._quit_poll)
        self._games: list = []
        self._disk = None
        self._load_error = ''
        self._pending_ids: tuple = ()
        self._health_stale = True
        self._health_problems = (0, 0)
        self.input = install_input_mode(self)
        self.input.changed.connect(self._input_changed)     # hints, and Theatre's auto-leave
        self.input.activity.connect(self._on_activity)
        self._steam_seen = (0.0, False)
        self._install_req: dict[str, float] = {}     # slug -> when Install was pressed
        self._install_query = False
        self._running_query = False
        self._watch_finish: set[str] = set()
        self._ready_at: dict[str, float] = {}      # slug -> when its download/install finished
        self._mine_torrents: list[dict] = []        # the torrents Nexus added, last poll
        self._theatre_rows: list[dict] = []         # Theatre's Downloads rows, last feed
        self._protondb: dict[str, str] = {}             # asked once per session
        self._install_timer = QTimer(self)
        self._install_timer.setInterval(5000)
        self._install_timer.timeout.connect(self._install_tick)

        self._build_shell()
        self._wire_details()
        self._build_pages()
        self._wire_input()
        self._start()

    def _build_shell(self):
        """The window's frame: the two shells (desk and Theatre) over one
        background, the top bar, Steam banner, page stack with the docked
        details panel, the activity strip, overlays and the hint bar."""
        central = GradientBackground()
        self.background = central
        self.intro = None                            # a theme event's intro while it plays
        self._theatre_intros = set()                 # events whose Theatre intro was seen
        # In the window from the start: set last, moving the finished tree of
        # ~2000 widgets in re-styled every one of them (~0.1 s at start-up).
        self.setCentralWidget(central)
        outer_root = QVBoxLayout(central)
        outer_root.setContentsMargins(0, 0, 0, 0)
        outer_root.setSpacing(0)
        # Two shells over one background: the desktop app, and Theatre mode.
        self.shell = QStackedWidget()
        outer_root.addWidget(self.shell, 1)
        self.desk = QWidget()
        self.shell.addWidget(self.desk)
        root = QVBoxLayout(self.desk)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_topbar())
        self.gate = SteamGate()
        gate_wrap = QWidget()
        gw = QVBoxLayout(gate_wrap)
        gw.setContentsMargins(SP['5'], SP['3'], SP['5'], 0)
        gw.addWidget(self.gate)
        root.addWidget(gate_wrap)
        # Pages on the left, the game's details docked on the right — shared
        # by Home and Library, hidden on the other pages.
        self.split = PageSplitter(Qt.Orientation.Horizontal)
        self.stack = QStackedWidget()
        self.restyler = Restyler(self)             # the look goes on the roots (w-111)
        self.pages: dict[str, QWidget] = {}
        self._lazy: dict = {}                        # page key -> its builder (_add_lazy_page)
        self.split.addWidget(self.stack)
        self.details = DetailsPanel()
        self.split.addWidget(self.details)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setCollapsible(0, False)
        self.details.setVisible(False)
        root.addWidget(self.split, 1)
        # The details panel's width, as last dragged (saved once it settles).
        self._split_timer = QTimer(self)
        self._split_timer.setSingleShot(True)
        self._split_timer.setInterval(600)
        self._split_timer.timeout.connect(self._save_details_width)
        self.split.splitterMoved.connect(self._split_moved)
        self.strip = ActivityStrip(self.jobs)
        root.addWidget(self.strip)
        self.theatre = TheatreView()
        self._snow_theatre = SnowLayer(self.theatre)     # over Theatre's content (w-177)
        self.attract = AttractOverlay(self.theatre)
        self.attract.open_game.connect(self.theatre.open_game)
        self.attract.running_changed.connect(self._sync_ribbon)
        self._idle_timer = QTimer(self)                 # Theatre's screensaver
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._maybe_attract)
        # Theatre's menu sounds (w-65): off unless controls.sounds.
        self.sounds = UiSounds(self, lambda: self._theatre)
        self.sounds.problem_found.connect(self._sound_problem)
        self._apply_controls()
        self.setAcceptDrops(True)
        self.theatre.play.connect(lambda g: self.on_game_action('launch', g))
        self.theatre.play.connect(self._sound_launch)
        self.theatre.surprise.connect(self.surprise)
        self.theatre.action.connect(self._theatre_action)
        self.theatre.menu.connect(self._show_menu)
        self.theatre.focus_game.connect(self._theatre_tint)     # w-65: follows focus
        self.shell.addWidget(self.theatre)
        # The controller's game menu, one per shell (Theatre's is TV-sized).
        self.trailer_view = TrailerOverlay(self.desk)
        self.sheet = ActionSheet(self.desk)
        self.sheet.chosen.connect(self.on_game_action)
        self.theatre_sheet = ActionSheet(self.theatre, THEATRE_SCALE)
        self.theatre_sheet.chosen.connect(self._theatre_action)
        # Theatre's own settings (w-63): the gear and the quick menu's row.
        self.theatre_settings = TheatreSettings(self.theatre, THEATRE_SCALE)
        self.theatre_settings.changed.connect(self._theatre_setting)
        self.theatre_settings.all_settings.connect(self._theatre_all_settings)
        self.theatre_settings.account.connect(self._theatre_account)
        self._theatre_stores: dict = {}         # store key -> its last (status, err)
        self.theatre_settings.closed.connect(self._show_session)
        self.theatre.settings_sheet.connect(self.open_theatre_settings)
        # The Ribbon layout (w-108): its Settings items, its moves.
        # A look change waits in _ap_pending for a moment (one restyle): the
        # Ribbon must step on from that value, not the saved one.
        self.theatre.settings_values = lambda: (
            self.prefs.controls,
            {**self.prefs.appearance, **(getattr(self, '_ap_pending', None) or {})})
        self.theatre.ribbon_setting.connect(self._theatre_setting)
        self.theatre.settings_row.connect(self.open_theatre_settings)
        self.theatre.all_settings.connect(self._theatre_all_settings)
        self.theatre.ribbon_moved.connect(self._ribbon_moved)
        for sh in (self.sheet, self.theatre_sheet, self.theatre_settings):
            sh.closed.connect(self._update_hints)
            sh.closed.connect(self._sync_ribbon)        # 'Moving' resumes
        # Theatre's system menu (Guide / Start / F10), on the left.
        self.quick = QuickMenu(self.theatre, THEATRE_SCALE)
        self.quick.chosen.connect(self._quick_chosen)
        self.quick.closed.connect(self._update_hints)
        self.quick.closed.connect(self._show_session)
        self.theatre.library_sheet.connect(self._open_library_sheet)
        self.theatre.discover_shown.connect(self._discover_shown)
        self.theatre.deal_asked.connect(self._theatre_deal)
        self.theatre.tabs.changed.connect(self._sync_presence)       # w-82: Home's presence
        self.theatre.reader_options.connect(self._reader_options)
        self.theatre.open_settings.connect(lambda: self._open_settings('accounts', 'deals'))
        self.theatre.hide_gamedb.connect(self._hide_theatre_gamedb)
        self.theatre.download_action.connect(self._theatre_download)
        self.theatre.moment_changed.connect(self._update_hints)
        self.theatre.library_changed.connect(self._save_theatre_library)
        self.theatre.together_asked.connect(self._theatre_together)     # w-83
        # The Library's categories in Theatre (w-100): rows, pages, pins.
        self.theatre.set_prefs(self.prefs)
        self.theatre.category_prefs = lambda: CategoryPrefs(
            self._prefs_view(), tuple(self.prefs.smart_hidden))
        self.theatre.category_pins = lambda: tuple(self.prefs.category_pins)
        self.theatre.pick_in.connect(self.surprise)
        self.theatre.pin_toggled.connect(self._toggle_pin)
        self.theatre.set_library_state(self.prefs.theatre_library)
        self.theatre_sheet.closed.connect(self._show_session)
        # Y on the desktop without Steam's on-screen keyboard: Theatre's
        # D-pad keyboard, over the desk.
        self._proton_names, self._proton_asked = [], False        # Ctrl+K's "proton …"
        self.palette = CommandPalette(
            self.desk, self._palette_source, lambda g: action_entries(self, g),
            late=self._palette_late, warm=self._palette_warm, busy=self._palette_busy,
            verb=self._palette_verb, protons=self._palette_protons,
            verb_words=self._palette_verb_words)
        self.palette.recent = list(self.prefs.palette_recent)
        self.palette.picked.connect(self._palette_picked)
        self.desk_search = TheatreSearch(self.desk)
        self.desk_search.picked.connect(self._desk_search_picked)
        self.desk_search.closed.connect(self._desk_search_closed)
        # Every confirm and name prompt (w-66): an in-window modal, one per
        # shell like the sheets. The on-screen keyboard can type for its field;
        # keyboard_closed runs after the keyboard's own closed handlers.
        self.modal = Modal(self.desk)
        self.theatre_modal = Modal(self.theatre, THEATRE_SCALE)
        for m in (self.modal, self.theatre_modal):
            m.closed.connect(self._update_hints)
        self.theatre_modal.closed.connect(self._show_session)
        self.desk_search.closed.connect(self.modal.keyboard_closed)
        self.theatre.search.closed.connect(self.theatre_modal.keyboard_closed)
        self._theatre = False
        self._was_state = Qt.WindowState.WindowNoState
        self._event_day: date | None = None         # check_events' last day (w-238)
        self._event_timer = QTimer(self)            # a Nexus left running in the tray
        self._event_timer.setInterval(30 * 60 * 1000)
        self._event_timer.timeout.connect(lambda: self.check_events(profile.today()))
        self.cursor_hider = CursorHider(self)
        self.hints = HintBar()
        outer_root.addWidget(self.hints)
        self._battery_timer = QTimer(self)          # first read soon, then every minute
        self._battery_timer.timeout.connect(self._poll_battery)
        self._battery_timer.start(0)
        # Theatre a pad connect brought leaves when the last pad goes (w-64).
        self._theatre_auto = False
        self._pad_suppressed = False                # left Theatre by hand with a pad on
        # Pads turned off on purpose (w-74): name -> when, then the names that
        # went, whose next power-on brings no Theatre.
        self._pad_off: dict[str, float] = {}
        self._pad_off_gone: set[str] = set()
        self._pad_leave_timer = QTimer(self)
        self._pad_leave_timer.setSingleShot(True)
        self._pad_leave_timer.timeout.connect(self._pad_leave_timeout)

    def _wire_details(self):
        """The game page's requests, plus the activity strip's."""
        self.selected: list[str] = []
        self.details.request.connect(self._on_request)
        self.details.play.connect(lambda g: self.on_game_action('launch', g))
        self.details.menu.connect(self._show_menu)
        self.details.closed.connect(self.clear_selection)
        self.details.toast.connect(self.toast)
        self.details.reveal.connect(self._reveal_game)
        self.details.notes_changed.connect(self._notes_changed)
        self.details.trailer.connect(lambda t: self.trailer_view.play(t, t.get('game', '')))
        self.strip.open_activity.connect(self._open_job)

    def _build_pages(self):
        """Every page, wired to the window, in the order they're added."""
        self.homeview = HomeView('home')
        self._wire_view(self.homeview)
        self.homeview.see_all.connect(self._see_all)
        self.dashboard = Dashboard(self)
        self._snow_stage = SnowLayer(self.dashboard.stage.art, fade=0.4, clip=True)
        self.homeview.extra.addWidget(self.dashboard)
        self.dashboard.ask.answered.connect(self._stats_answered)
        self.dashboard.ask.details.connect(self._stats_details)
        self.dashboard.stage.art.tint.connect(self._desk_tint)
        self._dash_pending: set[str] = set()
        self._dash_timer = QTimer(self)
        self._dash_timer.setSingleShot(True)
        self._dash_timer.setInterval(250)
        self._dash_timer.timeout.connect(self._flush_dashboard)
        # Who of your friends plays what (w-82): asked only while Home shows
        # and the window is active (win_library._sync_presence).
        self._friends_loading = False
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(PRESENCE_MS)
        self._presence_timer.timeout.connect(self._presence_tick)
        self._home_sig = None
        self._add_page(self.HOME, HomePage(self.homeview, self.dashboard.panel))
        self._add_page(self.LIBRARY, self._build_library())
        self.activity = ActivityPage(self.jobs)
        self.activity.exe_chosen.connect(lambda slug, path: self.run(
            ['--set-exe', slug, path], f"Starting {Path(path).name} from now on", slug))
        self.storage = StoragePage()
        self.storage.request.connect(self._on_request)
        self.storage.select_game.connect(self._reveal_game)
        self.storage.uninstall.connect(self.uninstall_games)
        self.storage.game_action.connect(
            lambda action, slug: (g := self.game(slug)) and self.on_game_action(action, g))
        self.health = HealthPage()
        self.health.request.connect(self._on_request)
        self.health.counts.connect(self._health_counts)
        self.health.toast.connect(self.toast)
        self.health.update_wanted.connect(self.updater.act)
        self.playhistory = PlayHistoryPage()
        self.playhistory.reveal.connect(self._reveal_game)
        self.report = ReportPage()
        self.report.toast.connect(self.toast)
        self.report.dismissed.connect(self._report_dismissed)
        self._native_crash = None          # a native crash from last time (the Home row)
        self.system = SystemPage({'activity': self.activity, 'play': self.playhistory,
                                  'storage': self.storage, 'health': self.health,
                                  'report': self.report})
        self.system.section_changed.connect(self._on_system_section)
        self._add_page(self.SYSTEM, self.system)
        # Re-styling ~2000 widgets takes about a second: coalesce quick clicks
        # through the swatches into one apply.
        self._ap_pending = None
        self._ap_timer = QTimer(self)
        self._ap_timer.setSingleShot(True)
        self._ap_timer.setInterval(160)
        self._ap_timer.timeout.connect(self._flush_appearance)
        self._add_lazy_page(self.SETTINGS, self._build_settings)
        self.install = InstallPage()
        self.install.submit.connect(self._start_install)
        self.install.pasted.connect(self._take_pasted)
        self.install.auto_install.connect(self._set_auto_install)
        self.install.make_room.connect(self._install_make_room)
        self._torrents_started: set[str] = set()
        self._torrent_polling = self._torrent_detecting = False
        self._torrent_timer = QTimer(self)               # the torrent client
        self._torrent_timer.timeout.connect(self._poll_torrents)
        self._torrent_timer.start(5000)                  # a first look soon after start
        self.install.reindex.connect(lambda: self.run(['--reindex'],
                                                      "Looking for installed games"))
        self._add_page(self.INSTALL, self.install)
        self.protonpage = ProtonPage()
        self.protonpage.request.connect(self._on_request)
        self.protonpage.toast.connect(self.toast)
        self.protonpage.update_available.connect(
            lambda on: (self.nav[self.PROTON].set_badge('1' if on else '', 'accent'),
                        self.dash_update('system'), self._proton_update_toast(on)))
        self._add_page(self.PROTON, self.protonpage)
        self.newspage = NewsPage()
        self.newspage.toast.connect(self.toast)
        self.newspage.show_game.connect(self._reveal_game)
        self.newspage.loaded.connect(lambda: self.dash_update('news'))
        self.theatre.news_items = lambda: (getattr(self.newspage, 'data', None) or {}).get(
            'items', [])
        self.newspage.loaded.connect(self.theatre.news_changed)
        self._add_page(self.NEWS, self.newspage)
        self.dealspage = DealsPage(self.prefs)
        self.dealspage.toast.connect(self.toast)
        self.dealspage.counts.connect(self._deals_count)
        self.dealspage.loaded.connect(lambda: self.dash_update('deals'))
        self.newspage.loaded.connect(self._feed_theatre_discover)
        self.dealspage.loaded.connect(self._feed_theatre_discover)
        self.dealspage.open_settings.connect(lambda: self._open_settings('accounts', 'deals'))
        self.dealspage.repack.connect(self._deal_repack)
        self.dealspage.deal_action.connect(self._deal_card_action)
        self.dealspage.has_log = self._card_has_log
        for page in (self.dealspage, self.newspage):
            page.loaded.connect(self._palette_more)          # Ctrl+K lists them (w-189)
        self._add_page(self.DEALS, self.dealspage)
        self.topbar.mount_page_tabs(self.DEALS, self.dealspage.tabs)   # w-146
        self.downloads = DownloadsPage(game_of=self._card_game, job_of=self._card_job)
        self.downloads.card_action.connect(self._pipeline_action)
        self.downloads.make_room.connect(self._forecast_make_room)
        self.downloads.toast.connect(self.toast)
        self.downloads.control.connect(self._torrent_control)
        self.downloads.queue_move.connect(self._torrent_queue)
        self._apply_downloads_config()
        self.downloads.add.connect(self._add_torrent)
        self.downloads.row_action.connect(self._download_action)
        self.downloads.open_settings.connect(
            lambda: self._open_settings('installing', 'torrent_client'))
        self.downloads.use_client.connect(self._use_torrent_client)
        self._add_page(self.DOWNLOADS, self.downloads)
        self.artpage = ArtPickerPage()
        self.artpage.request.connect(self._on_request)
        self.artpage.back.connect(self._art_back)
        self.artpage.open_settings.connect(lambda: self._open_settings('accounts', 'sgdb_key'))
        self._add_page(self.ARTWORK, self.artpage)
        self.setup = SetupPage()
        self.setup.request.connect(self._on_request)
        self.setup.preview.connect(lambda look: self.set_appearance(
            {**self.prefs.appearance, **look}, save=False))
        self.setup.finished.connect(self._setup_finished)
        self._add_page(self.SETUP, self.setup)
        self._art_from = self.HOME
        self._deals_warmed = False

    def _wire_input(self):
        """Which tabs show, toasts, shortcuts, and keyboard/controller input."""
        self.nav[self.NEWS].setVisible(self.config.get('news', True))
        self._sync_deals()
        self._apply_repacks()
        self.toasts = ToastHost(self.background)
        self._shortcuts()
        self.input.listen()        # before SpatialNav, which so still sees keys first
        # Arrow keys (and the controller) move focus spatially everywhere.
        self.spatial = SpatialNav(self)
        QApplication.instance().installEventFilter(self.spatial)
        self.spatial.moved.connect(self._sound_move)
        app = QApplication.instance()
        self._app_active = app.applicationState() == Qt.ApplicationState.ApplicationActive
        app.applicationStateChanged.connect(self._ribbon_app_state)
        self.ctrl = ControllerInput(self)
        self.ctrl.connected.connect(self._pad_connected)
        self.ctrl.turned_off.connect(self._pad_turned_off)
        self.ctrl.disconnected.connect(self._pad_disconnected)
        self.ctrl.action.connect(self._pad_action)
        self.ctrl.used.connect(lambda: self.input.set('pad'))
        self.ctrl.used.connect(self._pad_used)
        self.focus_ring = FocusRing(self)
        self.ctrl.used.connect(self.focus_ring.nudge)
        # A bound method, not a lambda: the app outlives this window, and PyQt
        # only drops a dead receiver's connection for bound methods.
        QApplication.instance().focusChanged.connect(self._focus_moved)

    def _start(self):
        """First page, first library load, and the background timers. Runs last:
        everything the library handler touches exists by now."""
        used_before = self.prefs.PATH.exists()
        if self._first_run:
            self.open_setup()
        else:
            self.go(self.HOME)
        self.reload_library()
        self._note_version(used_before)
        if not self._first_run and not os.environ.get('NEXUS_NO_SETUP'):
            QTimer.singleShot(2500, lambda: alive(self) and self.offer_season(profile.today()))
            self._event_day = profile.today()          # start-up did the restore (app.py)
            self._event_timer.start()
        if not self._first_run:                 # setup must not write library.json (w-15)
            self.prefs.starts += 1
            self.prefs.save()
        self._sync_stats_ask()
        QTimer.singleShot(0, lambda: alive(self) and (t := self.default_focus()) and t.setFocus())
        QTimer.singleShot(1500, self.health.refresh)    # sidebar badge, in the background
        QTimer.singleShot(2000, self._check_reports)    # a crash from last time
        QTimer.singleShot(1000, self._tell_rescued)     # a damaged library.json (w-291)
        # Repack downloads: "ready to install" toasts and repack updates.
        self._repack_updates: dict[str, str] = {}          # slug -> new repack folder
        self._feed_timer = QTimer(self)                     # FitGirl feed: newer repacks
        self._feed_timer.timeout.connect(self._check_repack_feed)
        self._feed_checks = 0
        self.repacks = RepackWatcher(self.prefs, self)
        self.repacks.ready.connect(self._repack_ready)
        self.repacks.scanned.connect(self._repack_scanned)
        self.repacks.enabled = self.repacks_on()
        self.repacks.start()
        QTimer.singleShot(4000, self.protonpage.refresh)  # GE update badge (6 h cache)
        QTimer.singleShot(6000, self._check_update)        # new Nexus release (daily, [updates] check)
        self._check_outcome()                               # how a git update went (Linux)
        self._stats_timer = QTimer(self)                    # the install count, if it's on
        self._stats_timer.setInterval(3600_000)
        self._stats_timer.timeout.connect(self._stats_ping)
        self._stats_timer.start()
        # "Playing now": a cheap /proc scan, only while the window is visible.
        self._run_timer = QTimer(self)
        self._run_timer.setInterval(15000)
        self._run_timer.timeout.connect(self._poll_running)
        self._run_timer.start()
        QTimer.singleShot(800, self._poll_running)
        QTimer.singleShot(5000, self._slow_startup)     # a slowdown a crash left behind
        # While a game is starting: poll every 2 s until it's running, and
        # watch for its window to hand focus over.
        self._fast_timer = QTimer(self)
        self._fast_timer.setInterval(2000)
        self._fast_timer.timeout.connect(self._poll_running)
        self._handoff_timer = QTimer(self)
        self._handoff_timer.setInterval(800)
        self._handoff_timer.timeout.connect(self._handoff_tick)
        self._paint_cached_library()

    # ---- layout ----
    COMPACT_AT = 1100              # narrower (x Size): the top bar folds labels to icons

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        # niri and friends often give the window half a screen: fold the tab
        # labels to icons so search and the content keep their room.
        # Size 1.25-1.5 makes everything wider: fold sooner (w-118).
        compact = self.width() < self.COMPACT_AT * max(1.0, LOOK['scale'])
        if compact != getattr(self, '_compact', None):
            self._compact = compact
            self.topbar.set_compact(compact)
            if hasattr(self, 'letters'):
                self._sync_index()

    def _add_page(self, key, widget):
        self.pages[key] = widget
        self.stack.addWidget(widget)

    def _add_lazy_page(self, key, build):
        """A page made the first time it's needed (`page_widget(key)`, or an
        attribute such as `settings`); until then an empty placeholder holds
        its place in the stack. Most sessions never open Settings, and it's
        the costliest page to build (~20 ms of a 140 ms window, offscreen)."""
        self._lazy[key] = build
        self._add_page(key, QWidget())

    def page_widget(self, key) -> QWidget:
        """The page for `key`, built now if it's a lazy one not made yet."""
        build = self._lazy.pop(key, None)
        if build is not None:
            spot = self.pages[key]
            widget = build()
            self.stack.insertWidget(self.stack.indexOf(spot), widget)
            self.pages[key] = widget
            self.stack.removeWidget(spot)
            spot.deleteLater()
        return self.pages[key]

    def page_built(self, key) -> bool:
        return key not in self._lazy

    @property
    def settings(self) -> 'SettingsPage':
        return self.page_widget(self.SETTINGS)

    def _build_settings(self) -> 'SettingsPage':
        st = SettingsPage(self.stack)
        st.saved.connect(self._settings_saved)
        st.show_owned.setChecked(self.prefs.show_owned)
        st.show_owned.toggled.connect(self._set_show_owned)
        st.set_controls(self.prefs.controls)
        st.controls_changed.connect(self._apply_controls)
        st.request.connect(self._on_request)
        st.background_changed.connect(self._background_changed)
        st.import_wanted.connect(self._import_settings)
        st.appearance.load(self.prefs.appearance)
        st.appearance.changed.connect(self._queue_appearance)
        st.setup_wanted.connect(self.open_setup)
        st.whats_new_wanted.connect(self.show_whats_new)
        st.update_found.connect(self.updater.offer)
        st.update_wanted.connect(self.updater.act)
        st.go_back_wanted.connect(self.updater.go_back)
        st.show_update(self.updater.view())
        st.sound_test_wanted.connect(self.sounds.test)
        st.library_stale.connect(self.reload_library)
        # Sounds on: look now (QtMultimedia, outputs), so the note is there before a test.
        st.set_sound_problem(self.sounds.problem() if self.sounds.on else self.sounds.reason)
        st.set_torrent_problem(torrent_problem(self.downloads.data))   # Worth a look
        return st

    def current(self) -> str | None:
        w = self.stack.currentWidget()
        return next((k for k, v in self.pages.items() if v is w), None)

    def _build_topbar(self):
        bar = TopBar()
        self.topbar = bar
        self.tabs = bar.tabs
        self.nav = {}
        for page, glyph, text in ((self.HOME, G['home'], "Home"),
                                  (self.LIBRARY, G['library'], "Library"),
                                  (self.DEALS, G['deals'], "Deals"),
                                  (self.NEWS, G['news'], "News")):
            self.tabs.add(page, text, glyph)
            self.nav[page] = _TabHandle(self.tabs, page)
        self.tabs.changed.connect(self.go)
        self.icons = {}
        for page, glyph, tip in ((self.DOWNLOADS, G['download'], "Downloads"),
                                 (self.SYSTEM, G['system'], "System (Ctrl+5)"),
                                 (self.PROTON, G['proton'], "Proton"),
                                 (self.SETTINGS, G['settings'], "Settings (Ctrl+,)")):
            b = bar.add_icon(glyph, tip)
            if page == self.SETTINGS:               # the gear: Overview, every time
                b.clicked.connect(lambda: self._open_settings())
            else:
                b.clicked.connect(lambda _=False, p=page: self.go(p))
            self.icons[page] = b
            self.nav[page] = b
        # Settings is built on first use: a pointer on its way to the icon
        # gives it the time (the click comes ~0.2 s later).
        self.icons[self.SETTINGS].hovered.connect(lambda: self.page_widget(self.SETTINGS))
        bar.install.clicked.connect(self.open_install)
        self.btn_install = bar.install
        self.search = bar.search
        # Debounced: rebuilding the grid per keystroke is wasted work. Typing
        # anywhere searches the Library.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(140)
        self._search_timer.timeout.connect(self.apply_filter)
        self.search.textChanged.connect(self._search_typed)
        return bar

    def _proton_update_toast(self, on: bool):
        """Once per new GE-Proton release: a toast that installs it in one
        click (the Proton page keeps its banner either way)."""
        ge = (self.protonpage.info or {}).get('families', {}).get('ge', {})
        tag = ge.get('latest')
        if not on or not tag or tag == getattr(self, '_proton_toasted', None) \
                or tag in (self.protonpage.info or {}).get('protongen_dismissed', []):
            return
        self._proton_toasted = tag
        self.toast(f"{tag} is out.", 'info', [
            ("Install", lambda: self.run(['--proton-install', tag], f"Installing {tag}", None,
                                         'install-proton')),
            ("Details", lambda: self.go(self.PROTON))], 12000)

    # ---- bug reports (System > Report) ----
    def open_report(self, crash_id: str | None = None):
        """System > Report on that crash (None: the newest one, if any)."""
        self.report.want(crash_id)
        self.go(self.REPORT)

    def _check_reports(self):
        """Crash files left from before (--report-pending, which also turns a
        dead window's native-<pid>.txt into one): a native crash gets the
        Home System row, any other kind one toast. Asked in the background."""
        cli_json(['--report-pending', '--json'], self._reports_pending, 30000)

    def _reports_pending(self, data, _err):
        reports = [r for r in (data or {}).get('reports') or [] if r.get('id')]
        native = [r for r in reports if r.get('kind') == 'native-crash']
        self._native_crash = native[0] if native else None
        if native:
            self.dash_update('system')
        others = [r for r in reports if r.get('kind') != 'native-crash']
        if others:
            first = others[0]
            text = (f"Nexus kept a report of an error ({first.get('type') or 'unknown'})."
                    if len(others) == 1 else
                    f"Nexus kept {len(others)} error reports. Reporting one helps fix it.")
            self.toast(text, 'info', [("Report", lambda: self.open_report(first['id']))],
                       12000)

    def _report_dismissed(self, crash_id: str):
        if self._native_crash and self._native_crash.get('id') == crash_id:
            self._native_crash = None
            self.dash_update('system')

    def _check_update(self):
        in_thread(updates.available, self._update_checked)
        # What became of the reports sent anonymously: the CLI looks at most
        # once a day, and not at all with the update check or the relay off.
        cli_json(['--report-refresh', '--json'], self._reports_refreshed, 60000)
        self._stats_ping()

    def _stats_ping(self):
        """The opt-in install count: the CLI decides whether a period is due
        (most calls send nothing). Only while it's on, so an unanswered or
        declined count never starts a process. Also hourly (_stats_timer),
        which covers a window kept in the tray for days (Windows' agent)."""
        if self.config.get('stats_count') is True:
            cli_json(['--stats-ping', '--json'], self._stats_pinged, 30000)

    def _stats_pinged(self, data, _err):
        if (data or {}).get('sent') and self.page_built(self.SETTINGS):
            self.settings.stats_sent_changed()

    STATS_ASK_AFTER = 3                         # starts after setup before Home asks

    def _sync_stats_ask(self):
        """Home's install count ask: only while [stats] count is unset, from
        the 3rd start (not during or right after first-run setup, which asks
        itself), and not when DO_NOT_TRACK or [report] relay = false would
        stop it anyway. Answered once, it never shows again. Like What's new,
        not with NEXUS_NO_SETUP (tests: their windows would grow a card)."""
        show = (self.config.get('stats_count') is None and not self._first_run
                and self.prefs.starts >= self.STATS_ASK_AFTER and not stats.blocked(self.config)
                and not os.environ.get('NEXUS_NO_SETUP'))
        self.dashboard.ask.setVisible(show)

    def _stats_answered(self, on: bool):
        try:
            save_config({('stats', 'count'): on})
        except (ConfigError, OSError) as e:
            self.toast(f"Couldn't save that — {e}", 'error', None, 0)
            return
        self.config = load_config()
        self.dashboard.ask.hide()              # hidden, never deleted: it stays the dashboard's
        if self.page_built(self.SETTINGS):
            self.settings.load()
        self.toast(("Thanks. " if on else "Nothing will be sent. ")
                   + "Settings → System → Privacy can change it.", 'success', None, 6000)
        if on:
            self._stats_ping()

    def _stats_details(self):
        """Home ask → "What is sent": Settings' Privacy group, its preview open."""
        self._open_settings('system', 'stats_preview')
        self.settings.stats_preview.button.setChecked(True)

    def _reports_refreshed(self, data, _err):
        if (data or {}).get('checked') and self.page_built(self.REPORT):
            self.report.load_sent()

    def _update_checked(self, rel, _err):
        """A newer Nexus release (updates.available): a toast, and Health's
        row (the Updater) that stays until it's installed. On the installed
        Windows edition and a clean Linux git clone the toast's button updates
        in place; elsewhere it links the installer or the release page (Linux:
        with the reason). Nothing newer: drop an old download."""
        if not rel:
            in_thread(updates.prune, lambda *_: None)
            return
        self.updater.offer(rel)
        git = updates.git_info(rel)                     # Linux: a clone (w-168)
        if self.updater.in_app or git.get('ok'):
            self.toast(f"Version {rel['version']} is available.", 'info', [
                (f"Update to {rel['version']}" if git.get('ok') else "Update",
                 self.updater.act)], 12000)
            return
        name = "Installer" if rel['url'].endswith('.exe') else "Release page"   # Windows: setup
        why = f" Can't update in place: {git['reason']}" if git.get('reason') else ''
        self.toast(f"Version {rel['version']} is available.{why}", 'info', [
            (name, lambda: QDesktopServices.openUrl(QUrl(rel['url'])))], 12000)

    def _check_outcome(self):
        """Linux: the last one-click update of the git clone (updates.STATE),
        said once on the start after it (w-168)."""
        if has('git_update'):
            in_thread(updates.take_outcome, self._update_outcome)

    def _update_outcome(self, st, _err):
        """A successful update needs no toast (What's new shows); the rest do."""
        if not st:
            return
        new = (st.get('current') or {}).get('version') or "the new version"
        old = (st.get('previous') or {}).get('version') or "the previous version"
        msg = st.get('message') or ''
        if st.get('outcome') == 'rolled-back':
            self.toast(f"Nexus {new} didn't start ({msg}), so Nexus went back to {old}.",
                       'error', None, 12000)
        elif st.get('outcome') == 'failed':
            self.toast(f"Couldn't update Nexus: {msg}", 'error', None, 12000)
        elif st.get('outcome') == 'went-back':
            self.toast(f"Back on Nexus {new}.", 'info', None, 8000)

    def _update_changed(self):
        """The Updater moved on: Health's row and, once built, Settings' About."""
        view = self.updater.view()
        self.health.show_update(view)
        if self.page_built(self.SETTINGS):
            self.settings.show_update(view)

    def _on_activity(self):
        if getattr(self, '_theatre', False) and self.prefs.controls['attract']:
            self._idle_timer.start(self.prefs.controls['attract'] * 60_000)

    def _steam_up(self) -> bool:
        """steam_running(), remembered for a few seconds (hints ask often)."""
        t, up = self._steam_seen
        if time.monotonic() - t > 10:
            up = steam_running()
            self._steam_seen = (time.monotonic(), up)
        return up

    def _load_protondb(self):
        """ProtonDB tiers for Steam games (cached a day by the CLI), painted on
        tiles when they arrive — never blocks the library."""
        known = self._protondb               # appid -> tier ('' = ProtonDB has none)
        for g in self._games:
            if known.get(str(g.get('appid'))):
                g['protondb'] = known[str(g.get('appid'))]
        ids = [str(g['appid']) for g in self._games if g.get('source') == 'steam'
               and is_installed(g) and str(g['appid']) not in known]
        if not ids:
            return

        def done(data, _err):
            if data is None:
                return
            for i in ids:
                known[i] = (data.get(i) or {}).get('tier') or ''
            for g in self._games:
                if known.get(str(g.get('appid'))):
                    g['protondb'] = known[str(g.get('appid'))]
            try:
                view = self._shown_view()
                for tiles in view.tiles.values() if hasattr(view, 'tiles') else ():
                    for t in tiles:
                        t.update()
            except RuntimeError:
                pass
        cli_json(['--protondb', *ids, '--json'], done, 60000)

    def _sync_system(self):
        """The System icon: a ring for how full the install disk is, one
        badge (running jobs, else health problems), section badges, and a
        tooltip that sums it up. Also refreshes the Home System widget."""
        d, icon = self._disk, self.icons[self.SYSTEM]
        n = len(self.jobs.active())
        problems, fails = self._health_problems
        parts = []
        if n:
            parts.append(f"{n} running")
        if not d or not d.get('total'):
            icon.usage = None
        else:
            icon.usage = d['used'] / d['total']
            parts.append(f"{fmt_size(d['free'])} free of {fmt_size(d['total'])} on {d['path']}")
        if problems:
            parts.append(f"{problems} health issue{'s' if problems != 1 else ''}")
        icon.setToolTip("System (Ctrl+5)" + (" — " + " · ".join(parts) if parts else ""))
        icon.set_badge(*system_badge(n, problems, fails))
        self.system.set_badge('activity', str(n) if n else '', 'accent')
        self.system.set_badge('health', str(problems) if problems else '',
                              'danger' if fails else 'warning')
        icon.update()
        self.dash_update('system')

    def _queue_appearance(self, ap: dict):
        self._ap_pending = ap
        self._ap_timer.start()

    def _flush_appearance(self):
        ap, self._ap_pending = self._ap_pending, None
        if ap is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.set_appearance(ap)
            finally:
                QApplication.restoreOverrideCursor()

    def set_appearance(self, ap: dict, save: bool = True):
        """Apply a new appearance live: palette, stylesheet, icons, painted
        widgets, then rebuild the game views so inline-styled bits follow.
        save=False: a first-run setup preview, which mustn't write library.json
        (Nexus would then not count the next start as a first run).
        Only snowfall and/or Motion changed (w-177, w-217): no restyle, just the layers
        and wordmark (Motion is read at the point of use)."""
        old = normalize_appearance(self.prefs.appearance)
        new = normalize_appearance(ap)
        if new != old and all(new[k] == old[k] for k in new if k not in ('snow', 'motion')):
            self.prefs.appearance = new
            LOOK['snow'] = new['snow']
            LOOK['motion'] = new['motion']
            if save:
                self.prefs.save()
            self._sync_event()                     # also the wordmarks
            self._sync_ribbon()                    # also re-syncs the snow
            self._sync_snow()
            return
        self.prefs.appearance = apply_appearance(ap)
        if save:
            self.prefs.save()
        app = QApplication.instance()
        f = app.font()
        f.setPixelSize(scaled(FS['sm']))           # Size: the type QSS doesn't set
        app.setFont(f)
        self.restyler.restyle()                    # not app.setStyleSheet: ~1 s (w-111)
        self._style_title_bar()
        refresh_icons()
        for hero in (self.dashboard.stage.art, self.theatre.hero):
            hero._frames.clear()
            if hero.games:
                hero._show(animate=False)
        self.background.set_tint(None)
        if self._theatre:
            self.theatre.refresh_tint()
        self._home_sig = None
        with smart.memoized():                     # the shelves are asked for again and again
            self.apply_filter()                    # rebuilds Home (dashboard.refresh) too
        self.downloads.restyle()                   # pipeline cards: sizes, in place
        if self.selected:
            self._sync_selection()
        for w in app.allWidgets():
            w.update()
        self._sync_event()                         # also the wordmarks
        self._sync_ribbon()                        # Glow Off and High contrast stop 'Moving'

    def _sync_event(self):
        """The one fan-out for the worn theme event: theme.EVENT (read by the
        painters), then what draws it. The event is on while one of its Looks
        is worn, whatever the date (seasons.worn)."""
        got = seasons.worn(self.prefs.appearance, self.prefs.events, self._events_cat)
        EVENT['key'] = got[0].key if got else None
        EVENT['knobs'] = got[1] if got else {k: spec[0] for k, spec in events.KNOBS.items()}
        EVENT['jp'] = dict(got[0].jp) if got and EVENT['knobs'].get('jp_accents') else {}
        EVENT['tour'] = got[0] if got and EVENT['knobs'].get('tour') else None
        from .theme import load_event_fonts
        load_event_fonts(EVENT['knobs'] if got else None,  # w-225: lazily, once each
                         got[0].font if got else None)
        self._place_event_card(got[0] if got else None)
        self._sync_jp()
        self._sync_wordmarks()                     # w-225: the logo knob
        for tb in self.findChildren(TicketButton):  # the play_ticket knob, live
            tb._sync()
        # w-223: the cover screen (ArtCache keys and the details hero carry it)
        # and the background texture (baked into the background's base).
        screen = None if LOOK['contrast'] else effects.SCREEN.get(EVENT['knobs'].get('cover_screen'))
        if ART.set_screen(screen) and hasattr(self, 'details'):
            # Tiles re-ask through ART._now when they repaint; the Library's
            # cards and mosaics remember what they asked for: they forget it.
            from .mosaic import _Mosaic
            from .tiles import _Card
            if self.page_built(self.LIBRARY):
                lib = self.page_widget(self.LIBRARY)
                for card in lib.findChildren(_Card):
                    card._art_reset()
                for m in lib.findChildren(QWidget):
                    if isinstance(m, _Mosaic):
                        m._keys, m._asked = {}, set()
            for page in (self.stack.currentWidget(), getattr(self, 'theatre', None)):
                if page is not None and page.isVisible():
                    page.update()
            hero = self.details.hero
            if hero._keys['art'] is not None:
                hero._load(hero._keys['art'][0])
        self._sync_effects()
        eras = bool(EVENT['knobs'].get('era_shelf'))       # the Library's Decades row
        if eras != getattr(self, '_eras_on', False):
            self._eras_on = eras
            if getattr(self, '_loaded', False):            # not there yet at the start
                self.apply_filter()

    def _place_event_card(self, ev):
        """An event with a Home widget, worn for the first time (Try it, Use
        this look, or its start while worn): its card goes to the top of
        Home, once per event key (prefs.events['placed']). A card the user
        removes later stays removed; it leaves Home when the event ends, as
        every event card does (w-238)."""
        if ev is None or EVENT['knobs'].get('home_widget') in (None, 'none'):
            return
        block = self.prefs.events
        placed = list(block.get('placed', ()))
        if ev.key in placed:
            return
        from .home_layout import dash_place_first
        self.prefs.dashboard = dash_place_first(self.prefs.dashboard, 'event', 'wide')
        self.prefs.events = {**block, 'placed': sorted(placed + [ev.key])}
        self.prefs.save()
        self._home_sig = None
        if hasattr(self, 'dashboard'):
            self.dashboard.refresh()

    def set_event_knobs(self, key: str, knobs: dict):
        """The user's own knob values for an event (the shared Customise panel):
        valid ones for knobs the event lists are saved, then the fan-out. No
        restyle: like snow and Motion, knobs are read at the point of use."""
        ev = next((e for e in self._events_cat if e.key == key), None)
        if ev is None:
            return
        mine = {k: v for k, v in knobs.items() if k in ev.knobs and events._valid_knob(k, v)}
        block = self.prefs.events
        entry = block['by_key'].get(key) or {'offered': None, 'tried': False, 'knobs': {}}
        kept = {**entry['knobs'], **mine}
        # A knob the Looks set for themselves: picking what this Look has
        # anyway means "as the Look has it", so the other Look keeps its own.
        own = seasons.knobs_for(ev, self.prefs.appearance, {})
        for k in mine:
            if any(k in lk.get('knobs', ()) for lk in ev.looks) and mine[k] == own[k]:
                del kept[k]
        entry = {**entry, 'knobs': kept}
        self.prefs.events = {**block, 'by_key': {**block['by_key'], key: entry}}
        self.prefs.save()
        self._sync_event()

    def _sync_jp(self):
        """The event's Japanese kickers (w-199), live: the Continue and Jump
        back in headings and the Home widget."""
        from .event_widget import EventWidget
        from .shelves import ShelfRow
        for row in self.findChildren(ShelfRow):
            row.sync_kicker()
        for w in self.findChildren(EventWidget):
            if w._hub is not None:
                w.fill(w._hub)

    def _sync_wordmarks(self):
        for wm in self.findChildren(Wordmark):
            wm.sync()

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.Type.WindowStateChange and hasattr(self, 'attract'):
            self._sync_ribbon()                    # minimized: 'Moving' stops

    def showEvent(self, ev):
        super().showEvent(ev)
        self._style_title_bar()

    def _style_title_bar(self):
        """Windows: the title bar in the page's colours instead of the system's."""
        if not platform.TITLE_BAR_COLORS:           # winId() would make a native window
            return
        platform.style_title_bar(int(self.winId()), P['bg'], P['text'], P['border'],
                                 QColor(P['bg']).lightnessF() < 0.5)

    def _health_counts(self, problems, fails):
        self._health_problems = (problems, fails)
        self._sync_system()

    def _sync_deals(self):
        """Deals is always there: Free needs no setup. Game-db's own sections
        (Deals, Upcoming, Backlog) come and go with Game-db."""
        self.nav[self.DEALS].setVisible(True)
        gdb = bool(self.config.get('gamedb_enabled'))
        local = not gdb and localdeals.available()      # w-256: the Steam wishlist instead
        self.dealspage.set_gamedb(gdb, local)
        if getattr(self, '_deals_source', None) not in (None, (gdb, local)):
            self.dealspage.res, self.dealspage._loaded = {}, False
            self.dealspage.emit_counts()
        self._deals_source = (gdb, local)

    def _deals_count(self, n):
        self.nav[self.DEALS].set_badge(n or '', 'accent')
        self.dash_update('deals')

    def _open_settings(self, cat: str | None = None, row: str | None = None):
        """Settings at a category (Overview without one), scrolled to `row`.
        `go(SETTINGS)` alone keeps the category it was on."""
        self.go(self.SETTINGS)
        return self.settings.open_at(cat or 'overview', row)

    def _settings_saved(self, proton_changed):
        self.config = load_config()
        self._apply_downloads_config()
        self._sync_stats_ask()                 # answered in Settings: Home stops asking
        self.nav[self.NEWS].setVisible(self.config.get('news', True))
        self._sync_deals()
        self._apply_repacks()
        if getattr(self.settings, 'gamedb_changed', False) or not self.config.get(
                'gamedb_enabled'):
            self.dealspage.res, self.dealspage._loaded = {}, False
            self.dealspage.emit_counts()              # only free games left to count
            if self.dealspage.has_deals():
                self.dealspage.refresh()
        self.dash_update('news', 'deals')
        # Steam friends may have been switched on or off, or got a key.
        self._reload_friends()
        self._poll_torrents()                  # the torrent client may have changed
        if proton_changed and self._games:
            self.toast("Point every game at the new Proton now?", 'info',
                       ("Apply to all", lambda: self.run(
                           ['--apply-launch', 'all'], "Re-applying settings to every game",
                           steam=True)), 15000)

    @property
    def _first_run(self) -> bool:
        """Nexus has never run here: no library.json and no config.toml, and
        setup wasn't done or skipped. NEXUS_NO_SETUP=1 skips it (tests)."""
        if self.prefs.setup_done or os.environ.get('NEXUS_NO_SETUP'):
            return False
        return not self.prefs.PATH.exists() and not CONFIG_PATH.exists()

    def repacks_on(self) -> bool:
        """Settings > Repack features (config [repacks] enabled)."""
        return self.config.get('repacks', True)

    def _apply_repacks(self):
        """Show or hide what's only for repacks: Downloads, the repack tab,
        FitGirl on Deals. The background checks ask repacks_on() themselves."""
        on = self.repacks_on()
        # A store install's card keeps Downloads there with the repack features off.
        self.icons[self.DOWNLOADS].setVisible(on or bool(self.downloads.store_cards()))
        self.topbar.install.setToolTip("Install a repack or add a game (Ctrl+N)" if on else
                                       "Add a game (Ctrl+N)")
        self.install.set_repacks(on)
        self.dealspage.set_repacks(on)
        self._sync_theatre_tabs()
        if hasattr(self, 'repacks'):            # the folder watcher (made in _start)
            self.repacks.set_enabled(on)

    def _sync_theatre_tabs(self):
        """Theatre's Discover is always there (Free to claim needs neither News
        nor Game-db), its Downloads follow the repack features."""
        if hasattr(self, 'theatre'):
            self.theatre.sync_tabs(
                True,                           # Free to claim needs neither News nor Game-db
                self.repacks_on() or bool(getattr(self, '_theatre_rows', None)))

    # ---- Theatre's Discover tab ----
    def _discover_shown(self):
        """The tab came up: fetch what it shows (both pages skip a second
        fetch while loaded or busy), and draw what is already here."""
        if self.config.get('news', True):
            self.newspage.refresh()
        self.dealspage.refresh()                    # Free always; Game-db only when on
        self._feed_theatre_discover(loading=True)
        if self.dealspage.busy():                   # a Get it moves: follow it (w-193)
            self._poll_torrents()

    def _feed_theatre_discover(self, loading: bool = False):
        if not hasattr(self, 'theatre'):
            return
        loading = loading is True
        news_on = bool(self.config.get('news', True))
        gamedb_on = has_wishlist(self)              # or the Steam wishlist (w-292)
        items = (getattr(self.newspage, 'data', None) or {}).get('items') or [] if news_on else []
        free = self.dealspage.free_items()
        self.theatre.discover.set_data(items, getattr(self.dealspage, 'res', None) or {}, {
            'free': free, 'free_services': list(self.dealspage._services),
            'owned_appids': {g['appid'] for g in self._games if g.get('appid')},
            'news_on': news_on, 'gamedb_on': gamedb_on, 'repacks_on': self.repacks_on(),
            'hide_setup': self.prefs.theatre_hide_gamedb, 'images': self.newspage._image_for,
            'loading': loading or not (items or free or getattr(self.dealspage, 'res', None)),
            'error': str(getattr(self.newspage, 'error', '') or '')})
        self.theatre.discover.set_statuses(self.dealspage.status_for,     # w-193: at once
                                           self.dealspage.repacks())
        self.theatre.refresh_ribbon()               # the Ribbon's Discover folders

    def _hide_theatre_gamedb(self):
        self.prefs.theatre_hide_gamedb = True
        self.prefs.save()
        self._feed_theatre_discover()
        QTimer.singleShot(0, lambda: alive(self) and focus_and_reveal(self.theatre.default_focus()))

    def _theatre_deal(self, item: dict, kind: str):
        """A on a deal or an upcoming game: what to do with it, in the sheet."""
        title = item.get('title') or "Game"
        if kind == 'free':                      # a giveaway: its store page, https only
            url = gamedb.safe_url(item.get('url'))
            if url:
                self.theatre_sheet.choose(
                    title, [(f"Claim on {item.get('store_label') or 'the store'} · leaves Theatre",
                             G['external'], lambda: self.dealspage._open(url))],
                    sub=freebies.ends_label(item))
            return
        appid = item.get('appid')
        price = item.get('price') or {}
        sub = (f"-{int(price['cutPct'])}% · {price.get('currentStr')}"
               if kind == 'deal' and price.get('cutPct') and price.get('currentStr') else '')
        rows = []
        if isinstance(appid, int):
            rows.append(("Open in Steam · leaves Theatre", G['external'],
                         lambda: self.dealspage._open(f"steam://store/{appid}")))
        match = self.dealspage.repacks().get(str(appid)) if appid else None
        if match and self.repacks_on():                  # w-193: Get it, or its way to Play
            status, card = self.dealspage.status_for([f"appid:{appid}", f"slug:{match['slug']}"])
            if status is not None and status is not IN_LIBRARY:
                sub = status['text']
            rows += action_items(status, card, self._deal_card_action)
            if status is None or status is IN_LIBRARY:
                rows += [("Get it", G['download'], lambda: self._deal_repack('get', item, match)),
                         ("Download only", G['download'],
                          lambda: self._deal_repack('get_only', item, match))]
            rows.append(("Not this repack", G['close'],
                         lambda: self._deal_repack('reject', item, match)))
        if appid and any(g.get('appid') == appid for g in self._games):
            rows.append(("Show game", G['play'], lambda: self.theatre.show_game_for(appid)))
        if rows:
            self.theatre_sheet.choose(title, rows, sub=sub)

    def _reader_options(self, item: dict):
        """X on a story: the article in the browser (leaves Theatre on), or
        its link copied. https only."""
        url = gamedb.safe_url(item.get('link') or item.get('url'))
        rows = []
        if url:
            rows.append(("Open the article · leaves Theatre", G['external'],
                         lambda: QDesktopServices.openUrl(QUrl(url))))
            rows.append(("Copy link", G['copy'] if 'copy' in G else G['check'],
                         lambda: QApplication.clipboard().setText(url)))
        if rows:
            self.theatre_sheet.choose(item.get('title') or "Story", rows)

    def _open_library_sheet(self):
        if self._theatre and not self.theatre.details.isVisible():
            self.theatre.open_library_sheet(self.theatre_sheet)
            self._update_hints()

    def _save_theatre_library(self, state: dict):
        self.prefs.theatre_library = dict(state)
        self.prefs.save()

    def _theatre_together(self, key: str):
        """Sort & filter's Play together…: the picker in Theatre's modal;
        Show N games sets Theatre's Library, not the desktop filter."""
        if self._theatre:
            self._play_together(key or None, theatre=True)

    # ---- Theatre's settings sheet and Your week (w-63) ----
    def _theatre_setting(self, key: str, value):
        """A row of Theatre's settings changed: save it the way desktop
        Settings does, and show the same value there if it is built."""
        if key.startswith('event.'):               # a knob of the worn event: no restyle
            worn = seasons.worn(self.prefs.appearance, self.prefs.events, self._events_cat)
            if worn:
                self.set_event_knobs(worn[0].key, {key[6:]: value})
            self.theatre_settings.sync_event_enabled()
            self.sounds.play('move')
            self.theatre.refresh_ribbon()
            return
        if key in APPEARANCE_KEYS:
            ap = {**(self._ap_pending or self.prefs.appearance), key: value}
            self._queue_appearance(ap)          # coalesced: a held D-pad restyles once
            if self.page_built(self.SETTINGS):
                self.settings.appearance.load(ap)
            self.sounds.play('move')
            self.theatre.refresh_ribbon()
            return
        self._apply_controls({key: value})
        if self.page_built(self.SETTINGS):
            self.settings.set_controls(self.prefs.controls)
        if key == 'week_home':
            self._feed_theatre_week()
        if key == 'insight_home':
            self._feed_theatre_insights()
        if key in ('volume', 'sounds'):
            self.sounds.sample()                # at the new level; turning them on says so
        else:
            self.sounds.play('move')            # a step (A's select already sounded)
        self.theatre.refresh_ribbon()           # the Ribbon's Settings show the new value

    def _ribbon_moved(self, d: int):
        """A move in Theatre's Ribbon: the move sound, the background's
        ribbon glides a step, the hints follow the item."""
        self.sounds.play('category' if self.theatre.ribbon.last_move == 'category' else 'move')
        self.background.ribbon_step(d)
        self._update_hints()

    # ---- Theatre's sounds and tint (w-65) ----
    def _sound_problem(self, text: str):
        """Sounds can't play (or can again): Settings says so under the switch."""
        self.theatre_settings.sound_problem = text
        st = self.pages.get(self.SETTINGS)
        if isinstance(st, SettingsPage):        # not the lazy spot, nor while it's built
            st.set_sound_problem(text)

    def _sound_move(self):
        self.sounds.play('move')

    def _sound_launch(self, _game):
        self.sounds.play('launch')

    def _game_tint(self, g: dict | None):
        """A game's art colour for the background (None: the accent)."""
        return dominant_color(art_source(g, HERO_KINDS)[0]) if g else None

    def _theatre_tint(self, g):
        if self._theatre:
            self.background.set_tint(self._game_tint(g))

    def _desk_tint(self, color):
        """Desktop Home's hero: its colour, unless Theatre owns the tint."""
        if not self._theatre:
            self.background.set_tint(color)

    def _theatre_all_settings(self):
        """The sheet's foot: the desktop's Settings, at Controls and Theatre."""
        self.set_theatre(False)
        self._open_settings('playing', 'theatre_on_pad')

    # ---- Theatre's ACCOUNTS rows (w-237) ----
    def _feed_theatre_accounts(self):
        """What config.toml and the last friends answer say now, then each
        store's status from the CLI. Settings is never built for this."""
        self._push_theatre_accounts()
        for spec in STORE_ACCOUNTS:
            cli_json(list(spec['status']), partial(self._theatre_store_done, spec['key']))

    def _theatre_store_done(self, key: str, data, err):
        self._theatre_stores[key] = (data, err or '')
        self._push_theatre_accounts()

    def _push_theatre_accounts(self):
        c = self.config
        have_key = bool(c.get('steam_web_api_key') or os.environ.get(STEAM_KEY_ENV)) \
            or gamedb.friends_live()
        sts = accounts.all_statuses(
            [(s['key'], s['label'], *self._theatre_stores.get(s['key'], (None, '')))
             for s in STORE_ACCOUNTS],
            (bool(c.get('gamedb_cfg_enabled')), bool(c.get('gamedb_url')),
             bool(c.get('gamedb_token') or os.environ.get('NEXUS_GAMEDB_TOKEN'))),
            bool(c.get('api_key')),
            (FRIENDS.data, bool(c.get('friends_enabled')), have_key))
        try:
            self.theatre_settings.set_accounts(sts)
        except RuntimeError:                    # closing down
            pass

    def _theatre_account(self, key: str, verb: str, row: str):
        """A on an account in Theatre's sheet: sync, refresh friends, or the
        desktop's Settings at the row that sees to it (sign-in, a key)."""
        if verb == 'sync':
            spec = next((s for s in STORE_ACCOUNTS if s['key'] == key), None)
            if spec is not None:
                self._on_request(list(spec['sync']), spec['reading'], False, 'task')
            return
        if verb == 'refresh':
            cli_json(['--friends', '--refresh', '--json'], self._theatre_friends_done, 120000)
            return
        self.theatre_settings.close_sheet(restore=False)
        self.set_theatre(False)
        self._open_settings('accounts', row or key)

    def _theatre_friends_done(self, data, err):
        if self.page_built(self.SETTINGS):
            self.settings._friends_done(data, err)      # it keeps FRIENDS too
        else:
            FRIENDS.set_answer(data)
        self._push_theatre_accounts()

    def _feed_theatre_week(self, ttl: float = 60):
        """Your week on Theatre's Home, from `--history` (as the Play time
        widget; ttl 0 right after a game). Hidden while the setting is off."""
        if not self.prefs.controls.get('week_home', True):
            self.theatre.set_week(None, on=False)
            return
        cli_json(['--history', '--json'], self._week_arrived, 30000, ttl=ttl)

    def _feed_theatre_insights(self, fresh: bool = False):
        """On this day, Game of the day and Next milestones on Theatre's Home
        (w-144), from the insights answer Home's widgets share (same args, so
        the same memo). Ask first: a fresh memo answers before cli_json returns."""
        if not self.prefs.controls.get('insight_home', True):
            self.theatre.set_insights(None, on=False)
            return
        if fresh:
            cli_cache_forget(['--insights', '--json'])      # a session just ended
        cli_json(['--insights', '--json'], self._insights_arrived, 30000, ttl=300)

    def _insights_arrived(self, data, _err=''):
        self.theatre.set_insights(data, self.prefs.controls.get('insight_home', True))

    def _week_arrived(self, data, _err=''):
        per = (data or {}).get('periods') or {}
        self.theatre.set_week(per.get('week'), int(per.get('current_streak') or 0),
                              self.prefs.controls.get('week_home', True), per.get('today'))

    def _tell_rescued(self):
        """library.json was damaged at this start (prefs.py): say what is in
        use now and where the damaged file went. Stays until closed."""
        got = LibraryPrefs.rescued
        if not got or not alive(self):
            return
        LibraryPrefs.rescued = None
        text = ("Your settings file was damaged. Your favourites, shelves and Home are back "
                "as they were when Nexus last started." if got['restored'] else
                "Your settings file was damaged and there was no copy to go back to, so your "
                "favourites, shelves and Home start fresh.")
        kept = got['kept']
        self.toast(text + (f" The damaged file is kept as {kept.name}." if kept else ""),
                   'warn', [("Show it", lambda: QDesktopServices.openUrl(
                       QUrl.fromLocalFile(str(kept.parent))))] if kept else None, 0)

    def _note_version(self, used_before: bool):
        """Remember this version; on the first start of a newer one, show its
        "What's new" once Home is up. Not during first-run setup, nor in tests
        (NEXUS_NO_SETUP)."""
        seen = self.prefs.last_seen_version
        if seen == __version__:
            return
        show = updates.show_whats_new(seen, __version__, used_before) \
            and not self._first_run and not os.environ.get('NEXUS_NO_SETUP')
        self.prefs.last_seen_version = __version__
        if not self._first_run:                 # setup saves it when it's done (w-15)
            self.prefs.save()
        if show and updates.whats_new():
            QTimer.singleShot(1200, lambda: alive(self) and self.show_whats_new())

    def offer_season(self, today: date, catalogue=None) -> bool:
        """A theme event's offer (w-176, any event since w-197): one opt-in
        toast in its window, once per window. Never in Theatre (the toast is
        the desktop's) nor over a look that is already the event's. `today`
        comes from the caller; `catalogue` replaces the bundled events (tests).
        "Try it" is one restyle; closing counts as declining."""
        kw = {} if catalogue is None else {'seasons': catalogue}
        s = seasons.should_offer(self.prefs.events, self.prefs.appearance, today, **kw)
        if s is None or self._theatre:
            return False
        self.prefs.events = seasons.mark_offered(self.prefs.events, s, today)
        self.prefs.save()                       # asked once, whatever the answer
        self.toast(seasons.offer_text(s), 'info',
                   [("Try it", lambda: self.try_season(s, today)),
                    (seasons.decline_text(s), lambda: None)], 0)
        return True

    def check_events(self, today: date, force: bool = False) -> bool:
        """What start-up does for theme events, again for a Nexus that keeps
        running (w-238): on a new day (the 30-minute timer) or on leaving
        Theatre (force), bring the user's own look back when the event is
        over, then make the offer that is due. Never in Theatre. True when
        the look came back or an offer was shown."""
        if self._theatre or (not force and today == self._event_day):
            return False
        self._event_day = today
        before = self.prefs.appearance
        text = seasons.settle_prefs(self.prefs, today, self._events_cat)
        after = self.prefs.appearance
        if after != before:                     # settle_prefs saved it; now restyle
            self.prefs.appearance = before
            self.set_appearance(after)
        if text:
            self.toast(text)
        offered = self.offer_season(today, catalogue=self._events_cat)
        return bool(text) or offered

    def try_season(self, s, today: date):
        intro = self.cover_intro(s)             # over the page before it changes its look
        self.prefs.events = seasons.after_try(self.prefs.events, self.prefs.appearance, s, today)
        self.set_appearance({**self.prefs.appearance, **seasons.season_look(s)})
        if intro is not None:
            QTimer.singleShot(0, lambda: alive(intro) and intro.play())

    def cover_intro(self, s, show=None, record=None):
        """The event's intro, covering the window and ready to play(); None when
        there is nothing to show or this isn't the moment (gui/intro.py)."""
        from . import intro
        show = show or intro.OPENING
        if self.intro is not None or not intro.has_intro(s, show) or not intro.allowed(show) \
                or not self.isVisible() or self.isMinimized() or now_playing(self._games) is not None:
            return None
        music = None
        saved = (self.prefs.events['by_key'].get(s.key) or {}).get('knobs')
        if intro.motion.level() == 'full' \
                and seasons.knobs_for(s, self.prefs.appearance, saved).get('sounds'):
            music = FilmMusic.load(self, intro.music_file(s.key, show))
        self.intro = intro.IntroOverlay(self.background, s, show, record, music)
        self.intro.finished.connect(self._intro_over)
        self.intro.cover()
        self.focus_ring.update()                # it draws above everything: not over this
        return self.intro

    def _intro_over(self):
        self.intro = None
        self.focus_ring.update()
        self.toasts.raise_()

    def cover_theatre_intro(self):
        """Theatre's own intro (its knob on, the event's look worn), covering the
        window before the switch: once each time Nexus runs. None: just open."""
        from . import intro
        key = EVENT.get('key')
        if not key or key in self._theatre_intros or not EVENT['knobs'].get('theatre_intro'):
            return None
        ev = next((e for e in self._events_cat if e.key == key), None)
        over = self.cover_intro(ev, intro.THEATRE, self.record_place)
        if over is not None:
            self._theatre_intros.add(key)
        return over

    def play_intro(self, s):
        """Settings › Special events, "Replay the intro"."""
        over = self.cover_intro(s)
        if over is not None:
            over.play()

    def show_whats_new(self):
        """This version's notes as cards in the sheet, with the full release
        notes a click away."""
        url = updates.release_url()
        self.sheet.notes(f"What's new in Nexus {__version__}", updates.whats_new(), [
            ("Got it", G['check'], lambda: None),
            ("Full release notes", G['external'],
             lambda: QDesktopServices.openUrl(QUrl(url)))],
            empty="No notes for this version here. The release page has them all.")

    def open_setup(self):
        """The Setup page (w-104), with its facts asked in the background:
        `--setup-facts` (drives, torrent client, what blocks an install) and,
        once the library has loaded, what it found."""
        self._setup_first = self._first_run
        self.setup.open(load_config(), self.prefs.appearance)
        if self._loaded:
            self.setup.set_found(found_counts(self._games))
        cli_json(['--setup-facts', '--json'], self.setup.set_facts, 30000)
        self.go(self.SETUP)

    def _setup_finished(self, updates: dict, opts: dict):
        if updates:
            try:
                save_config(updates)
            except (ConfigError, OSError) as e:
                self.toast(f"Couldn't save the setup — {e}", 'error', None, 0)
                return
        self.prefs.setup_done = True
        self.prefs.save()
        self.config = load_config()
        if self.page_built(self.SETTINGS):         # else it loads when first opened
            self.settings.load()
        self._apply_repacks()
        self._sync_deals()
        self.set_appearance({**self.prefs.appearance, **opts['appearance']})
        self.go(self.HOME)
        self.reload_library()
        # Theatre waits for setup on a first run (--theatre, Start in Theatre).
        first, self._setup_first = getattr(self, '_setup_first', False), False
        if self._theatre_wanted:
            self._theatre_wanted = False
            self.set_theatre(True)
        elif first:
            self.theatre_on_start()
        if opts.get('agent'):
            # Step 3 said what it installs, so no second question here.
            self._background_changed('agent', True, ask=False)
        else:
            self.toast("All set. Settings has everything, and Ctrl+K finds anything.",
                       'success', None, 6000)

    def _import_settings(self, path: str):
        """Settings → Back up & move → Import…: what it would change (a dry
        run), a question, then the import and a restart to load it all."""
        def planned(plan, err):
            if not alive(self):
                return
            if not plan or not plan.get('ok'):
                msg = (plan or {}).get('error') or err or "it couldn't be read"
                self.toast(f"Not imported — {msg}", 'error', None, 0)
                return
            parts = [f"Replaces {len(plan['replace'])} settings file(s) (the old ones are kept "
                     "as .bak)."]
            if plan['keep_secrets']:
                parts.append("Keeps this PC's keys and tokens.")
            parts.append(f"Games: {len(plan['games_added'])} added, "
                         f"{len(plan['games_here'])} already here"
                         + (f", {len(plan['games_missing'])} not on this PC ("
                            + ", ".join(g['name'] for g in plan['games_missing'][:3])
                            + ("…" if len(plan['games_missing']) > 3 else "")
                            + ") — reinstall those, or put their folders back" if
                            plan['games_missing'] else "") + ".")
            parts.append("Nexus restarts afterwards to load everything.")
            self.confirm("Import these settings?", " ".join(parts), "Import and restart",
                         lambda: cli_json(['--import-settings', path, '--json'], imported,
                                          60000), danger=False)

        def imported(r, err):
            if not alive(self):
                return
            if not r or not r.get('ok'):
                self.toast(f"Not imported — {(r or {}).get('error') or err}", 'error', None, 0)
                return
            self.restart()
        cli_json(['--import-settings', path, '--dry-run', '--json'], planned, 60000)

    def restart(self):
        """Start Nexus again once this one is gone (the new one would hand its
        arguments to us and exit while we still listen), then quit."""
        exe, *args = platform.gui_command(NX.REPO)
        QProcess.startDetached(exe, [*args, '--restarted'])
        self.quit_after_jobs()

    def _background_changed(self, what: str, on: bool, ask: bool = True):
        """Settings → Background. The agent is a systemd user service: ask
        before installing one, then let the CLI switch it. On Windows the
        same switch is Start with Windows (a Startup-folder shortcut to
        `nexus --hidden`), which needs no question; it turns the tray on too,
        since that's where Nexus then starts."""
        if what != 'agent':
            return
        st = self.settings
        startup = not has('systemd_agent')

        def switch():
            def done(data, err):
                if not alive(self):
                    return
                data = data or {}
                st.set_agent_status(data)
                errs = data.get('errors') or ([err] if err and not data else [])
                if errs:
                    name = "Start with Windows" if startup else "the background agent"
                    self.toast(f"Couldn't switch {name} — {errs[0]}", 'error', None, 0)
                    return
                tray = startup and on and tray_available() \
                    and not self.prefs.controls.get('close_to_tray')
                if tray:
                    self._apply_controls({'close_to_tray': True})
                    st.set_controls(self.prefs.controls)
                if startup:
                    self.toast("Nexus starts in the tray when you sign in to Windows"
                               + (" — closing the window now keeps it there too." if tray
                                  else ".") if on else
                               "Nexus no longer starts with Windows.", 'success', None, 6000)
                else:
                    self.toast("Nexus keeps working in the background now." if on else
                               "The background agent is off.", 'success', None, 5000)
            cli_json(['--agent-enable' if on else '--agent-disable', '--json'], done, 60000)
        if not on or startup or not ask:
            switch()
            return
        self.confirm("Keep Nexus working in the background?",
                     "Adds a systemd user service (nexus-agent) that starts with your "
                     "session. It installs finished torrents, says when a repack is ready "
                     "and sends your alerts while this window is closed. Turn it off here "
                     "any time.", "Turn it on", switch, danger=False)
        # Until it's confirmed and done, the checkbox shows what's true.
        st.set_agent_status(st._agent_state or {})

    # ---- closing ----
    QUIT_GRACE_MS = 6000          # cancelled jobs get this long to stop before SIGKILL

    def _ask_tray_first_close(self) -> bool:
        """The first close with a tray available and no choice made yet (w-106,
        asked here, not in Setup): Keep running / Quit, remembered. True when
        the question is up (the close waits for the answer)."""
        if self.tray is not None or self._quitting or self._tray_quit \
                or self.prefs.close_to_tray_set or not tray_available():
            return False
        self.raise_()
        self.activateWindow()

        def keep():
            self._apply_controls({'close_to_tray': True})       # makes the tray
            self.close()

        def quit_():
            self._apply_controls({'close_to_tray': False})
            self.close()

        self._clear_for_modal()
        self._modal().open(
            "Keep Nexus running when you close the window?", None, "Keep running", keep,
            text="It stays in the tray, so downloads, installs and alerts carry on. "
                 "Quit it from the tray menu. You can change this in "
                 "Settings › Alerts › While Nexus is closed.",
            glyph=G['info'], extra=("Quit", G['close'], quit_), extra_danger=False)
        self._update_hints()
        return True

    def closeEvent(self, ev):
        if self._ask_tray_first_close():
            ev.ignore()
            return
        if self.tray is not None and not self._quitting and not self._tray_quit:
            ev.ignore()                     # to the tray: the watchers keep going
            self.hide()
            if not self._tray_told:
                self._tray_told = True
                notify_desktop("Nexus is still running",
                               "It's in the tray. Quit it from the tray menu.")
            return
        self._tray_quit = False
        if not self._quitting and self._flush_base():
            ev.ignore()                     # a base edit still waiting: saved, then closed
            self._close_when_idle = True
            return
        parts = self._quit_reasons()
        if self._quitting or not parts:
            self._slow_quit()
            ev.accept()
            return
        ev.ignore()
        self.raise_()
        self.activateWindow()
        self.confirm("Still working", "\n\n".join(parts), "Quit anyway",
                     self.quit_after_jobs)

    def _flush_base(self) -> bool:
        """Settings › Base launch profile's debounced edit, sent now (w-186).
        True when a save went out."""
        if self.SETTINGS in self._lazy:
            return False
        page = self.settings.base_page
        return page is not None and page.flush(force=True)

    def _quit_reasons(self) -> list[str]:
        """Why quitting now would lose work (running jobs, games waiting for
        Steam to close), one paragraph each; [] when nothing would."""
        active = self.jobs.active()
        waiting = [p[0] for p in self.gate.pending]
        parts = []
        if active:
            parts.append(f"{len(active)} job(s) are still running ({active[0].title}). "
                         f"Quitting stops them.")
        if waiting:
            parts.append(f"Waiting for Steam to close: {', '.join(waiting)}. New games are "
                         f"added to Steam next time Nexus starts; anything else is dropped.")
        return parts

    def show_from_tray(self, page: str | None = None):
        self.show()
        self.bring_to_front()
        if page:
            self.go(page)

    def quit_from_tray(self):
        """Quit for real; with jobs running, the window comes back to ask."""
        self._tray_quit = True
        if self.jobs.active() or self.gate.pending:
            self.show_from_tray()
        self.close()

    def sync_tray(self):
        """Create or remove the tray icon to match Settings → Background."""
        want = self.prefs.controls.get('close_to_tray') and tray_available()
        if want and self.tray is None:
            self.tray = Tray(self)
        elif not want and self.tray is not None:
            self.tray.close()
            self.tray = None
            if not self.isVisible():
                self.show_from_tray()

    def quit_after_jobs(self):
        """Cancel every job, then close once they've all stopped (or after
        QUIT_GRACE_MS, killing what's left). Closing straight away killed
        setup.exe/wine mid-write: the SIGTERM → SIGKILL grace never ran."""
        self._quitting = True
        for j in self.jobs.active():
            j.cancel()
        if self.jobs.active():
            self.toast("Stopping running jobs…", 'info', None, self.QUIT_GRACE_MS)
        self._quit_deadline = time.monotonic() + self.QUIT_GRACE_MS / 1000
        self._quit_timer.start()

    def _quit_poll(self):
        left = self.jobs.active()
        # An elevated installer can't be stopped: wait for it, however long.
        if left and (time.monotonic() < self._quit_deadline
                     or any(j.elevated for j in left)):
            return
        self._quit_timer.stop()
        for j in left:
            if j.proc is not None and j.proc.state() != QProcess.ProcessState.NotRunning:
                j.proc.kill()
                j.proc.waitForFinished(1000)
        self.close()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .actions import ActionSheet, TrailerOverlay  # noqa: E402
from .activity import ActivityPage, ActivityStrip  # noqa: E402
from .artpicker import ArtPickerPage  # noqa: E402
from .config import ConfigError, load_config, save_config, steam_running  # noqa: E402
from .customise_panel import HomePage  # noqa: E402
from .dashboard import Dashboard  # noqa: E402
from .home_facts import system_badge  # noqa: E402
from .deals import action_items, DealsPage  # noqa: E402
from .downloads import IN_LIBRARY  # noqa: E402
from .details import DetailsPanel  # noqa: E402
from .downloads import DownloadsPage  # noqa: E402
from .gameinfo import is_installed, now_playing  # noqa: E402
from .input import (ControllerInput, focus_and_reveal, FocusRing, HintBar,  # noqa: E402
    install_input_mode, SpatialNav)
from .install import InstallPage, RepackWatcher  # noqa: E402
from .friends import FRIENDS, PRESENCE_MS  # noqa: E402
from .jobs import cli_cache_forget, cli_json, in_thread, JobManager  # noqa: E402
from .make_room import MakeRoom  # noqa: E402
from .modal import Modal  # noqa: E402
from .setup import found_counts, SetupPage  # noqa: E402
from .palette import action_entries, CommandPalette  # noqa: E402
from .tray import Tray, tray_available  # noqa: E402
from .updater import Updater  # noqa: E402
from .home_view import HomeView  # noqa: E402
from .newspage import NewsPage  # noqa: E402
from .prefs import LibraryPrefs  # noqa: E402
from .protonpage import ProtonPage  # noqa: E402
from .quickmenu import QuickMenu  # noqa: E402
from .settings import SettingsPage  # noqa: E402
from .settings_accounts import STEAM_KEY_ENV, STORE_ACCOUNTS  # noqa: E402
from .settings_play import torrent_problem  # noqa: E402
from . import accounts  # noqa: E402
from .storage import StoragePage  # noqa: E402
from .report_page import ReportPage  # noqa: E402
from .system import HealthPage, PlayHistoryPage, SystemPage  # noqa: E402
from .theatre import (AttractOverlay, CategoryPrefs, CursorHider, THEATRE_SCALE,  # noqa: E402
    TheatreSearch, TheatreView)
from .theatre_settings import APPEARANCE_KEYS, TheatreSettings  # noqa: E402
from .sounds import FilmMusic, UiSounds  # noqa: E402
from .art import art_source, dominant_color, HERO_KINDS  # noqa: E402
from .widgets import (GradientBackground, notify_desktop, refresh_icons, SteamGate,
    ToastHost)  # noqa: E402
