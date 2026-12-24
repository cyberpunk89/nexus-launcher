"""Settings, System: the background helper, privacy, updates and backups."""

import html
import json
import time

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from nexus import __version__, stats, updates
from nexus.features import has

from .common import CONFIG_PATH, HOME
from .theme import G, SP
from .settings_controls import BLOCKED, SettingsCategory, Switch


class SystemMixin:
    """SettingsPage's System category."""

    def _build_background(self, cat: SettingsCategory):
        sec = self._group(cat, 'closed', "While Nexus is closed", 'power', config_backed=False)
        self.agent = Switch()
        self.agent.toggled.connect(self._agent_toggled)
        if has('systemd_agent'):
            self.agent.setToolTip("Runs `nexus-cli --agent` as a systemd user service: "
                                  "finished torrents install, ready repacks and alerts are "
                                  "announced, the FitGirl feed stays fresh")
            self.agent_row = self._row(sec, "Keep working while Nexus is closed", "",
                                       self.agent,
                                       keywords="agent systemd service alerts downloads",
                                       key='agent')
        else:
            # Windows: a Startup-folder shortcut to `nexus --hidden`; the
            # window then does the agent's work from the tray.
            self.agent.setToolTip("A shortcut in your Startup folder (shell:startup) that "
                                  "starts Nexus in the tray")
            self.agent_row = self._row(sec, "Start with Windows", "", self.agent,
                                       keywords="startup sign in login boot agent background "
                                       "alerts downloads tray", key='agent')
        self.agent_note = self.agent_row.desc
        self.tray = Switch()
        self.tray.toggled.connect(lambda on: self.controls_changed.emit({'close_to_tray': on}))
        self.tray_row = self._row(sec, "Close to the tray", "", self.tray,
                                  keywords="system tray minimise hidden", key='tray')
        self.tray_note = self.tray_row.desc

    def _build_system(self):
        cat = self._add_category('system', "System", 'system', 'tide',
                                 "Back up and move, setup again, privacy, the version and updates.")
        sec = self._group(cat, 'backup', "Back up & move", 'save',
                          "Your settings in one file, for a new PC or a reinstall. Saves "
                          "aren't in it — each game has its own save backups.")
        row = QHBoxLayout()
        exp = QPushButton("Export…")
        set_glyph_icon(exp, G['download'], 14)
        exp.clicked.connect(self._export)
        imp = QPushButton("Import…")
        set_glyph_icon(imp, G['update'], 14)
        imp.clicked.connect(self._import)
        row.addWidget(exp)
        row.addWidget(imp)
        self._row(sec, "Settings file", "Settings, favourites, collections, notes, the "
                  "dashboard, the look, your game list and play history.", row,
                  keywords="backup export import move new pc restore artwork secrets token",
                  key='backup')
        sec = self._group(cat, 'setup', "Setup", 'wrench')
        again = QPushButton("Run setup again")
        again.clicked.connect(self.setup_wanted)
        self._row(sec, "First-run setup", "The welcome steps: how you play, where games go, "
                  "the look, and services to connect.", again,
                  keywords="welcome wizard onboarding first run", key='setup')
        self._build_privacy(cat)
        self._build_about(cat)
        # config.toml: what Settings doesn't show yet. Usable with a broken
        # file too: that is how it gets fixed.
        cat.adv_body.config_backed = False
        cfg = self.cfg_btn = QPushButton("Open")
        cfg.setAccessibleName("Open config.toml")
        cfg.setToolTip(str(CONFIG_PATH))
        set_glyph_icon(cfg, G['external'], 14)
        cfg.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_PATH))))
        self._row(cat.adv_body, "Open config.toml", f"{CONFIG_PATH}. Phone pushes ([notify]) "
                  "and a few rarer options live only here.", cfg,
                  keywords="config file toml edit notify ntfy", key='config_file')

    def _build_privacy(self, cat: SettingsCategory):
        """What leaves this computer, and only with a yes (w-102): the
        install count, what it sends, what it sent, and the reports relay."""
        sec = self._group(cat, 'privacy', "Privacy", 'shield',
                          "Nexus sends nothing about you on its own. These are the two things "
                          "it can send, both anonymous.")
        self.stats_count = Switch()
        self._stats_touched = False
        self.stats_row = self._row(
            sec, "Count this install",
            "Once a day at most: the version, the system and the language. No id, no "
            "games, no paths. It tells which systems Nexus is used on.", self.stats_count,
            keywords="privacy statistics stats telemetry analytics usage anonymous count "
                     "do not track", key='stats_count')
        self.stats_preview = self._peek_row(
            sec, "Show what is sent", "Exactly what the next count would carry.",
            'stats_preview', self._load_stats_preview)
        self.stats_sent = self._peek_row(
            sec, "Sent so far", "The counts sent from this computer, newest first (the "
            "last 100).", 'stats_sent', self._load_stats_sent)
        self.report_relay = Switch()
        self._row(sec, "Send reports anonymously",
                  "Report a problem can send a report through the Nexus relay, no GitHub "
                  "account needed. Off also stops the install count.", self.report_relay,
                  keywords="privacy bug report relay anonymous", key='report_relay')
        if has('steam_log'):                    # Steam's log is read on Linux only
            self.steam_log = Switch()
            self._row(sec, "Read Steam's game log",
                      "Play history also reads Steam's local game log, so games played while "
                      "Nexus was closed count. It stays on this computer and is never uploaded.",
                      self.steam_log,
                      keywords="privacy steam game log play history sessions import "
                               "closed", key='import_steam_log')
        self.ledger = Switch()
        self._row(sec, "Estimate play from play-time totals",
                  "A daily note of each game's total fills days Nexus missed (Heroic, Epic, "
                  "other devices), marked Estimated. Stays on this computer.", self.ledger,
                  keywords="privacy estimate play time totals ledger history heroic epic "
                           "missed days estimated", key='ledger')

    def _peek_row(self, sec, title: str, desc: str, key: str, fill) -> 'QLabel':
        """A row with a Show button that opens a read-only text under it,
        filled by `fill()` each time it opens."""
        btn = QPushButton("Show")
        btn.setCheckable(True)
        btn.setAccessibleName(title)
        row = self._row(sec, title, desc, btn, keywords="privacy install count", key=key)
        text = plain_label("", "ReportLine", wrap=True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.layout().addWidget(text)           # in the row first, then hidden
        text.setContentsMargins(0, 0, 0, SP['3'])
        text.hide()

        def flip(on: bool):
            btn.setText("Hide" if on else "Show")
            text.setVisible(on)
            if on:
                text.setText("Asking…")
                fill()
        btn.toggled.connect(flip)
        text.button = btn
        return text

    def _load_stats_preview(self):
        cli_json(['--stats-preview', '--json'], self._stats_previewed, 15000)

    def _stats_previewed(self, data, err):
        try:
            if not data:
                self.stats_preview.setText(f"Couldn't ask: {err or 'no answer'}")
                return
            state = {'on': "On", 'off': "Off", 'unasked': "Not answered yet, so off",
                     'blocked': "On, but stopped by " + BLOCKED.get(data.get('blocked'), "?")
                     }.get(data.get('state'), "?")
            where = (data.get('url') or '') + '/v1/count' if data.get('url') else "nowhere"
            self.stats_preview.setText(f"{state}. Sent to {where}:\n\n"
                                       + stats.pretty(data.get('payload') or {}))
        except RuntimeError:
            pass

    def _load_stats_sent(self):
        cli_json(['--stats-sent', '--json'], self._stats_sent_loaded, 15000)

    def _stats_sent_loaded(self, data, err):
        try:
            if data is None:
                self.stats_sent.setText(f"Couldn't ask: {err or 'no answer'}")
                return
            rows = data.get('sent') or []
            lines = []
            for r in rows:
                a = r.get('answer') or {}
                answer = "counted" if a.get('status') == 'counted' else \
                    f"not counted ({a.get('error') or '?'})"
                lines.append(f"{str(r.get('at') or '?').replace('T', ' ').rstrip('Z')}  "
                             f"{answer}\n" + json.dumps(r.get('payload') or {},
                                                        separators=(', ', ': ')))
            self.stats_sent.setText("\n\n".join(lines) if lines else "Nothing sent yet.")
        except RuntimeError:
            pass

    def stats_sent_changed(self):
        """A count went out (the window's ping): an open "Sent so far" shows it."""
        if self.stats_sent.button.isChecked():
            self._load_stats_sent()

    def _play_sources_toggled(self, _on: bool):
        """The play numbers change with it (the play-time estimates' switch
        too): forget the answers Home and Play history are holding, then save."""
        if not self._loading:
            cli_cache_forget(['--history', '--json'])
            cli_cache_forget(['--insights', '--json'])
        self.commit()

    def _stats_toggled(self, _on: bool):
        if not self._loading:
            self._stats_touched = True
        self.commit()

    def _sync_stats_row(self, *_):
        """Say why the count can't send even when it's on."""
        why = stats.blocked({'report_relay': self.report_relay.isChecked()})
        self.stats_row.set_note(
            None if not why else
            f"Stopped: {why} is set in the environment." if why != 'relay' else
            "Stopped while Send reports anonymously is off.")

    def _build_about(self, cat: SettingsCategory):
        sec = self._group(cat, 'about', "About", 'info')
        self.version_row = self._row(sec, "Nexus version", "", None, keywords="about release",
                                     key='version')
        # Only while a newer Nexus is out (MainWindow.updater): the start-up
        # toast goes, this and Health's row stay until it's installed.
        self.update_btn = QPushButton("Update")
        self.update_btn.setObjectName("Primary")
        set_glyph_icon(self.update_btn, G['update'], 14)
        self.update_btn.clicked.connect(self.update_wanted)
        self.update_row = self._row(sec, "Update available", "", self.update_btn,
                                    keywords="new release upgrade version install",
                                    key='update')
        self.update_row.set_available(False)
        # Linux, after a one-click update of a git clone: back to the copy it
        # updated from (updates.go_back_offer; the Updater asks first).
        self.back_btn = QPushButton("Go back")
        set_glyph_icon(self.back_btn, G['refresh'], 14)
        self.back_btn.clicked.connect(self.go_back_wanted)
        self.back_row = self._row(sec, "Go back", "", self.back_btn,
                                  keywords="previous version downgrade rollback undo update",
                                  key='go_back')
        self.show_go_back()
        self.upd_btn = QPushButton("Check for updates")
        set_glyph_icon(self.upd_btn, G['refresh'], 14)
        self.upd_btn.clicked.connect(self._check_updates)
        self.upd_row = self._row(sec, "Check for updates", "", self.upd_btn,
                                 keywords="new release upgrade version", key='check_updates')
        self.upd_result = self.upd_row.desc
        self.upd_result.setTextFormat(Qt.TextFormat.RichText)
        self.upd_result.setOpenExternalLinks(True)
        news = QPushButton("What's new")
        set_glyph_icon(news, G['news'], 14)
        news.clicked.connect(self.whats_new_wanted)
        self._row(sec, "What's new", "The short notes for this version.", news,
                  keywords="release notes changelog changes", key='whats_new')
        self._show_version()

    def _show_version(self):
        """The version row: this build, and when the update answer was fetched."""
        t = updates.last_checked()
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "never"
        self.version_row.set_description(f"Nexus {__version__} · last checked {when}")

    def show_go_back(self):
        """The Go back row: only after an update of a git clone (Linux)."""
        prev = updates.go_back_offer() if has('git_update') else None
        if prev:
            name = prev.get('version') or prev.get('ref')
            self.back_row.title.setText(f"Go back to Nexus {name}")
            self.back_row.set_description("If this version gives you trouble: Nexus closes, "
                                          "switches back and opens again.")
        self.back_row.set_available(bool(prev))

    def show_update(self, view: dict | None):
        """The Updater's state (Updater.view()); None hides the row."""
        self.update_row.set_available(view is not None)
        if view is not None:
            self.update_row.title.setText(view['title'])
            self.update_row.set_description(view['detail'])
            self.update_btn.setText(view['button'])
            self.update_btn.setEnabled(view['enabled'])
        self._refresh_overview()

    def _check_updates(self):
        """Ask GitHub (skipping the daily cache) off the GUI thread, then say what it found."""
        self.upd_btn.setEnabled(False)
        self.upd_row.set_description("Checking…")       # the row starts with no text, so its label is hidden
        in_thread(lambda: updates.check(force=True), self._updates_checked)

    def _updates_checked(self, r, err):
        self.upd_btn.setEnabled(True)
        r = r or {'state': 'failed'}
        state = r.get('state')
        git = updates.git_info(r)                       # Linux: a clone (w-168)
        if state == 'available' and (updates.in_app() or git.get('ok')):
            text = f"Nexus {html.escape(r['version'])} is available: Update is just above."
        elif state == 'available':
            why = f". Can't update in place: {html.escape(git['reason'])} " \
                if git.get('reason') else ': '
            text = (f"Nexus {html.escape(r['version'])} is available{why}"
                    f"<a href=\"{html.escape(r['url'], quote=True)}\">"
                    f"{'Download the installer' if r['url'].endswith('.exe') else 'Release page'}"
                    f"</a>")
        elif state == 'current':
            text = f"Nexus is up to date ({html.escape(r['version'])})."
        elif state == 'off':
            text = "Update checks are off ([updates] check = false in config.toml)."
        else:
            text = "Couldn't check for updates. Are you online?"
        self.upd_row.set_description(text)
        self._show_version()
        if state == 'available':
            self.update_found.emit({**{k: r.get(k, '') for k in
                                       ('version', 'url', 'page', 'installer', 'sums')},
                                    **({'git': r['git']} if 'git' in r else {})})

    def _export(self):
        """Export…: a modal (w-67) with what goes in the file, both off each
        time; its Export opens the system's save dialog, then the CLI writes
        the file."""
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        art, secrets = Switch(), Switch()
        for sw, title, desc in (
                (art, "Include artwork images",
                 "The covers and heroes you picked, not just which ones (bigger file)."),
                (secrets, "Include keys and passwords",
                 "SteamGridDB key, Game-db token, torrent password, ntfy token. Off: the "
                 "file is safe to share; this machine's own are kept on import.")):
            line = QHBoxLayout()
            line.setSpacing(SP['3'])
            col = QVBoxLayout()
            col.setSpacing(SP['0_5'])
            col.addWidget(label(title, "RowTitle", wrap=True))
            col.addWidget(label(desc, "Muted", wrap=True))
            line.addLayout(col, 1)
            sw.setAccessibleName(title)
            line.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
            lay.addLayout(line)
        m = open_modal(self, "Export your settings", body, "Export",
                       lambda: self._export_to(art.isChecked(), secrets.isChecked()),
                       glyph=G['download'], sub="One file for a new PC or a reinstall. "
                       "Saves aren't in it.")
        if m is not None:
            for sw in (art, secrets):
                sw.toggled.connect(m.touched)

    def _export_to(self, art: bool, secrets: bool):
        import datetime
        default = str(HOME / f"nexus-settings-{datetime.date.today():%Y-%m-%d}.tar.gz")
        path, _ = QFileDialog.getSaveFileName(self, "Save your Nexus settings", default,
                                              "Nexus settings (*.tar.gz)")
        if not path:
            return
        args = ['--export-settings', path]
        if art:
            args.append('--with-art')
        if secrets:
            args.append('--with-secrets')
        self.request.emit(args, "Saving your settings", False, 'task')

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Nexus settings", str(HOME),
                                              "Nexus settings (*.tar.gz *.tgz)")
        if path:
            self.import_wanted.emit(path)

    # ---- the background agent and the tray ----
    def _agent_toggled(self, on: bool):
        if self._agent_state is not None and on != self._agent_state.get('enabled'):
            self.background_changed.emit('agent', on)

    def refresh_agent(self):
        """Ask the CLI how the background agent is doing."""
        def done(data, _err):
            try:
                self.set_agent_status(data or {})
            except RuntimeError:
                pass
        cli_json(['--agent-status', '--json'], done, 30000)

    def set_agent_status(self, s: dict):
        self._agent_state = s
        self.agent.blockSignals(True)
        self.agent.setChecked(bool(s.get('enabled')))
        self.agent.blockSignals(False)
        self.agent.update()
        self._refresh_overview()
        if s.get('startup') or not has('systemd_agent'):    # Windows: Start with Windows
            self.agent.setEnabled(True)
            self.agent_row.set_description(
                "On: Nexus opens in the tray when you sign in, and installs finished "
                "downloads and sends your alerts from there." if s.get('enabled') else
                "Opens Nexus in the tray when you sign in. Off now: downloads install and "
                "alerts come only while Nexus is open.")
            return
        self.agent.setEnabled(s.get('systemd', True) is not False)
        if s.get('systemd') is False:
            note = "Needs systemd (systemctl --user), which this system doesn't have."
        elif s.get('running'):
            when = (s.get('updated_at') or '')[11:16]
            note = "Running" + (f" — last checked at {when}." if when else ".")
            if s.get('installing'):
                note += " Installing: " + ", ".join(s['installing']) + "."
        elif s.get('enabled'):
            note = "On, but not running right now — it starts again within a minute."
        else:
            note = ("Installs finished downloads and sends your alerts. Off now: that happens "
                    "only while this window is open.")
        self.agent_row.set_description(note)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .jobs import cli_cache_forget, cli_json, in_thread  # noqa: E402
from .widgets import label, open_modal, plain_label, set_glyph_icon  # noqa: E402
