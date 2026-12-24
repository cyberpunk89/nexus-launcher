"""The Settings page: an Overview, then one category at a time (Look and
feel, Library, Playing, Installing, Alerts, Accounts and keys, System),
each in groups with an Advanced disclosure at its foot, and a search across
all of them. Everything saves itself — a switch or a menu when it
changes, a text field when you leave it — so there is no Save button to
find and nothing is lost by walking away."""

import os

from PyQt6.QtCore import pyqtSignal, QEasingCurve, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLineEdit, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget)


from nexus import events, gamedb, stats
from nexus.features import has

from .theme import G, P, SP
from . import accounts, motion, seasons
from .motion import anim_ms
from .theme import MS
from .settings_accounts import (AccountsMixin, ITAD_KEY_ENV, LIBRARY_NOTE, SESSIONS_NOTE,
    STEAM_KEY_ENV, STEAM_KEY_RE, STEAMID_RE, token_note)
from .settings_controls import NavDot, SettingRow, SettingsCategory, SettingsSection
from .settings_look import AppearanceCard, LookMixin
from .settings_overview import OverviewMixin, SettingsOverview
from .settings_play import LOCAL_URL_RE, PlayMixin
from .settings_system import SystemMixin
from .settings_accounts import SGDB_KEY_URL, STEAM_KEY_URL, TOKEN_NOTE  # noqa: F401
from .settings_controls import Switch  # noqa: F401
from .settings_look import Swatch, THEMES_SHOWN  # noqa: F401


# Old section keys (links, palette history) and where they live now.
OLD_KEYS = {'appearance': ('look', None), 'controls': ('playing', None),
            'running': ('playing', 'proton'), 'artwork': ('accounts', 'sgdb_key'),
            'gamedb': ('accounts', 'deals'), 'torrent': ('installing', 'torrent_client'),
            'background': ('alerts', 'agent'), 'backup': ('system', 'backup'),
            'about': ('system', 'version')}


class SettingsPage(SystemMixin, AccountsMixin, PlayMixin, LookMixin, OverviewMixin, QWidget):
    """Edits the config.toml keys the GUI owns; everything else in the file
    (comments, unknown keys) is preserved by save_config(). Library
    preferences (controls, show-owned, appearance) go to library.json through
    the window, as signals."""
    request = pyqtSignal(list, str, bool, str)
    saved = pyqtSignal(bool)            # proton_changed
    controls_changed = pyqtSignal(dict)  # a library preference, applied at once
    background_changed = pyqtSignal(str, bool)   # ('agent' | 'tray', on)
    import_wanted = pyqtSignal(str)              # a settings file to look at, then import
    setup_wanted = pyqtSignal()                  # "Run setup again"
    whats_new_wanted = pyqtSignal()              # About: "What's new"
    update_found = pyqtSignal(dict)              # "Check for updates" found one (the Updater)
    update_wanted = pyqtSignal()                 # About: Update / Restart to update
    go_back_wanted = pyqtSignal()                # About: Go back to <version> (Linux git clone)
    sound_test_wanted = pyqtSignal()             # Controls: "Test sound"
    library_stale = pyqtSignal()                 # GOG signed out: its owned rows go
    event_act = pyqtSignal(str, str)             # Special events: (event key, try | use | back)
    event_knob = pyqtSignal(str, str, object)    # Customise: (event key, knob, value)

    NAV_W, RAIL_W = 228, 60
    COL_W, BASE_COL_W = 780, 1040  # the column; wider for the base profile's two (w-186)
    COMPACT_BELOW = 960            # narrower: the list becomes an icon rail

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._compact = False
        page = QHBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._build_nav())
        self.scroll = scroll_page()
        host = QWidget()
        self.scroll.setWidget(host)
        page.addWidget(self.scroll, 1)
        center = QHBoxLayout(host)
        center.setContentsMargins(SP['6'], SP['4'], SP['6'], SP['8'])
        center.addStretch(1)
        col = self.col = QWidget()
        col.setMaximumWidth(self.COL_W)
        col.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        center.addWidget(col, 6)
        center.addStretch(1)
        self.content = QVBoxLayout(col)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(SP['6'])
        self.error = label("", "Banner", wrap=True)
        self.error.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        self.error.setVisible(False)
        self.content.addWidget(self.error)
        self.no_match = label("", "Empty", wrap=True)
        self.no_match.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.no_match.setVisible(False)
        self.content.addWidget(self.no_match)

        # One category shows at a time (Overview first); a search shows
        # every category with a match, one under the other.
        self.categories: dict[str, SettingsCategory] = {}
        self.groups: dict[str, SettingsSection] = {}    # 'installing.torrent'
        self.row_of: dict[QWidget, SettingRow] = {}
        self.base_page = None                   # Playing › Base launch profile (Linux)
        self.appearance = AppearanceCard()
        self._ev_state = {'block': events.clean_events(None), 'cat': seasons.SEASONS,
                          'today': None}
        self._win = None                        # the window, once attach()ed
        self.event_page = None
        self._build_look()
        self._build_events()
        self._build_library()
        self._build_playing()
        self._build_installing()
        self._build_alerts()
        self._build_accounts()
        self._build_system()
        for control, feature in ((self.heroic, 'heroic'), (self.runner, 'proton'),
                                 (self.proton, 'proton'), (self.al_proton, 'proton')):
            if not has(feature):                # a Linux-only setting
                self.row_of[control].set_available(False)
        self._index_rows()
        self._build_base_page()
        self._build_event_page()
        self.overview = SettingsOverview(self.categories)
        self.content.insertWidget(2, self.overview)
        self.overview.wanted.connect(self.open_at)
        self.overview.setup_wanted.connect(self.setup_wanted)
        self.appearance.changed.connect(self._appearance_changed)
        self._build_nav_items()
        self.content.addStretch()

        bar = self.scroll.verticalScrollBar()
        self._anim = QPropertyAnimation(bar, b"value", self)
        self._anim.setDuration(anim_ms(MS['slow']))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.setInterval(2500)
        self._flash.timeout.connect(self._saved_note_idle)
        for keys, slot in (("Ctrl+S", self.commit), ("Ctrl+F", self._focus_search)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

        self.cfg = {}
        self._current = 'overview'
        self._scroll_row: SettingRow | None = None
        self._torrent_problem: str | None = None
        self._proton_current = None
        self._loading = False
        self._loaded = False                    # nothing saves before the first load()
        self._pending = False                   # a text field edited, not yet saved
        self._invalid: dict[QWidget, str] = {}  # fields whose text can't be saved
        self.gamedb_changed = False
        self._agent_state = None
        self._wire()
        self.event_act.connect(self._win_act)
        self.event_knob.connect(self._win_knob)
        self.set_events(self._ev_state['block'])
        self._apply_filter()
        self._sync_accounts()

    # ---- building ----
    def _build_nav(self) -> QWidget:
        nav = self.nav = QWidget()
        nav.setObjectName("SettingsNav")
        nav.setFixedWidth(self.NAV_W)
        lay = QVBoxLayout(nav)
        lay.setContentsMargins(SP['5'], SP['4'], SP['3'], SP['4'])
        lay.setSpacing(SP['1'])
        # Title, save note and search: atop the list, or atop the content
        # when the window is narrow (see _set_compact).
        self.head = QWidget()
        head = QVBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, SP['2'])
        head.setSpacing(SP['1'])
        head.addWidget(label("Settings", "PageTitle"))
        self.saved_note = label("", "SavedNote", wrap=True)
        head.addWidget(self.saved_note)
        self._saved_note_idle()
        head.addSpacing(SP['2'])
        lay.addWidget(self.head)
        self.search = QLineEdit()
        self.search.setObjectName("SettingsSearch")
        self.search.setPlaceholderText("Search settings")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)            # r_search is a pill at 36
        self.search.addAction(QIcon(glyph_pixmap(G['search'], P['muted'], 14)),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search)
        self.nav_lay = lay
        self.nav_btns: dict[str, QPushButton] = {}
        lay.addStretch()                        # the foot: the profile, later (phase 5)
        return nav

    def _build_nav_items(self):
        """Overview, the six categories, then System, each set a little apart."""
        at = self.nav_lay.indexOf(self.head) + 1
        items = [('overview', "Overview", 'grid'),
                 *((k, c.title, c.glyph) for k, c in self.categories.items())]
        for i, (key, title, glyph) in enumerate(items):
            if key in ('look', 'system'):
                self.nav_lay.insertSpacing(at, SP['3'])
                at += 1
            b = QPushButton(amp(title))
            b.setObjectName("NavItem")
            b.setAccessibleName(title)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            set_glyph_icon(b, G[glyph], 16, 'muted', on_role='accent')
            b.clicked.connect(lambda _=False, k=key: self.open_at(k))
            self.nav_lay.insertWidget(at, b)
            at += 1
            self.nav_btns[key] = b
            if key == 'events':
                self.event_dot = NavDot(b)
            if key == 'accounts':               # an account needs you (w-237)
                self.accounts_dot = NavDot(b)

    def _add_category(self, key: str, title: str, glyph: str, grad: str,
                      desc: str, cls=None) -> SettingsCategory:
        cat = (cls or SettingsCategory)(key, title, glyph, grad, desc)
        self.content.addWidget(cat)             # parented first, then hidden
        cat.hide()
        self.categories[key] = cat
        return cat

    def _group(self, cat: SettingsCategory, key: str, title: str, glyph: str,
               desc: str = '', config_backed: bool = True) -> SettingsSection:
        sec = cat.group(SettingsSection(key, title, glyph, desc))
        sec.config_backed = config_backed
        self.groups[f'{cat.key}.{key}'] = sec
        return sec

    def _index_rows(self):
        """Every row by its full key ('playing.runner'), for links and tests;
        the palette finds a category by its rows' words too."""
        self.rows: dict[str, SettingRow] = {}
        for cat in self.categories.values():
            for row in cat.rows:
                row.key = f'{cat.key}.{row.key}'
                self.rows[row.key] = row
                cat._keys += ' ' + row._keys

    def _row(self, sec, title, desc, control, **kw) -> SettingRow:
        row = sec.add(SettingRow(title, desc, control, **kw))
        widget = control if isinstance(control, QWidget) else None
        if widget is not None:
            self.row_of[widget] = row
        return row

    def _field_row(self, sec, title, desc, edit, browse=False, extra=(), **kw) -> SettingRow:
        """A text field (plus a folder button or other buttons) on the right."""
        lay = QHBoxLayout()
        lay.setSpacing(SP['1_5'])
        lay.addWidget(edit, 1)
        if browse:
            b = QPushButton()
            b.setToolTip("Choose a folder")
            b.setFixedWidth(36)
            set_glyph_icon(b, G['folder'], 15)
            b.clicked.connect(lambda: self._browse(edit))
            lay.addWidget(b)
        for w in extra:
            lay.addWidget(w)
        row = sec.add(SettingRow(title, desc, lay, field=True, **kw))
        self.row_of[edit] = row
        return row

    @staticmethod
    def _secret(edit: QLineEdit) -> QLineEdit:
        """A password-style field with an eye at its end to show it."""
        return secret_field(edit)


    def _wire(self):
        """Switches and menus save when they change; text fields when you
        leave them (or press Enter). Library preferences go out as signals."""
        for e in (self.key, self.fr_key, self.fr_steamid, self.base, self.scan_dir,
                  self.scan_more, self.account,
                  self.gdb_url, self.gdb_token, self.gdb_device, self.itad_key, self.tor_url, self.tor_user, self.tor_pass,
                  self.tor_dir, self.tor_ratio):
            e.textChanged.connect(self._edited)
            e.editingFinished.connect(self.commit)
        self.repacks.toggled.connect(self._show_repacks)
        switches = [self.repacks, self.steam, self.desktop, self.heroic, self.news, self.unattended,
                    self.trash_repack, self.gdb_enabled, self.gdb_games, self.gdb_sessions,
                    self.gdb_other, self.gdb_library, self.fr_enabled, self.al_atl,
                    self.al_fitgirl, self.al_updates, self.al_proton, self.al_free,
                    self.tor_slow, self.auto_saves, self.epic_time, self.gog_time]
        if has('proton'):
            switches.append(self.unpack)
        if has('native_games'):
            switches.append(self.native)
        for c in switches:
            c.toggled.connect(self.commit)
        # Not in the loop: while [stats] count is unset, only a real flip may
        # write it, or any other save would answer the ask with "no".
        self.stats_count.toggled.connect(self._stats_toggled)
        self.report_relay.toggled.connect(self._sync_stats_row)
        self.report_relay.toggled.connect(self.commit)
        if hasattr(self, 'steam_log'):
            self.steam_log.toggled.connect(self._play_sources_toggled)
        self.ledger.toggled.connect(self._play_sources_toggled)
        for cb in (self.runner, self.proton, self.al_sale):
            cb.activated.connect(self.commit)
        self.tor_client.activated.connect(self._torrent_client_changed)
        for box, key in ((self.ctl_double, 'double_click'), (self.ctl_a, 'pad_a'),
                         (self.ctl_dedupe, 'dedupe'), (self.ctl_attract, 'attract'),
                         (self.ctl_start, 'theatre_start'), (self.ctl_volume, 'volume'),
                         (self.ctl_layout, 'theatre_layout'), (self.ctl_ribbon, 'ribbon_motion')):
            box.activated.connect(lambda _i, box=box, key=key: self.controls_changed.emit(
                {key: box.currentData()}))
        for sw, key in ((self.ctl_on_pad, 'theatre_on_pad'), (self.ctl_sounds, 'sounds'),
                        (self.ctl_week, 'week_home'), (self.ctl_classic, 'ribbon_classic')):
            sw.toggled.connect(lambda on, key=key: self.controls_changed.emit({key: on}))


    def open_at(self, cat: str = 'overview', row: str | None = None):
        """Show a category (old section keys work too: 'gamedb', 'torrent');
        with `row`, scroll it into view, opening Advanced if it lives there.
        Deals, Downloads, the art picker and Theatre link here. False when
        the category isn't here or the row doesn't apply (Ctrl+K then
        doesn't remember the pick)."""
        cat, alias = OLD_KEYS.get(cat, (cat, None))
        row = row or alias
        if (cat, row) == ('playing', 'base_profile') or cat == 'base':
            return self._open_base()
        if cat == 'event':
            return self.open_event(row or '')
        if cat == 'events':
            self.refresh_events()
        if cat != 'overview' and cat not in self.categories:
            return False
        self._current = cat
        if cat == 'accounts':                   # the hub, or the row's account (w-237)
            acc = self.categories['accounts']
            acc.view = acc.account_of(row)
            if acc.view:
                acc.header.load(accounts.BY_KEY[acc.view],
                                self._account_statuses().get(acc.view), acc.desc_of(acc.view))
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)
        if cat == 'overview':
            self._refresh_overview()
        if cat == 'accounts' and row in accounts.BY_KEY:
            return True                         # an account's sub-page, at its top
        target = self.rows.get(f'{cat}.{row}') if row else None
        if target is None or not target.available:
            return not row                      # the category still opens
        c = self.categories[cat]
        if target in c.adv_body.rows and not c.adv.is_open:
            c.adv.set_open(True, remember=False)
        self._scroll_row = target
        # Once the layout has settled: a page just shown may not have its
        # final geometry yet.
        QTimer.singleShot(0, self._scroll_to_row)
        return True


    def _scroll_to_row(self):
        """The linked row a third of the way down the view."""
        row = self._scroll_row
        self._scroll_row = None
        if row is None or row.isHidden():
            return
        bar = self.scroll.verticalScrollBar()
        third = self.scroll.viewport().height() // 3
        target = min(bar.maximum(), max(0, self._top_of(row) - third))
        self._anim.stop()
        if motion.on() and self.isVisible() and abs(bar.value() - target) > 2:
            self._anim.setDuration(anim_ms(MS['slow']))
            self._anim.setStartValue(bar.value())
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            bar.setValue(target)
        row.flash()                               # which row it was (w-189)

    def current_category(self) -> str:
        return self._current

    def unsaved_at(self) -> tuple[str, str | None]:
        """Where the first edit that can't be saved is: (category, row)."""
        for w in self._invalid:
            row = self.row_of.get(w)
            if row is not None:
                cat, _, key = row.key.partition('.')
                return cat, key
        return self._current, None

    def _top_of(self, w: QWidget) -> int:
        return w.mapTo(self.scroll.widget(), w.rect().topLeft()).y()

    def _show(self, keys: list[str]):
        """Show these pages (Overview, categories) and hide the rest: the
        new ones first, and focus out of one going away (else Qt throws it
        to the next focusable widget, wherever that is)."""
        pages = {'overview': self.overview, **self.categories}
        if self.base_page is not None:
            pages['base'] = self.base_page
        pages['event'] = self.event_page
        self.col.setMaximumWidth(self.BASE_COL_W if keys == ['base'] else self.COL_W)
        for k in keys:
            pages[k].show()
        fw = QApplication.focusWidget()
        for k, w in pages.items():
            if k in keys or w.isHidden():
                continue
            if fw is not None and w.isAncestorOf(fw):
                b = self.nav_btns.get(keys[0]) if keys else None
                (b if b is not None and not b.isHidden() else self.search).setFocus()
            w.hide()

    def _apply_filter(self):
        """Rows, groups, Advanced, pages and the list for the search now
        (or for the current category without one). Scroll stays put."""
        q = self.search.text().strip().lower()
        counts = {k: cat.filter(q) for k, cat in self.categories.items()}
        if not q:
            for b in self.nav_btns.values():
                b.show()
            self.no_match.hide()
            self._show([self._current])
            here = {'base': 'playing', 'event': 'events'}.get(self._current, self._current)
            for k, b in self.nav_btns.items():
                b.setChecked(k == here)
            return
        found = [k for k, n in counts.items() if n]
        # Every match, each under its category's heading; the list keeps
        # only those categories, and clicking one opens it.
        for k, b in self.nav_btns.items():
            b.setChecked(False)
            if k in found:
                b.show()
        self._show(found)
        for k, b in self.nav_btns.items():
            if k not in found:
                b.hide()
        self.no_match.setText(f"No settings match “{self.search.text().strip()}”."
                              if not found else "")
        self.no_match.setVisible(not found)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._set_compact(self.width() < self.COMPACT_BELOW)
        self._fit_base()

    def _fit_base(self):
        if self.base_page is not None:
            nav = self.RAIL_W if self._compact else self.NAV_W
            self.base_page.fit(min(self.BASE_COL_W, self.width() - nav - 2 * SP['6']))

    def _set_compact(self, on: bool):
        if on == self._compact:
            return
        self._compact = on
        self.nav.setFixedWidth(self.RAIL_W if on else self.NAV_W)
        m = (SP['2'], SP['4'], SP['2'], SP['4']) if on else (SP['5'], SP['4'], SP['3'], SP['4'])
        self.nav_lay.setContentsMargins(*m)
        for b in self.nav_btns.values():
            name = b.accessibleName()
            b.setText("" if on else amp(name))
            b.setToolTip(name if on else "")
        if on:
            self.content.insertWidget(0, self.head)
        else:
            self.nav_lay.insertWidget(0, self.head)
        self.overview.set_columns(1 if on else 2)
        self.categories['accounts'].hub.set_columns(1 if on else 2)

    def _focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _filter(self, _text: str):
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)


    def showEvent(self, ev):
        super().showEvent(ev)
        w = self.window()
        if self._win is None and hasattr(w, 'set_event_knobs') and hasattr(w, 'prefs'):
            self.attach(w)
        elif self._win is not None:
            self.refresh_events()


    # ---- saving ----
    @property
    def dirty(self) -> bool:
        """An edit that isn't in config.toml yet: typed and not left, or
        left but not valid."""
        return self._pending or bool(self._invalid)

    def unsaved_reason(self) -> str:
        for w, msg in self._invalid.items():
            row = self.row_of.get(w)
            return f"{row.title.text()}: {msg}" if row else msg
        return ""

    def _edited(self, *_):
        if not self._loading:
            self._pending = True
            self._sync_accounts()               # a key typed: its card follows


    def _saved_note_idle(self):
        self.saved_note.setProperty('ok', False)
        self.saved_note.setText("Changes save as you make them.")
        self._repolish(self.saved_note)

    def _saved_note_flash(self):
        self.saved_note.setProperty('ok', True)
        self.saved_note.setText("✓ Saved")
        self._repolish(self.saved_note)
        self._flash.start()

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)

    def commit(self, *_):
        """Save whatever differs from config.toml now (a no-op when nothing
        does). Ctrl+S, leaving a field and leaving the page all end here."""
        if self._loaded and not self._loading:
            self._save()
            self._sync_accounts()


    def _browse(self, edit: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "Choose folder",
                                             edit.text() or edit.placeholderText())
        if d:
            edit.setText(d)
            self.commit()

    def load(self):
        self._loading = True
        try:
            self._load()
        finally:
            self._loading = False
        self._loaded = True
        self._pending = False
        self._invalid.clear()
        for row in self.row_of.values():
            row.set_error(None)
        self._sync_accounts()                   # and Overview

    def _load(self):
        c = self.cfg = load_config()
        broken = bool(c.get('error'))
        self.error.setText(f"config.toml can't be read, so nothing here can be saved until "
                           f"it's fixed: {c['error']}" if broken else "")
        self.error.setVisible(broken)
        for sec in self.groups.values():
            if sec.config_backed:
                sec.card.setEnabled(not broken)
        for cat in self.categories.values():
            if cat.adv_body.config_backed:
                cat.adv_body.card.setEnabled(not broken)
        self.news.setEnabled(not broken)
        self.key.setText(c.get('api_key') or "")
        self.base.setText(c.get('install_base') or "")
        self.scan_dir.setText(c.get('scan_dir') or "")
        self.scan_more.setText("; ".join(c.get('scan_dirs') or []))
        self.unattended.setChecked(c.get('unattended', True))
        self.trash_repack.setChecked(c.get('trash_repack', False))
        self.auto_saves.setChecked(c.get('auto_save_backup', True))
        self.epic_time.setChecked(c.get('send_playtime_epic', False))
        self.gog_time.setChecked(c.get('send_playtime_gog', False))
        if has('proton'):
            self.unpack.setChecked(c.get('install_unpack', 'run') == 'extract')
        if has('native_games'):
            self.native.setChecked(c.get('prefer_native', True))
        self.runner.setCurrentIndex(max(0, self.runner.findData(c.get('runner') or 'auto')))
        self.account.setText(c.get('steam_account') or "")
        self.steam.setChecked(c.get('steam', True))
        self.desktop.setChecked(c.get('desktop', True))
        self.heroic.setChecked(c.get('heroic', True))
        self.news.setChecked(c.get('news', True))
        self.stats_count.setChecked(c.get('stats_count') is True)
        self._stats_touched = False
        self.report_relay.setChecked(c.get('report_relay', True))
        if hasattr(self, 'steam_log'):
            self.steam_log.setChecked(c.get('import_steam_log', True))
        self.ledger.setChecked(c.get('ledger', True))
        self._sync_stats_row()
        self.repacks.blockSignals(True)
        self.repacks.setChecked(c.get('repacks', True))
        self.repacks.blockSignals(False)
        self._show_repacks(self.repacks.isChecked())
        self.gdb_enabled.setChecked(c.get('gamedb_cfg_enabled', False))
        self.gdb_url.setText(c.get('gamedb_url') or "")
        env_token = bool(os.environ.get('NEXUS_GAMEDB_TOKEN'))
        self.gdb_token.setText("" if env_token else (c.get('gamedb_token') or ""))
        self.gdb_token.setEnabled(not env_token)
        self.gdb_token.setPlaceholderText("set by NEXUS_GAMEDB_TOKEN" if env_token else "gdb_…")
        self.gdb_games.setChecked(c.get('gamedb_games', True))
        self.gdb_device.setText(c.get('gamedb_device') or "")
        env_itad = bool(os.environ.get(ITAD_KEY_ENV))
        self.itad_key.setText("" if env_itad else (c.get('itad_key') or ""))
        self.itad_key.setEnabled(not env_itad)
        self.itad_key.setPlaceholderText(f"set by {ITAD_KEY_ENV}" if env_itad else "not set")
        env_key = bool(os.environ.get(STEAM_KEY_ENV))
        self.fr_key.setText("" if env_key else (c.get('steam_web_api_key') or ""))
        self.fr_key.setEnabled(not env_key)
        self.fr_key.setPlaceholderText(f"set by {STEAM_KEY_ENV}" if env_key else "not set")
        self.fr_enabled.setChecked(c.get('friends_enabled', False))
        self.fr_steamid.setText(c.get('friends_steamid') or "")
        self._friends_key_changed()
        self._friends_status()
        self._stores_status()
        self.gdb_token_row.set_description(token_note(gamedb.token_scopes()))
        self.gdb_sessions.setChecked(c.get('gamedb_upload_sessions', False))
        self.gdb_other.setChecked(c.get('gamedb_upload_other', False))
        self.gdb_other.setEnabled(self.gdb_sessions.isChecked())
        # Hidden when the server can't take sessions (meta.json; unknown shows them).
        ready = gamedb.write_status('sessions', gamedb.SCOPE_SESSIONS)
        for row in (self.gdb_sessions_row, self.gdb_other_row):
            row.set_available(ready != 'unavailable')
        self.gdb_sessions_row.set_description(
            gamedb.SCOPE_HINT[gamedb.SCOPE_SESSIONS] if ready == 'read_only' else SESSIONS_NOTE)
        self.gdb_library.setChecked(c.get('gamedb_upload_library', True))
        ready = gamedb.write_status('library', gamedb.SCOPE_LIBRARY)
        self.gdb_library_row.set_available(ready != 'unavailable' and has('heroic'))
        self.gdb_library_row.set_description(
            gamedb.SCOPE_HINT[gamedb.SCOPE_LIBRARY] if ready == 'read_only' else LIBRARY_NOTE)
        self._apply_filter()
        offered = gamedb.games_available()          # meta.json only; the GUI never asks Game-db
        self.gdb_games.setEnabled(offered is not False)
        self.gdb_games_row.set_description(
            "This Game-db doesn't offer them yet, so Nexus asks ProtonDB and HowLongToBeat "
            "itself." if offered is False else
            "ProtonDB, play length, reviews and Early Access for your library and wishlist "
            "come from Game-db (synced every 6 hours), so game pages don't ask those sites.")
        self.tor_client.setCurrentIndex(max(0, self.tor_client.findData(c.get('torrent_client'))))
        self._sync_torrent_rows()
        self.tor_url.setText(c.get('torrent_url') or "")
        self.tor_user.setText(c.get('torrent_username') or "")
        self.tor_pass.setText(c.get('torrent_password') or "")
        self.tor_dir.setText(c.get('torrent_download_dir') or "")
        r = c.get('torrent_seed_ratio')
        self.tor_ratio.setText("" if r is None else f"{r:g}")
        self.tor_slow.setChecked(c.get('slow_while_playing', False))
        self.tor_test_row.set_description("")
        for box, k in ((self.al_atl, 'atl'), (self.al_fitgirl, 'fitgirl'),
                       (self.al_updates, 'repack_updates'), (self.al_proton, 'proton')):
            box.setChecked(c.get(f'alerts_{k}', True))
        self.al_free.setChecked(c.get('alerts_free', False))
        cut = c.get('alerts_sale_min_cut', 0)
        if self.al_sale.findData(cut) < 0:               # a value set in config.toml by hand
            self.al_sale.addItem(f"{cut}% off or more", cut)
        self.al_sale.setCurrentIndex(max(0, self.al_sale.findData(cut)))
        self.refresh_agent()
        self._proton_current = c.get('proton') or c.get('heroic_proton')
        self.proton.clear()
        self.proton.addItem("Newest installed", None)
        if self._proton_current:
            self.proton.addItem(self._proton_current, self._proton_current)
            self.proton.setCurrentIndex(1)
        if not has('proton'):                   # no Proton row to fill (Windows)
            return

        def done(data, err):
            try:
                if data is None:
                    # Say so, rather than offering only "Newest installed".
                    self.proton.addItem(f"Couldn't list installed Protons ({err or 'error'})")
                    self.proton.model().item(self.proton.count() - 1).setEnabled(False)
                    return
                for p in data.get('protons', []):
                    if self.proton.findData(p['name']) < 0:
                        self.proton.addItem(p['name'], p['name'])
            except RuntimeError:
                pass
        cli_json(['--list-protons', '--json'], done)

    def _check(self, widget, ok: bool, msg: str) -> bool:
        """Show or clear `widget`'s error; False keeps its value out of the save."""
        row = self.row_of.get(widget)
        if ok:
            self._invalid.pop(widget, None)
            if row:
                row.set_error(None)
        else:
            self._invalid[widget] = msg
            if row:
                row.set_error(msg)
        return ok

    def _save(self):
        c = self.cfg
        if c.get('error'):
            return
        u = {}

        def put(section, key, new, old):
            if new != old:
                u[(section, key)] = new
        put('steamgriddb', 'api_key', self.key.text().strip() or None, c.get('api_key'))
        put('integrations', 'steam', self.steam.isChecked(), c.get('steam', True))
        put('integrations', 'desktop', self.desktop.isChecked(), c.get('desktop', True))
        put('integrations', 'heroic', self.heroic.isChecked(), c.get('heroic', True))
        put('news', 'enabled', self.news.isChecked(), c.get('news', True))
        if self._stats_touched or c.get('stats_count') is not None:
            put('stats', 'count', self.stats_count.isChecked(), c.get('stats_count'))
        put('report', 'relay', self.report_relay.isChecked(), c.get('report_relay', True))
        if hasattr(self, 'steam_log'):
            put('history', 'import_steam_log', self.steam_log.isChecked(),
                c.get('import_steam_log', True))
        put('history', 'ledger', self.ledger.isChecked(), c.get('ledger', True))
        put('repacks', 'enabled', self.repacks.isChecked(), c.get('repacks', True))
        gamedb_changed = False
        gurl = self.gdb_url.text().strip() or None
        msg = ""
        if gurl:
            try:
                gurl = gamedb.check_url(gurl)
            except gamedb.GameDbError as e:
                msg = str(e)
        if self._check(self.gdb_url, not msg, msg):
            gamedb_changed = gurl != c.get('gamedb_url')
            put('gamedb', 'url', gurl, c.get('gamedb_url'))
        gtok = self.gdb_token.text().strip() or None
        if self.gdb_token.isEnabled() and self._check(
                self.gdb_token, not gtok or bool(gamedb.TOKEN_RE.match(gtok)),
                "A Game-db token is gdb_ followed by 43 letters, digits, - or _."):
            gamedb_changed = gamedb_changed or gtok != c.get('gamedb_token')
            put('gamedb', 'token', gtok, c.get('gamedb_token'))
        put('gamedb', 'enabled', self.gdb_enabled.isChecked(), c.get('gamedb_cfg_enabled'))
        put('gamedb', 'games', self.gdb_games.isChecked(), c.get('gamedb_games', True))
        put('gamedb', 'upload_sessions', self.gdb_sessions.isChecked(),
            c.get('gamedb_upload_sessions', False))
        put('gamedb', 'upload_other', self.gdb_other.isChecked(),
            c.get('gamedb_upload_other', False))
        put('gamedb', 'upload_library', self.gdb_library.isChecked(),
            c.get('gamedb_upload_library', True))
        dev = self.gdb_device.text().strip() or None
        if self._check(self.gdb_device, not dev or gamedb.device_label(dev) == dev,
                       "A name without / or \\ and only plain letters, digits and "
                       "punctuation, up to 64."):
            put('gamedb', 'device', dev, c.get('gamedb_device'))
        turl = self.tor_url.text().strip().rstrip('/') or None
        if self._check(self.tor_url, not turl or bool(LOCAL_URL_RE.match(turl)),
                       "The client must be on this machine, like http://127.0.0.1:9091."):
            put('torrent', 'url', turl, c.get('torrent_url'))
        ratio = self.tor_ratio.text().strip().replace(',', '.') or None
        try:
            ok = ratio is None or float(ratio) >= 0
        except ValueError:
            ok = False
        if self._check(self.tor_ratio, ok, "A number, like 1.5 — or empty to keep seeding."):
            if (float(ratio) if ratio is not None else None) != c.get('torrent_seed_ratio'):
                u[('torrent', 'seed_ratio')] = ratio
        put('torrent', 'client', self.tor_client.currentData(), c.get('torrent_client'))
        put('torrent', 'username', self.tor_user.text().strip() or None,
            c.get('torrent_username'))
        put('torrent', 'password', self.tor_pass.text() or None, c.get('torrent_password'))
        put('torrent', 'download_dir', self.tor_dir.text().strip() or None,
            c.get('torrent_download_dir'))
        put('downloads', 'slow_while_playing', self.tor_slow.isChecked(),
            c.get('slow_while_playing', False))
        put('integrations', 'steam_account', self.account.text().strip() or None,
            c.get('steam_account'))
        n = len(u)
        fkey = self.fr_key.text().strip() or None
        if self.fr_key.isEnabled() and self._check(
                self.fr_key, not fkey or bool(STEAM_KEY_RE.match(fkey)),
                "A Steam Web API key is 32 letters and digits (0-9 and A-F)."):
            put('steam', 'web_api_key', fkey, c.get('steam_web_api_key'))
        if self.itad_key.isEnabled():
            put('itad', 'key', self.itad_key.text().strip() or None, c.get('itad_key'))
        put('friends', 'enabled', self.fr_enabled.isChecked(), c.get('friends_enabled', False))
        sid = self.fr_steamid.text().strip() or None
        if self._check(self.fr_steamid, not sid or bool(STEAMID_RE.match(sid)),
                       "A SteamID64 is 17 digits starting 7656119."):
            put('friends', 'steamid', sid, c.get('friends_steamid'))
        friends_changed = len(u) > n
        put('install', 'base', self.base.text().strip() or None, c.get('install_base'))
        put('install', 'scan_dir', self.scan_dir.text().strip() or None, c.get('scan_dir'))
        more = [d.strip() for d in self.scan_more.text().split(';') if d.strip()]
        put('install', 'scan_dirs', more or None, c.get('scan_dirs') or None)
        put('install', 'unattended', self.unattended.isChecked(), c.get('unattended', True))
        put('install', 'trash_repack', self.trash_repack.isChecked(),
            c.get('trash_repack', False))
        put('saves', 'auto_backup', self.auto_saves.isChecked(), c.get('auto_save_backup', True))
        put('epic', 'send_playtime', self.epic_time.isChecked(), c.get('send_playtime_epic', False))
        put('gog', 'send_playtime', self.gog_time.isChecked(), c.get('send_playtime_gog', False))
        if has('proton'):
            put('install', 'unpack', 'extract' if self.unpack.isChecked() else 'run',
                c.get('install_unpack', 'run'))
        if has('native_games'):
            put('gog', 'prefer_native', self.native.isChecked(), c.get('prefer_native', True))
        put('runner', 'backend', self.runner.currentData(), c.get('runner') or 'auto')
        for box, k in ((self.al_atl, 'atl'), (self.al_fitgirl, 'fitgirl'),
                       (self.al_updates, 'repack_updates'), (self.al_proton, 'proton')):
            put('alerts', k, box.isChecked(), c.get(f'alerts_{k}', True))
        put('alerts', 'free', self.al_free.isChecked(), c.get('alerts_free', False))
        put('alerts', 'sale_min_cut', self.al_sale.currentData(), c.get('alerts_sale_min_cut', 0))
        proton = self.proton.currentData()
        changed = proton != self._proton_current
        if changed:
            u[('runner', 'proton')] = proton
            u[('heroic', 'proton')] = None     # legacy key; [runner] proton replaces it
        self._pending = False
        if not u:
            return
        try:
            save_config(u)
        except (ConfigError, OSError) as e:
            self.error.setText(f"Couldn't save: {e}")
            self.error.setVisible(True)
            self._pending = True
            return
        self.error.setVisible(False)
        if gamedb_changed:
            gamedb.clear_cache()               # old account's data off the disk too
        self.gamedb_changed = gamedb_changed
        self._proton_current = proton
        self.cfg = load_config()
        if friends_changed:
            self._friends_status()
        self._saved_note_flash()
        self.saved.emit(changed)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .config import ConfigError, load_config, save_config  # noqa: E402
from .jobs import cli_json  # noqa: E402
from .widgets import (scroll_page, amp, glyph_pixmap, label, secret_field, set_glyph_icon)  # noqa: E402
