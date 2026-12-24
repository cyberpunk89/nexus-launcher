"""Nexus — game launcher, FitGirl repack installer and Proton manager (PyQt6).

Drives the `nexus-cli` backend via QProcess (every read is a JSON command,
every change a queued job) and reads artwork from disk for display.

Layout: a sidebar (Library / Activity / Storage / Health / Settings) and a
stacked page area. Everything happens inside the one window — tiling and
scrolling compositors (niri) float every dialog, so dialogs are kept to file
pickers and the quit-while-busy question. Jobs report as Activity cards, a
strip under the library and toasts; the raw console is a debug view.

The visual language follows the protongen design system (Rosé Pine dark):
token-driven color/space/radius/type, a two-radial-gradient window background,
translucent cards, one accent with semantic status colors, and pill badges.
Two things in that spec have no Qt equivalent and are approximated here:
`backdrop-filter` blur (Qt cannot blur what is behind a widget — translucent
fills are composited over the gradient instead) and `outline-offset` focus rings
(drawn as a 2px accent border on the element itself).

The code lives in the modules of this package, one per area (common, theme
and fmt are the base layers; app has main()). This module re-exports the names
the launchers and the tests ask it for, as `nexus.gui.<name>`; to patch a name in tests, use
tests/patching.py (each module imports what it uses).
"""

from .common import (
    _REPO, alive, APPLICATIONS_DIR, CLI, cli_args, CLI_BIN, COLLECTION_NAMES, CONFIG_PATH,
    DATA_DIR, DESKTOP_PATH, HOME, ICON_PATH, INSTALL_BASE_DEFAULT, LEGACY_DESKTOP)  # noqa: F401
from .common import COLLECTION_LOOK  # noqa: F401
from .theme import (
    _hex_ok, accent_pair, ACCENTS, APPEARANCE_DEFAULT, apply_appearance, build_stylesheet,
    contrast, CORNERS, FONTS, FS, G, GRAD, LOOK, MONO_STACK, normalize_appearance, P, PAL,
    pill, PILL_H, pill_qss, R, R_BASE, resolve_fonts, SP, THEMES, TILE_W, DARK_STATUS,
    DAWN_STATUS, is_light, PRESET_KEYS, PRESETS, scaled, SETUP_THEMES, ui_scale)  # noqa: F401
from .theme import collection_look  # noqa: F401
from .fmt import fmt_duration, fmt_size  # noqa: F401
from .widgets import (
    ask, FlowLayout, GradientBackground, label, MasonryLayout, notify_desktop, NoWheelCombo,
    SegmentedControl, short_path, soft_wrap, Toast, ToastHost)  # noqa: F401
from .art import (
    _PLACEHOLDERS, anim_ms, ART, art_lookup, ArtCache, cover_image, cover_pixmap,
    dominant_color, fit_image, PLACEHOLDER_BYTES, placeholder_pixmap, pixmap_bytes,
    rounded_pixmap, screen_pixmap, thumb_image, THUMB_MIN_BYTES)  # noqa: F401
from .jobs import (
    _CLI_MEMO, _FILE_RE, _INSTALL_STEPS, _SILENT_STEP, cli_cache_clear, cli_json, CliQuery,
    in_thread, Job, JobManager, match_running)  # noqa: F401
from .activity import (
    ActivityCard, ActivityPage, ActivityStrip)  # noqa: F401
from .tiles import (
    GameTile)  # noqa: F401
from .prefs import LibraryPrefs  # noqa: F401
from . import prefs  # noqa: F401
from .gameinfo import (
    anticheat_warning, compat_facts, is_installed, now_playing, play_enabled, play_label,
    played_minutes, session_minutes, session_unlocks, SOURCE_LABEL)  # noqa: F401
from .actions import (
    about_html, action_glyph, ActionSheet, build_game_menu, game_actions)  # noqa: F401
from .overlay import Overlay  # noqa: F401
from . import modal  # noqa: F401
from nexus.picks import (
    featured_games, pick_kicker, surprise_pick, VIBES, vibe_pools)  # noqa: F401
from .library import KeepPlace, LibraryView, ListView  # noqa: F401
from .shelves import shelf_page_target, ShelfRow  # noqa: F401
from .hero import Dwell, HeroCarousel  # noqa: F401
from .home_view import HomeView  # noqa: F401
from .dashboard import (
    _game_store_id, _visible_games, ClickRow, DASH_BG_LABELS, dash_cols, dash_default,
    dash_kind_defaults, DASH_DEFAULT_SIZE, DASH_DENSITY, DASH_KINDS, DASH_MERGED,
    DASH_MERGED_SHOWN, dash_move, dash_normalize, DASH_OPTIONS, DASH_VERSION, dash_grid,
    DASH_ROWS, dash_pack, DASH_PLACE_AFTER, DASH_SIZES, DASH_WIDGETS, Dashboard, DashWidget,
    DealsWidget, game_row, DASH_STYLE_LABELS, mark_duplicates, NewsWidget, stage_height,
    StageArt, SPEC, WidgetSpec, PickWidget, pick_note, save_rows, system_badge, system_status,
    SystemWidget, UpdatesWidget, WeekWidget)  # noqa: F401
from .layouts import clean_layouts, dash_preset, layout_for, MAX_LAYOUTS  # noqa: F401
from .layouts_bar import TimeRuleBody  # noqa: F401
from .customise_panel import CustomisePanel  # noqa: F401
from .foryou import MomentRow, StripItem  # noqa: F401
from .details import DetailsPanel, Disclosure, ElideLabel, HeroBanner  # noqa: F401
from .launchpanel import LaunchPanel, LaunchTile, tile_edit, tile_ops  # noqa: F401
from .friends import AvatarStack, FRIENDS, playing_now, who_text  # noqa: F401
from .storage import StoragePage  # noqa: F401
from .protonpage import (
    ProtonPage)  # noqa: F401
from .newspage import elide_lines, NewsArt, NewsFeature, NewsPage  # noqa: F401
from .deals import deal_links, deal_was, DealArt, DealCard, DealsPage, DealSpotlight  # noqa: F401
from .downloads import DownloadsPage, theatre_rows, torrent_state  # noqa: F401
from . import artpicker  # noqa: F401
from .system import (
    achievement_view, HealthPage, MinuteBars, play_rows, PlayHistoryPage, WeekBars)  # noqa: F401
from . import report_page  # noqa: F401
from .settings import AppearanceCard, SettingsPage  # noqa: F401
from .install import (
    InstallPage, base_new_games, protongen_has_default, RepackWatcher)  # noqa: F401
from .config import load_config, save_config, steam_running, toml_update  # noqa: F401
from .input import ControllerInput  # noqa: F401
from .theatre import AttractOverlay, search_games, THEATRE_SCALE, TheatreSpotlight  # noqa: F401
from . import theatre_discover  # noqa: F401
from .theatre_settings import CouchRow, TheatreSettings  # noqa: F401
from .theatre_game import fact_text, SECTIONS, TheatreRow, TheatreShot  # noqa: F401
from .topbar import CollectionChip, TopBar, Wordmark  # noqa: F401
from .topbar import CollectionLookPicker  # noqa: F401
from . import win_library  # noqa: F401
from . import win_categories  # noqa: F401
from . import win_collections  # noqa: F401
from . import win_friends  # noqa: F401
from . import win_nav  # noqa: F401
from . import win_controller  # noqa: F401
from .win_play import last_exit_code, PlayMixin  # noqa: F401
from . import win_downloads  # noqa: F401
from . import win_actions  # noqa: F401
from .palette import Entry, fuzzy_score, page_entries, rank  # noqa: F401
from .tray import recent_games, Tray, tray_available  # noqa: F401
from .updater import Updater  # noqa: F401
from .setup import SetupPage  # noqa: F401
from .window import MainWindow  # noqa: F401
from .app import (
    ensure_icon, forward_to_running, install_desktop_entry, install_excepthook, INSTANCE,
    InstanceServer, main)  # noqa: F401
