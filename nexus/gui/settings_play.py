"""Settings, Library, Playing, Installing and Alerts."""

import os
import re
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton

from nexus import platform
from nexus.features import has

from .common import ATTRACT_MINUTES, HOME, INSTALL_BASE_DEFAULT, VOLUME_STEPS
from .theme import G, SP
from .settings_controls import _combo, SettingsCategory, Switch


LOCAL_URL_RE = re.compile(r'^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$')


def torrent_problem(data: dict | None) -> str | None:
    """What the last torrent poll said went wrong (None: it answered, or
    no client is set up)."""
    data = data or {}
    if data.get('configured') is False:
        return None
    return (data.get('error') or {}).get('message') or None


class PlayMixin:
    """SettingsPage's Library, Playing, Installing and Alerts."""

    def _build_library(self):
        cat = self._add_category('library', "Library", 'library', 'aurora',
                                 "Which games the library shows, the News page and artwork.")
        sec = self._group(cat, 'shows', "What it shows", 'library', config_backed=False)
        self.show_owned = Switch()
        self._row(sec, "Show games you own but haven't installed",
                  "Steam games through Game-db, GOG through your GOG sign-in (Nexus installs "
                  "them), and Epic, GOG and Amazon through Heroic.", self.show_owned,
                  keywords="owned uninstalled epic gog", key='owned')
        from .dashboard import DUP_ORDER           # the order a duplicate is kept in
        names = {'nexus': "Nexus", 'steam': "Steam", 'heroic': "Heroic", 'gog': "GOG",
                 'epic': "Epic"}
        order = ", then ".join(names[k] for k in DUP_ORDER if k != 'heroic' or has('heroic'))
        self.ctl_dedupe = _combo(((f"Show it once ({order})", True),
                                  ("Show every copy", False)))
        self._row(sec, "A game in several stores", "Which copies the library shows.",
                  self.ctl_dedupe, keywords="duplicate dedupe", key='dedupe')
        self.news = Switch()
        self._row(sec, "News page", "FitGirl's latest posts and news for your games. "
                  "Experimental.", self.news, keywords="feed", key='news')
        sec = self._group(cat, 'artwork', "Artwork", 'image',
                          "Covers, heroes and logos from SteamGridDB.")
        fill = QPushButton("Fetch now")
        set_glyph_icon(fill, G['download'], 14)
        fill.clicked.connect(lambda: self.request.emit(
            ['--fill-art'], "Fetching extra artwork from SteamGridDB", False, 'task'))
        self.fill_art = fill
        self._row(sec, "Fetch missing artwork", "For every game, Steam and Heroic too. "
                  "Art you picked yourself is kept.", fill, keywords="images download",
                  key='fill_art')

    def _build_playing(self):
        cat = self._add_category('playing', "Playing", 'gamepad', 'tide',
                                 "How games start from the mouse, the keyboard or the couch, "
                                 "and how Windows games run.")
        sec = self._group(cat, 'keys', "Mouse and keys", 'play',
                          "What clicks, keys and the controller's A do on a game. A game "
                          "that's running, busy or not installed always opens its page.",
                          config_backed=False)
        self.ctl_double = _combo((("Play the game", 'play'), ("Open its page", 'details')))
        self._row(sec, "Double-click a game", "", self.ctl_double, keywords="mouse",
                  key='double_click')
        self.ctl_a = _combo((("Open its page (press again to play)", 'details'),
                             ("Play the game", 'play')))
        self._row(sec, "Enter or controller A", "", self.ctl_a,
                  keywords="keyboard gamepad button", key='pad_a')
        # Theatre's own settings (w-63); its sheet on the couch shows the same.
        sec = self._group(cat, 'theatre', "Controller and Theatre", 'tv', config_backed=False)
        self.ctl_on_pad = Switch()
        self._row(sec, "Switch to Theatre when a controller connects",
                  "Only when you plug one in or turn it on.", self.ctl_on_pad,
                  keywords="gamepad tv auto", key='theatre_on_pad')
        self.ctl_start = _combo((("Never", 'never'), ("On a TV", 'tv'), ("Always", 'always')))
        self._row(sec, "Start Nexus in Theatre", "On a TV: when the screen is 32\" or bigger.",
                  self.ctl_start, keywords="tv couch startup launch", key='theatre_start')
        self.ctl_layout = _combo((("Tabs", 'tabs'), ("Ribbon", 'ribbon')))
        self._row(sec, "Theatre layout", "Tabs: rows of big tiles. Ribbon: categories on one "
                  "line, your games in a column under them.", self.ctl_layout,
                  keywords="tv couch ribbon categories", key='theatre_layout')
        self.ctl_ribbon = _combo((("Moves when you move", 'input'), ("Still", 'still'),
                                    ("Moving", 'live')))
        self._row(sec, "Ribbon background", "Moving uses more power. Always still with "
                  "reduced motion, Glow off or High contrast.", self.ctl_ribbon, keywords="tv motion animation wave",
                  key='ribbon_motion')
        self.ctl_classic = Switch()
        self._row(sec, "Classic colours", "The Ribbon's colour follows the month, its "
                  "brightness the time of day.", self.ctl_classic,
                  keywords="tv ribbon colour color month classic", key='ribbon_classic')
        self.ctl_attract = _combo([("Never" if not m else f"After {m} minutes idle", m)
                                   for m in ATTRACT_MINUTES])
        self._row(sec, "Theatre screensaver", "Shows off your games when Theatre mode sits "
                  "untouched.", self.ctl_attract, keywords="attract idle tv", key='attract')
        self.ctl_week = Switch()
        self._row(sec, "Your week on Theatre's Home", "Your play time this week, under "
                  "Jump back in.", self.ctl_week, keywords="playtime stats streak",
                  key='week_home')
        self.ctl_sounds = Switch()
        self.sounds_row = self._row(sec, "Menu sounds in Theatre", "Soft clicks as you move "
                                    "and select. They play in Theatre mode only.",
                                    self.ctl_sounds, keywords="audio sfx", key='sounds')
        self.ctl_volume = _combo([(f"{v}%", v) for v in VOLUME_STEPS])
        # Test sound plays here, outside Theatre and with sounds off (w-73).
        self.sound_test = QPushButton("Test sound")
        set_glyph_icon(self.sound_test, G['play'], 14)
        self.sound_test.clicked.connect(self.sound_test_wanted)
        vol = QHBoxLayout()
        vol.setSpacing(SP['1_5'])
        vol.addWidget(self.sound_test)
        vol.addWidget(self.ctl_volume)
        self.volume_row = self._row(sec, "Menu sound volume", "", vol,
                                    keywords="audio loud test", key='volume')
        self.row_of[self.ctl_volume] = self.volume_row
        self.ctl_sounds.toggled.connect(self.ctl_volume.setEnabled)
        self.ctl_layout.activated.connect(self._sync_ribbon_row)
        sec = self._group(cat, 'windows', "Windows games", 'proton')
        self.proton = _combo(())
        self.proton.setToolTip("A game can override it on its page, under Launch")
        self._row(sec, "Proton version", "Used in launch.sh, Steam and Heroic. A game can "
                  "override it on its page.", self.proton, keywords="ge-proton compatibility",
                  key='proton')
        self.runner = _combo((("Automatic", 'auto'), ("umu-run + Proton", 'umu'),
                              ("Proton (direct)", 'proton'), ("System Wine", 'wine')))
        self._row(cat.adv_body, "Runner", "How Windows games start. Automatic uses umu-run "
                  "with Proton when it's installed, then Proton, then Wine.", self.runner,
                  keywords="umu wine backend", key='runner')
        # A save backup after each session whose saves changed (w-247).
        sec = self._group(cat, 'saves', "Saves", 'save')
        self.auto_saves = Switch()
        self._row(sec, "Back up saves after playing", "When you close a game whose saves "
                  "changed. The newest 3 automatic backups are kept, and the last one "
                  "of the day and of the two weeks before. The ones you make yourself "
                  "are never removed.", self.auto_saves,
                  keywords="save backup automatic restore progress",
                  key='auto_save_backup').set_available(has('save_backup'))
        # The base launch profile has a page of its own (w-186); the CLI keeps
        # it (launch_base.json), so nothing here goes near config.toml.
        sec = self._group(cat, 'launch', "Launch settings", 'tune', config_backed=False)
        self.btn_base = QPushButton("Open")
        self.btn_base.setAccessibleName("Open the base launch profile")
        self.btn_base.clicked.connect(lambda: self.open_at('base'))
        base_row = self._row(sec, "Base launch profile", "The switches every game starts "
                             "from: HDR, upscaling, frame cap, MangoHud and the rest.",
                             self.btn_base, key='base_profile',
                             keywords="launch options profile protongen defaults variables "
                                      "wrappers gamescope mangohud fsr hdr ntsync this pc "
                                      "detected tools new games apply all")
        base_row.set_available(has('launch_profiles'))

    def _build_base_page(self):
        """Playing › Base launch profile: a page beside the categories, made
        only where launch profiles exist (Linux), shown by open_at('base')."""
        if not has('launch_profiles'):
            return
        from .baseprofile import BaseProfilePage
        page = self.base_page = BaseProfilePage(load=False)
        page.request.connect(self.request)
        page.back.connect(self._base_back)
        self.content.addWidget(page)             # parented first, then hidden
        page.hide()

    def _base_back(self):
        """The "Playing" crumb: Playing, at the row the page opens from."""
        self.open_at('playing')
        self._scroll_row = self.rows.get('playing.base_profile')
        QTimer.singleShot(0, self._scroll_to_row)
        self.btn_base.setFocus(Qt.FocusReason.OtherFocusReason)

    def back_sub(self) -> bool:
        """B / Escape: the Steam chooser on the base page closes first."""
        return self.base_page is not None and self._current == 'base' \
            and self.base_page.back_sub()

    def owns_base_job(self, argv: list) -> bool:
        return self.base_page is not None and self.base_page.owns_base_job(argv)

    def base_job_done(self, argv: list, ok: bool, detail: str = ''):
        """The window: a base profile job finished (the page reads it again)."""
        if self.base_page is not None:
            self.base_page.job_done(argv, ok, detail)

    def _sync_ribbon_row(self, _i=None):
        """The Ribbon's background only means something under Ribbon."""
        self.ctl_ribbon.setEnabled(self.ctl_layout.currentData() == 'ribbon')

    def set_sound_problem(self, text: str):
        """Why menu sounds can't play ('' when they can), under the switch."""
        self.sounds_row.set_note(text)

    def _build_installing(self):
        cat = self._add_category('installing', "Installing", 'download', 'ember',
                                 "Where games go, repacks, the torrent client and the "
                                 "shortcuts each new game gets.")
        adv = cat.adv_body
        sec = self._group(cat, 'where', "Where games go", 'folder')
        self.base = QLineEdit()
        self.base.setPlaceholderText(INSTALL_BASE_DEFAULT)
        self._field_row(sec, "Install games to", "Each game gets its own folder here.",
                        self.base, browse=True, keywords="folder path location", key='base')
        self.base.textChanged.connect(self._check_base)    # typed or picked
        self._check_base()
        sec = self._group(cat, 'repacks', "Repacks", 'download')
        self.repacks = Switch()
        self._row(sec, "Repack features", "Installing repacks, watching download folders, "
                  "FitGirl matches on Deals, repack update alerts and the torrent client. Off: "
                  "Nexus is a launcher for your other games.", self.repacks,
                  keywords="fitgirl repack torrent downloads", key='repacks')
        self._repack_rows = []
        self.scan_dir = QLineEdit()
        self.scan_dir.setPlaceholderText(str(HOME / 'Downloads'))
        self._repack_rows.append(self._field_row(
            sec, "Look for repacks in", "Nexus says when a download here is ready to install.",
            self.scan_dir, browse=True, keywords="downloads folder scan", key='scan_dir'))
        self.scan_more = QLineEdit()
        self.scan_more.setPlaceholderText(f"e.g. {os.path.join('~', 'Games', 'Install')}")
        self._repack_rows.append(self._field_row(
            adv, "Also look in", "More folders to watch, separated by ;", self.scan_more,
            keywords="folders scan", key='scan_more'))
        self.unattended = Switch()
        self._repack_rows.append(self._row(
            sec, "Install without the setup window", "Runs FitGirl's installer silently; "
            "follow it in Activity.", self.unattended, keywords="silent unattended",
            key='unattended'))
        self.trash_repack = Switch()
        self._repack_rows.append(self._row(
            sec, "Move the repack to the Trash afterwards", "Frees the space once the game is "
            "installed. You can still restore it from the Trash.", self.trash_repack,
            keywords="delete cleanup", key='trash_repack'))
        if has('proton'):                       # innoextract is looked for on Linux only
            self.unpack = Switch()
            self._row(sec, "Unpack GOG installers without running them",
                      "Faster and quieter. Needs innoextract; falls back to the installer.",
                      self.unpack, keywords="innoextract gog extract installer", key='unpack')
        if has('native_games'):                 # a game GOG ships for Linux runs with no Proton
            self.native = Switch()
            self._row(sec, "Prefer Linux versions of GOG games",
                      "Install the Linux build when GOG has one. If it is older than the "
                      "Windows build, Nexus asks first.",
                      self.native, keywords="gog native linux build proton", key='native')
        self._build_torrent(cat)
        sec = self._group(cat, 'shortcuts', "Shortcuts for new games", 'link')
        self.steam = Switch()
        self._row(sec, "Add new games to Steam", "As a non-Steam game, with its artwork.",
                  self.steam, keywords="shortcut", key='steam')
        self.heroic = Switch()
        self._row(sec, "Add new games to Heroic", "", self.heroic, key='heroic')
        self.desktop = Switch()
        if has('desktop_entry'):
            self._row(sec, "Add new games to the app menu", "A launcher entry for each game.",
                      self.desktop, keywords="desktop entry", key='desktop')
        else:                                   # Windows: the same key, as .lnk shortcuts
            self._row(sec, "Start Menu shortcuts", "A shortcut for each new game, in the "
                      "Start Menu's Nexus folder.", self.desktop,
                      keywords="start menu shortcut lnk desktop app menu", key='desktop')

    def _build_torrent(self, cat: SettingsCategory):
        """Installing's Torrent client group; its login and seed ratio go
        under Advanced. Every row but Client needs a client chosen."""
        sec = self._group(cat, 'torrent', "Torrent client", 'magnet',
                          "For the Downloads page and Grab on Deals. The client must run on "
                          "this machine with remote control on: Transmission, Edit → "
                          "Preferences → Remote; qBittorrent, Tools → Options → Web UI.")
        adv = cat.adv_body
        self.tor_client = _combo((("Off", None), ("Transmission", 'transmission'),
                                  ("qBittorrent", 'qbittorrent')))
        gate = self._row(sec, "Client", "", self.tor_client,
                         keywords="transmission qbittorrent", key='torrent_client')
        self.tor_url = QLineEdit()
        self.tor_url.setPlaceholderText("http://127.0.0.1:9091")
        self.tor_rows = [self._field_row(sec, "Remote address", "", self.tor_url,
                                         keywords="url port rpc", key='torrent_url')]
        self.tor_dir = QLineEdit()
        self.tor_dir.setPlaceholderText("the client's own folder")
        self.tor_rows.append(self._field_row(sec, "Download to", "", self.tor_dir, browse=True,
                                             keywords="folder", key='torrent_dir'))
        self.tor_test = QPushButton("Test connection")
        self.tor_test.setToolTip("Asks the client for its version")
        self.tor_test.clicked.connect(self._test_torrent)
        self.tor_test_row = self._row(sec, "Check it works", "", self.tor_test,
                                      key='torrent_test')
        self.tor_result = self.tor_test_row.desc
        self.tor_rows.append(self.tor_test_row)
        self.tor_slow = Switch()
        self.tor_rows.append(self._row(
            sec, "Slow downloads while I play",
            "Nexus switches on the limits you set in the client for the alternative speed "
            "(turtle mode) while a game runs, and back when it ends; it sets none itself. "
            "Transmission starts at 50 KB/s. Left alone if the client already has them on "
            "or runs its own schedule.", self.tor_slow,
            keywords="slow limit speed bandwidth game playing lag turtle alternative",
            key='slow_while_playing'))
        self.tor_user = QLineEdit()
        self.tor_user.setPlaceholderText("only if the client asks for one")
        self.tor_rows.append(self._field_row(adv, "Torrent username", "", self.tor_user,
                                             keywords="torrent client login",
                                             key='torrent_user'))
        self.tor_pass = self._secret(QLineEdit())
        self.tor_rows.append(self._field_row(adv, "Torrent password", "", self.tor_pass,
                                             keywords="torrent client login",
                                             key='torrent_password'))
        self.tor_ratio = QLineEdit()
        self.tor_ratio.setPlaceholderText("the client's setting")
        self.tor_rows.append(self._field_row(adv, "Stop seeding at ratio",
                                             "A number like 1.5. Empty keeps seeding as the "
                                             "client says.", self.tor_ratio,
                                             keywords="seed share torrent", key='seed_ratio'))
        for row in self.tor_rows:
            row.gate = gate                     # a search finds them with the client to set

    def _build_alerts(self):
        cat = self._add_category('alerts', "Alerts", 'bell', 'dawn',
                                 "What Nexus tells you about, where, and whether it keeps "
                                 "watching while it's closed.")
        sec = self._group(cat, 'what', "What to tell you", 'bell',
                          "Each alert comes once, on the desktop and to your phone.")
        self.al_atl = Switch()
        self._row(sec, "A wishlist game hits its all-time low",
                  "Without Game-db, this needs an IsThereAnyDeal key (Accounts and keys).",
                  self.al_atl, keywords="price deal atl steam itad", key='atl')
        self.al_sale = _combo((("Off", 0), ("25% off or more", 25), ("50% off or more", 50),
                               ("75% off or more", 75)), 180)
        self._row(sec, "Any wishlist sale", "", self.al_sale, keywords="discount price deal",
                  key='sale')
        self.al_fitgirl = Switch()
        self._repack_rows.append(self._row(sec, "A wishlist game appears on FitGirl", "",
                                           self.al_fitgirl, keywords="repack", key='fitgirl'))
        self.al_updates = Switch()
        self._repack_rows.append(self._row(sec, "An installed game gets a repack update", "",
                                           self.al_updates, keywords="fitgirl",
                                           key='repack_updates'))
        self.al_proton = Switch()
        self._row(sec, "A new GE-Proton is out", "", self.al_proton, key='proton')
        self.al_free = Switch()
        self._row(sec, "A new free game on your services",
                  "Epic, Steam, GOG and the others you tick under Deals → Free.",
                  self.al_free, keywords="free giveaway claim epic gog steam itch", key='free')
        sec = self._group(cat, 'phone', "Send to your phone", 'cast',
                          "The ntfy topic or KDE Connect devices in config.toml [notify].")
        test = QPushButton("Send a test")
        set_glyph_icon(test, G['bell'], 14)
        test.clicked.connect(lambda: self.request.emit(
            ['--notify-test'], "Sending a test notification", False, 'task'))
        self._row(sec, "Try it", "Pushes a test message to your phone.", test,
                  keywords="notify ntfy kde connect", key='test')
        self._build_background(cat)

    def _check_base(self, _text=None):
        warns = platform.install_base_warnings(
            Path(self.base.text().strip() or INSTALL_BASE_DEFAULT))
        self.row_of[self.base].set_note(
            "Not a good place for games: " + "; ".join(warns) + "." if warns else None)

    # ---- navigation and search ----
    def _show_repacks(self, on: bool):
        """Repack features off: their rows and the torrent client go away."""
        for row in (*self._repack_rows, self.row_of[self.tor_client], *self.tor_rows):
            row.set_available(on)
        if on:
            self._sync_torrent_rows()           # its address rows only with a client
        self._apply_filter()

    def _open_base(self) -> bool:
        if self.base_page is None:
            return False
        self._current = 'base'
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)
        self._fit_base()
        self.base_page.load()
        return True

    def set_torrent_problem(self, text: str | None):
        """The last torrent poll's error (None: it answered), for Worth a look.
        Pushed by the window; Overview never asks the client itself."""
        self._torrent_problem = text or None
        self._refresh_overview()

    def set_controls(self, controls: dict):
        for box, key in ((self.ctl_double, 'double_click'), (self.ctl_a, 'pad_a'),
                         (self.ctl_dedupe, 'dedupe'), (self.ctl_attract, 'attract'),
                         (self.ctl_start, 'theatre_start'), (self.ctl_volume, 'volume'),
                         (self.ctl_layout, 'theatre_layout'), (self.ctl_ribbon, 'ribbon_motion')):
            box.setCurrentIndex(max(0, box.findData(controls.get(key))))
        for sw, key in ((self.ctl_on_pad, 'theatre_on_pad'), (self.ctl_sounds, 'sounds'),
                        (self.ctl_week, 'week_home'), (self.ctl_classic, 'ribbon_classic')):
            sw.blockSignals(True)
            sw.setChecked(bool(controls.get(key)))
            sw.blockSignals(False)
        self.ctl_volume.setEnabled(bool(controls.get('sounds')))   # greyed while sounds are off
        self.ctl_ribbon.setEnabled(controls.get('theatre_layout') == 'ribbon')
        self.ctl_classic.setEnabled(controls.get('theatre_layout') == 'ribbon')
        self._refresh_overview()
        has_tray = tray_available()
        self.tray.blockSignals(True)
        self.tray.setChecked(bool(controls.get('close_to_tray')) and has_tray)
        self.tray.blockSignals(False)
        self.tray.setEnabled(has_tray)
        if not has('systemd_agent'):            # Windows: the notification area
            self.tray_row.set_description(
                "Closing the window keeps Nexus by the clock, with your recent games, "
                "downloads and Quit; notifications come from there too." if has_tray else
                "The notification area isn't available right now.")
            return
        self.tray_row.set_description(
            "Closing the window keeps Nexus in the tray, with your recent games, downloads "
            "and Quit. Start there with nexus\u00a0-\u2060-\u2060hidden." if has_tray else
            "No system tray here — on niri, a bar with a tray (waybar's \"tray\" module) "
            "provides one.")

    def _torrent_client_changed(self, *_):
        self._sync_torrent_rows()
        self.commit()

    def _sync_torrent_rows(self):
        on = self.tor_client.currentData() is not None and self.repacks.isChecked()
        for row in self.tor_rows:
            row.set_available(on)
        self._apply_filter()

    def _test_torrent(self):
        """Save what's typed, then ask the client for its version."""
        self.commit()
        bad = [w for w in (self.tor_url, self.tor_ratio) if w in self._invalid]
        if bad:
            self.tor_test_row.set_description("✗ Fix the fields above first.")
            return
        self.tor_test.setEnabled(False)
        self.tor_test_row.set_description("Asking…")

        def done(data, err):
            try:
                self.tor_test.setEnabled(True)
            except RuntimeError:
                return
            if data and data.get('ok'):
                where = f" — downloads to {data['download_dir']}" if data.get('download_dir') else ''
                self.tor_test_row.set_description(
                    f"✓ {data.get('client')} {data.get('version')}{where}")
            else:
                msg = ((data or {}).get('error') or {}).get('message') or err or "no answer"
                self.tor_test_row.set_description(f"✗ {msg}")
        cli_json(['--torrent-test', '--json'], done, 15000)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .jobs import cli_json  # noqa: E402
from .tray import tray_available  # noqa: E402
from .widgets import set_glyph_icon  # noqa: E402
