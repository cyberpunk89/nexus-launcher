"""Doing things to a game: the game menu's actions, running them as
jobs, confirmations, and what happens when a job finishes."""

import shutil
import time
from datetime import datetime
from pathlib import Path, PureWindowsPath

from PyQt6.QtCore import QProcess, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QCheckBox, QFileDialog, QVBoxLayout, QWidget

from nexus import platform
from nexus.features import has
from nexus.sources import launcher_name

from .common import alive, CLI, cli_args, HOME, MAX_TITLE
from .fmt import fmt_bytes
from .theme import collection_look, G

# Windows Security on its Virus & threat protection page (Protection history
# is there). Opening it changes nothing.
DEFENDER_URL = 'windowsdefender://threat'
FITGIRL_FAQ = 'https://fitgirl-repacks.site/faq/'


def _breakable(path: str) -> str:
    """A path that may wrap after any separator (a zero-width space)."""
    return path.replace('\\', '\\​').replace('/', '/​')


def antivirus_text(ev: dict) -> tuple[str, str]:
    """(title, text) for an install the antivirus broke, from the CLI's
    `antivirus` event: what Windows Defender quarantined (or, when it can't
    tell, the setup log's unpacking errors), what that means and what the
    user can do about it. Plain text; nothing in it changes a setting."""
    found = ev.get('detections') or []
    if found:
        title = ("Windows Defender removed a game file" if len(found) == 1 else
                 f"Windows Defender removed {len(found)} game files")
        what = "\n".join(f"{PureWindowsPath(d['file']).name} — {d.get('threat') or 'a threat'}\n"
                         f"in {_breakable(str(PureWindowsPath(d['file']).parent))}"
                         for d in found[:5])
        means = ("Repack files (unarc.dll, ISDone.dll, a game's cracked DLLs) are often flagged "
                 "by mistake. Without it the game can't run, so it isn't in your library; its "
                 "folder is kept for another try.")
    else:
        title = "An antivirus stopped the install"
        what = "Setup couldn't unpack the repack:\n" + "\n".join(
            ln[:160] for ln in ev.get('log_lines') or [])
        means = ("That's usually an antivirus taking unarc.dll or ISDone.dll away "
                 "mid-install, not a broken download.")
    todo = ("If you trust this repack, restore the file or allow it in Windows Security → "
            "Protection history, then install again. FitGirl's FAQ explains these false "
            "positives. Nexus doesn't change antivirus settings.")
    return title, f"{what}\n\n{means}\n\n{todo}"


def uninstall_argv(slug: str, save_backup: bool, remove_snapshots: bool) -> list[str]:
    """The CLI arguments of one unattended uninstall (Storage, Make room)."""
    return (['--uninstall', slug, '--yes'] + (['--save-backup'] if save_backup else [])
            + (['--remove-snapshots'] if remove_snapshots else []))


BACKUP_KINDS = {'auto': "after playing", 'manual': "made by you",
                'before-restore': "before a restore"}


def backup_when(r: dict, now: datetime | None = None) -> str:
    """'today 21:40', 'yesterday 09:05', '12 Dec 21:40', '12 Dec 2025 21:40':
    when a save backup (--save-backups) was taken; its name when unknown."""
    if not r.get('when'):
        return r['name']
    t, now = datetime.fromisoformat(r['when']), now or datetime.now()
    day = {0: "today", 1: "yesterday"}.get((now.date() - t.date()).days) or \
        f"{t.day} {t:%b}" + (f" {t.year}" if t.year != now.year else '')
    return f"{day} {t:%H:%M}"


class ActionsMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    def _open_job(self, job):
        self.go(self.ACTIVITY)
        self.activity.focus_job(job)

    # ---- For you now (w-89) ----
    def moment_action(self, m: dict):
        """A For you now moment's one action (moments.LABELS): never a bare
        Play; each goes where that thing is handled already."""
        a = m.get('action') or {}
        aid, arg = a.get('id'), a.get('arg')
        if aid == 'open_job':
            job = next((j for j in reversed(self.jobs.jobs)
                        if j.slug == arg and j.kind == 'install'), None)
            if job is not None:
                self._open_job(job)
            elif str(arg).startswith('torrent-') and self.DOWNLOADS in self.pages:
                self.go(self.DOWNLOADS)          # a torrent has no job: its own page
            else:
                self.go(self.ACTIVITY)           # Steam / Heroic downloads
        elif aid in ('launch', 'resume'):
            g = self.game(arg)
            if g is not None:
                self.on_game_action('launch', g)
        elif aid == 'open_deals':
            if m.get('sub') == 'fitgirl':
                self._show_fitgirl_deals()
            else:
                self.dealspage.show_section('deals')
                self.go(self.DEALS)
        elif aid == 'update':
            slug = arg[0] if isinstance(arg, list) and arg else arg
            g = self.game(slug) if isinstance(slug, str) else None
            if g is None:
                return
            if g.get('repack_update') and not isinstance(arg, list):
                self.on_game_action('install-update', g)
            else:
                self._reveal_game(g['slug'])     # a store update, or several: its page
        elif aid == 'install_ge':
            if has('proton') and arg:
                self.run(['--proton-install', arg], f"Installing {arg}", None,
                         'install-proton')
        elif aid == 'open_storage':
            self.go(self.STORAGE)
        elif aid == 'open_health':
            self.go(self.HEALTH)

    def _moment_menu(self, m: dict, pos):
        """A moment's context menu: Not now, and Don't show <kind> (the same
        switch as Customise → Kinds…). Problems can't be switched off."""
        from PyQt6.QtGui import QCursor
        from PyQt6.QtWidgets import QMenu
        fy = self.dashboard.foryou
        from .foryou import can_snooze
        items = [("Not now", G['close'], lambda: fy._not_now(m))] if can_snooze(m) else []
        name = fy.kind_name(m)
        if name:
            items.append((f"Don't show {name}", G['eye_off'],
                          lambda: fy.dont_show(m['kind'])))
        if not items:
            return                               # the quiet notice: its button is all
        if self.input.mode == 'pad':
            fy.close_list()
            self.sheet.choose(m['title'], items, sub=m.get('why') or '')
            self._update_hints()
            return
        menu = QMenu(self)
        for text, _glyph, fn in items:
            menu.addAction(text).triggered.connect(lambda _=False, fn=fn: fn())
        menu.exec(pos if pos is not None and not pos.isNull() else QCursor.pos())
        menu.deleteLater()

    # ---- actions ----
    def run(self, args, title, slug=None, kind='task', steam=False, name=None, on_skip=None):
        """Queue a CLI job. With steam=True it waits (via the banner) until
        Steam is closed, since Steam overwrites its files when it exits."""
        if kind != 'launch' and (self.jobs.find([*CLI, *args]) or self.gate.waiting(title)):
            self.toast(f"“{title}” is already queued.", 'info', None, 3000)
            return

        def submit():
            if not self.jobs.find([*CLI, *args]):
                self.jobs.submit(Job([*CLI, *args], title, slug, kind, name))
        if steam:
            self.gate.run(title, submit, on_skip)
            if self._theatre and self.gate.pending:
                self.toast(f"Steam is running — “{title}” continues once Steam is closed.",
                           'warn', None, 6000)
        else:
            submit()

    def _on_request(self, args, title, steam, kind):
        if args and args[0] == '__action__':
            self.on_game_action(args[1], self.details.game)
            return
        if args and args[0] == '__dlc__':               # Manage → DLC's Apply (w-249)
            g = self.details.game or {}
            self._change_dlc(g, args[1:])
            return
        if args and args[0] == '__batch__':
            self._batch_action(args[1], list(self.details.games))
            return
        slugs = {g['slug'] for g in self._games}
        slug = next((a for a in args[1:] if a in slugs), None)
        self.run(args, title, slug, kind, steam)

    def game(self, slug) -> dict | None:
        return next((g for g in self._games if g['slug'] == slug), None)

    def update_split(self, games):
        """(games to update now, how many are busy or running, how many have no
        repack update any more). The one filter behind Updates ready's button
        count and Update all (w-167)."""
        todo, busy, gone = [], 0, 0
        for g in games:
            live = self.game(g['slug']) or g
            if not (live.get('repack_update') or live.get('store_update')):
                gone += 1
            elif live.get('playing') or live.get('launching') or self.jobs.busy(g['slug']):
                busy += 1
            else:
                todo.append(live)
        return todo, busy, gone

    @staticmethod
    def _update_left_words(busy: int, gone: int) -> str:
        parts = []
        if busy:
            parts.append(f"{busy} game{'s' if busy != 1 else ''} busy or running")
        if gone:
            parts.append(f"{gone} already up to date")
        return " and ".join(parts)

    def update_all(self, games):
        """Updates ready's "Update all" (w-167): install each repack update, one
        after another (jobs run one at a time). A busy or playing game is left
        out, never started, also if it became so while the question was open;
        two or more ask first."""
        todo, busy, gone = self.update_split(games)
        if not todo:
            self.toast(f"Nothing to update: {self._update_left_words(busy, gone)}."
                       if busy or gone else "Nothing to update.", 'warn', None, 4000)
            return

        def go(todo=todo):
            now, busy, gone = self.update_split(todo)    # things move while a question is open
            for g in now:
                self.on_game_action('install-update', g)
            if busy or gone:
                self.toast(f"Left out: {self._update_left_words(busy, gone)}.", 'info', None, 4000)
        if len(todo) >= 2:
            self.confirm(f"Update {len(todo)} games?", "They install one after another.",
                         "Update all", go, danger=False)
        else:
            go()

    def _refused(self, action, game) -> bool:
        """The busy / playing gates: True (and a toast) when `action` can't
        run on the game now. Asked again when a confirm is answered."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        live = self.game(slug) or game
        if action in NOT_WHILE_PLAYING and (live.get('playing') or live.get('launching')):
            self.toast(f"{name} is running — close it first.", 'warn', None, 4000)
            return True
        if action in NOT_WHILE_BUSY and self.jobs.busy(slug):
            self.toast(f"{name} is busy — wait for its current job to finish.", 'warn',
                       None, 4000)
            return True
        return False

    def _ask_then(self, action, game):
        """Ctrl+K's steam-uninstall and discard-incomplete (w-194): asked
        in the modal first; the answer runs the action through the gates
        again (the game may have started meanwhile)."""
        name = game.get('display_name', game['slug'])
        if action == 'steam-uninstall':
            title, text, yes = (f"Uninstall {name} through Steam?",
                                "Steam opens its own uninstall question next and removes "
                                "the game's files.", "Uninstall in Steam")
        else:
            title, text, yes = (f"Discard the unfinished install of {name}?",
                                "Its folder goes to the Trash.", "Discard unfinished install")
        self.confirm(title, text, yes, lambda: self.on_game_action(
            action, self.game(game['slug']) or game))

    def on_game_action(self, action, game, arg=None):
        """Run a game action (actions.game_actions' keys). `arg` comes from
        Ctrl+K's verbs (w-194): set-proton's build (or DEFAULT_PROTON), or
        ASK: uninstall, steam-uninstall and discard-incomplete confirm in the
        modal (the game menu's uninstall reveals the details panel's question)."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        src = game.get('source', 'nexus')
        live = self.game(slug) or game              # the panel's copy can be stale
        if self._refused(action, game):
            return
        if arg is ASK and action in ('steam-uninstall', 'discard-incomplete'):
            self._ask_then(action, live)
            return
        if action.startswith('rollback:') and (live.get('playing') or live.get('launching')):
            self.toast(f"{name} is running — close it first.", 'warn', None, 4000)
            return
        if action == 'restore-saves':
            self._choose_save_backup(live)
            return
        appid = game.get('appid')
        steam_urls = {'steam-page': 'steam://nav/games/details/{}',
                      'steam-props': 'steam://gameproperties/{}',
                      'steam-verify': 'steam://validate/{}',
                      'steam-uninstall': 'steam://uninstall/{}'}
        if action in ('stage-pin', 'stage-unpin'):       # the Stage's ⋮ (w-90)
            if action == 'stage-pin':
                self.dashboard.stage.pin(live)
            else:
                self.dashboard.stage.unpin()
        elif action.startswith('col:'):
            cname = action[4:]
            on = self.prefs.toggle_member(cname, slug)
            self._collections_changed()
            self.toast(f"{name} {'added to' if on else 'removed from'} “{cname}”.",
                       'success', None, 2500)
        elif action == 'col-new':
            self.ask_collection_name("New collection", "",
                                     lambda n, look: self._create_collection(n, slug, look))
        elif action in ('favorite', 'hide'):
            on = self.prefs.toggle(action, slug)
            for g in self._games:
                if g['slug'] == slug:
                    g['favorite' if action == 'favorite' else 'hidden'] = on
            self.apply_filter()
            if slug in self.selected:
                self._sync_selection()            # the star in the details panel
            if action == 'hide':
                self._poke_home('library')        # w-141: backlog, space and facts leave it out
            self.toast(f"{name} {'added to' if on else 'removed from'} "
                       f"{'favourites' if action == 'favorite' else 'hidden games'}.",
                       'success', None, 2500)
        elif action == 'launch' and game.get('incomplete'):
            self._resume_install(game)
        elif action == 'discard-incomplete':
            self.run(['--discard-incomplete', slug], f"Discarding the unfinished install "
                     f"of {name}", slug)
        elif action == 'install-update' and game.get('repack_update'):
            self._start_install([*CLI, game['repack_update'], '--yes', '--log',
                                 '--defer-steam'], name, slug)
        elif action == 'install-update' and game.get('store_update') and game.get('store_spec'):
            self._start_install([*CLI, '--store-update', game['store_spec'], '--yes', '--log',
                                 '--defer-steam'], name, slug)
        elif action == 'verify-files' and game.get('store_spec'):
            self.run(['--store-verify', game['store_spec']], f"Checking {name}'s files", slug)
        elif action == 'launch' and not play_enabled(game):
            return                                  # already starting / running
        elif action == 'launch' and not is_installed(game):
            self._request_install(game)
        elif action == 'launch' and src == 'gog':
            self._begin_launch(game)                # its own exe (sources/gog), by slug
            self.run(['--launch', slug], f"Launching {name}", slug, 'launch')
        elif action == 'launch' and src != 'nexus':
            self._begin_launch(game)
            self.run(['--open-url', game['launcher']], f"Launching {name}", slug, 'launch')
        elif action in steam_urls and appid:
            self.run(['--open-url', steam_urls[action].format(appid)],
                     f"Opening {name} in Steam", slug, 'launch')
        elif action == 'rename-local':
            def done(new, slug=slug):
                new = ' '.join(new.split())[:MAX_TITLE]
                if new:
                    self.prefs.overrides[slug] = {'name': new}
                    self.prefs.save()
                    self.reload_library()
            self._clear_for_modal()
            self._modal().prompt("Name in your library", name, "Save", done,
                                 "Only Nexus shows this name.", max_len=MAX_TITLE)
            self._update_hints()
        elif action == 'rename-reset':
            if self.prefs.overrides.pop(slug, None) is not None:
                self.prefs.save()
                self.reload_library()
        elif action in ('gog-galaxy', 'epic-launcher'):
            url = str(game.get('install_url') or '')
            gog = action == 'gog-galaxy'
            if url.startswith('goggalaxy://' if gog else 'com.epicgames.launcher://'):
                self.run(['--open-url', url], f"Opening {name} in "
                         f"{'GOG Galaxy' if gog else 'the Epic Games Launcher'}", slug, 'launch')
        elif action == 'repack-page':
            url = (game.get('repack_online') or {}).get('url') or ''
            if url.startswith('https://fitgirl-repacks.site/'):   # the pinned site only
                QDesktopServices.openUrl(QUrl(url))
        elif action in ('add-sunshine', 'remove-sunshine'):
            add = action == 'add-sunshine'
            self.run(['--sunshine' if add else '--remove-sunshine', slug],
                     f"{'Adding' if add else 'Removing'} {name} "
                     f"{'to' if add else 'from'} Sunshine", slug, 'task')
        elif action == 'protongen':
            self._open_protongen(game)
        elif action == 'set-proton':
            self._choose_proton(game, build=arg)
        elif action == 'artwork':
            self.open_artwork(game)
        elif action == 'open-folder' and src != 'nexus':
            if game.get('install_dir') and Path(game['install_dir']).is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(game['install_dir']))
        elif action == 'backup-saves' and src == 'steam':
            self.run(['--backup-saves', slug], f"Backing up {name}'s saves",
                     slug, 'task', False)           # a Steam game's compatdata (w-248)
        elif src != 'nexus':
            return                                  # Nexus-only action
        elif action == 'launch':
            self._begin_launch(game)
            self.run(['--launch', slug], f"Launching {name}", slug, 'launch')
        elif action == 'open-folder':
            if game.get('exe') and Path(game['exe']).parent.is_dir():
                target = Path(game['exe']).parent
            elif game.get('wine_prefix'):
                target = Path(game['wine_prefix'])
            elif game.get('launcher'):
                target = Path(game['launcher']).parent
            else:
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        elif action == 'pause-toggle':
            self.run(['--pause-toggle', slug], f"Pausing / resuming {name}", slug, 'tool')
        elif action == 'benchmark':
            self._begin_launch(game)
            self.run(['--benchmark', slug], f"Benchmarking {name}", slug, 'launch')
            self.toast("Logging starts 30 s after launch and runs 60 s (Shift+F2 starts it "
                       "by hand). Results appear under the game's Troubleshoot section.", 'info', None, 8000)
        elif action == 'settings':
            self._reveal_game(slug)
            self.details.open_section('launch')
        elif action == 'dlc':
            self._manage_dlc(game)
        elif action == 'view-log':
            self._reveal_game(slug)
            self.details.open_section('log')
        elif action.startswith('tool:'):
            tool = action.split(':', 1)[1]
            self.run(['--prefix-tool', slug, tool],
                     "Stopping" if tool == 'kill' else tool, slug, 'tool')
        elif action == 'uninstall' and arg is ASK:
            self.ask_uninstall(live)
        elif action == 'uninstall':
            self._reveal_game(slug)
            self.details.ask_uninstall()
        elif action == 'snapshots':
            self._reveal_game(slug)
            self.details.open_section('snapshots')
        elif action == 'snapshot-now':
            self.run(['--snapshot', slug], f"Taking a snapshot of {name}", slug)
        elif action == 'snapshots-enable':
            self.run(['--snapshots-enable', slug], f"Enabling snapshots for {name}", slug)
        elif action.startswith('rollback:'):
            snap = action.split(':', 1)[1]
            self.confirm(f"Roll {name} back?",
                         "Puts the game's files and its prefix — settings and saves included "
                         "— back the way they were then. What's there now is kept as a "
                         "snapshot, so this can be undone.", "Roll back",
                         lambda: self.run(['--rollback', slug, snap], f"Rolling {name} back",
                                          slug))
        elif action.startswith('snapshot-delete:'):
            snap = action.split(':', 1)[1]
            self.confirm("Delete this snapshot?", "It can't be rolled back to afterwards.",
                         "Delete", lambda: self.run(['--delete-snapshot', slug, snap],
                                                    f"Deleting a snapshot of {name}", slug))
        elif action == 'move':
            self._choose_move_target(game)
        else:
            spec = {
                'add-steam': (['--steam', slug], f"Adding {name} to Steam", True),
                'remove-steam': (['--remove-steam', slug], f"Removing {name} from Steam", True),
                'add-heroic': (['--heroic', slug], f"Adding {name} to Heroic", False),
                'remove-heroic': (['--remove-heroic', slug], f"Removing {name} from Heroic", False),
                'refetch-art': (['--refetch-art', slug], f"Fetching artwork for {name}", False),
                'backup-saves': (['--backup-saves', slug], f"Backing up {name}'s saves", False),
                'check-integrity': (['--check-integrity', slug], f"Checking {name}'s files", False),
                'follow-base': (['--follow-base', slug, 'on'],
                                f"Putting {name} on your base profile", bool(game.get('steam'))),
            }.get(action)
            if spec:
                self.run(spec[0], spec[1], slug, 'task', spec[2])

    # Batch actions (several games selected): key -> the single-game action
    # whose busy/playing gate applies, and whether it's for repacks only.
    BATCH = {'apply': ('settings', True), 'steam': ('add-steam', True),
             'heroic': ('add-heroic', True), 'art': ('refetch-art', True),
             'proton': ('follow-base', True), 'follow-base': ('follow-base', True),
             'collection': ('', False), 'move': ('move', True),
             'snapshot': ('snapshot-now', True), 'uninstall': ('uninstall', True)}

    def batch_applies(self, key: str, games: list[dict]) -> bool:
        """Whether a batch action is offered for this selection: every game
        must be one it can act on."""
        _gate, repacks = self.BATCH[key]
        if not games:
            return False
        if repacks and any(g.get('source', 'nexus') != 'nexus' for g in games):
            return False
        if key in ('move', 'snapshot'):
            return all(g.get('owned_dir') for g in games)
        return True

    def _batch_action(self, key: str, games: list[dict]):
        """One action for several games: the same gates as one at a time
        (busy, running), and one toast saying what was done or skipped."""
        if key not in self.BATCH or not self.batch_applies(key, games):
            return
        gate = self.BATCH[key][0]
        ok, skipped = [], []
        for g in games:
            live = self.game(g['slug']) or g
            if gate in NOT_WHILE_PLAYING and (live.get('playing') or live.get('launching')):
                skipped.append((live, "running"))
            elif gate in NOT_WHILE_BUSY and self.jobs.busy(live['slug']):
                skipped.append((live, "busy"))
            else:
                ok.append(live)

        def summary(verb):
            parts = [f"{verb} {len(ok)} game{'s' if len(ok) != 1 else ''}"] if ok else []
            for why in ("running", "busy"):
                n = sum(1 for _g, w in skipped if w == why)
                if n:
                    parts.append(f"{n} skipped ({why})")
            self.toast(" · ".join(parts) + ".", 'success' if ok else 'warn', None, 5000)

        def each(args_of, title_of, steam_of=lambda g: False, verb="Queued"):
            for g in ok:
                self.run(args_of(g), title_of(g), g['slug'], 'task', steam_of(g))
            summary(verb)
        nm = lambda g: g.get('display_name', g['slug'])  # noqa: E731
        if not ok:
            summary("")
            return
        if key == 'apply':
            each(lambda g: ['--apply-launch', g['slug']], lambda g: f"Re-applying {nm(g)}",
                 lambda g: bool(g.get('steam')))
        elif key == 'steam':
            each(lambda g: ['--steam', g['slug']], lambda g: f"Adding {nm(g)} to Steam",
                 lambda g: True)
        elif key == 'heroic':
            each(lambda g: ['--heroic', g['slug']], lambda g: f"Adding {nm(g)} to Heroic")
        elif key == 'art':
            each(lambda g: ['--refetch-art', g['slug']], lambda g: f"Fetching art for {nm(g)}")
        elif key == 'follow-base':
            each(lambda g: ['--follow-base', g['slug'], 'on'],
                 lambda g: f"Putting {nm(g)} on your base profile",
                 lambda g: bool(g.get('steam')))
        elif key == 'snapshot':
            each(lambda g: ['--snapshot', g['slug']], lambda g: f"Taking a snapshot of {nm(g)}")
        elif key == 'proton':
            self._choose_proton(ok[0], also=ok[1:], done=lambda: summary("Queued"))
        elif key == 'collection':
            def add_to(cname):
                for g in ok:
                    if g['slug'] not in self.prefs.collections.get(cname, []):
                        self.prefs.toggle_member(cname, g['slug'])
                self._collections_changed()
                self.toast(f"Added {len(ok)} games to “{cname}”.", 'success', None, 3000)

            def new():
                def made(n, look):
                    new = self.prefs.find_collection(n) is None
                    cname = self.prefs.add_collection(n)
                    if cname:
                        if new and any(look.values()):
                            self.prefs.set_collection_look(cname, **look)
                        add_to(cname)
                self.ask_collection_name("New collection", "", made)
            looks = {n: collection_look(n) or (G['collection'], 'subtext')
                     for n in self.prefs.collections}
            self.sheet.choose(f"Add {len(ok)} games to…", [
                (n, looks[n][0], lambda n=n: add_to(n), looks[n][1])
                for n in self.prefs.collections] + [("New collection…", G['plus'], new)])
        elif key == 'move':
            self._choose_move_target(ok[0], also=ok[1:])
        elif key == 'uninstall':
            names = ", ".join(nm(g) for g in ok[:4]) + ("…" if len(ok) > 4 else "")
            # An adopted game's folder and prefix are the other launcher's (w-233).
            keepers = sorted({launcher_name(g['managed_by']) for g in ok if g.get('managed_by')})
            files = ("Their folders and prefixes are deleted" if not keepers else
                     "Nexus's own folders and prefixes are deleted; " + " and ".join(keepers)
                     + " keeps the files of the games it manages")
            self.confirm(f"Uninstall {len(ok)} games?",
                         f"{names}. {files}; save games found in them are backed up first. "
                         "Their snapshots are kept.",
                         f"Uninstall {len(ok)} games",
                         lambda: each(lambda g: ['--uninstall', g['slug'], '--yes',
                                                 '--save-backup'],
                                      lambda g: f"Uninstalling {nm(g)}",
                                      lambda g: bool(g.get('steam')), verb="Uninstalling"))
        self._update_hints()

    def uninstall_games(self, slugs: list, save_backup: bool, remove_snapshots: bool):
        """Uninstall repacks the Storage page asked about (its inline question
        already offered the save backup and the snapshots): the same gates as
        the game menu (running, busy), one --uninstall job each, one toast."""
        ok, skipped = [], []
        for slug in slugs:
            g = self.game(slug)
            if g is None or g.get('source', 'nexus') != 'nexus':
                continue
            if g.get('playing') or g.get('launching'):
                skipped.append(f"{g.get('display_name', slug)} is running")
            elif self.jobs.busy(slug):
                skipped.append(f"{g.get('display_name', slug)} is busy")
            else:
                ok.append(g)
        for g in ok:
            args = uninstall_argv(g['slug'], save_backup, remove_snapshots)
            self.run(args, f"Uninstalling {g.get('display_name', g['slug'])}", g['slug'],
                     'task', bool(g.get('steam')))
        parts = [f"Uninstalling {len(ok)} game{'s' if len(ok) != 1 else ''}"] if ok else []
        if skipped:
            parts.append("skipped: " + ", ".join(skipped))
        if parts:
            self.toast(" · ".join(parts) + ".", 'success' if ok else 'warn', None, 5000)

    def _choose_move_target(self, game, also: list | None = None):
        """Move to…: the folders games can live in (free space shown against
        the game's size), or any folder."""
        games = [game, *(also or [])]
        slug, name = game['slug'], game.get('display_name', game['slug'])
        if also:
            name = f"{len(games)} games"
        size = sum(g.get('disk_bytes') or 0 for g in games)
        here = str(Path(game.get('compatdata') or '').parent) if not also else None

        def go(base):
            self.prefs.move_targets = ([base] + [t for t in self.prefs.move_targets
                                                 if t != base])[:5]
            self.prefs.save()
            for g in games:
                if str(Path(g.get('compatdata') or '').parent) == base:
                    continue                            # already there
                self.run(['--move', g['slug'], base],
                         f"Moving {g.get('display_name', g['slug'])} to {base}", g['slug'],
                         'task', bool(g.get('steam')))

        def pick():
            d = QFileDialog.getExistingDirectory(self, f"Move {name} to…", str(HOME))
            if d:
                go(d)

        def got(data, _err):
            if not alive(self):
                return
            rows = list((data or {}).get('targets') or [])
            known = {r['path'] for r in rows}
            rows += [{'path': t, 'free': None} for t in self.prefs.move_targets
                     if t not in known]
            items = []
            for r in rows:
                if r['path'] == here:
                    continue
                free = r.get('free')
                short = free is not None and size and free < size + (2 << 30)
                text = r['path'] + (f"   ·   {fmt_bytes(free)} free" if free is not None else '')
                if short:
                    text += "  ·  not enough space"
                items.append((text, G['folder'], (lambda p=r['path']: go(p)) if not short
                              else (lambda: self.toast("Not enough space there.", 'warn',
                                                       None, 3000))))
            items.append(("Choose a folder…", G['folder'], pick))
            sheet = self.theatre_sheet if self._theatre else self.sheet
            sheet.choose(f"Move {name}" + (f" ({fmt_bytes(size)})" if size else ""), items,
                         ("Each game goes into <folder>/<its name>." if also else
                          "The game goes into <folder>/" + slug + ".")
                         + " The old copy is kept until you remove it in Storage"
                         + (", and so are snapshots that can't move to another drive."
                            if has('btrfs') else "."))
            self._update_hints()
        cli_json(['--move-targets', '--json'], got, 20000)

    def _choose_proton(self, game, also: list | None = None, build: str | None = None,
                       done=None):
        """Play a game (or several) with an installed Proton build: `build`
        named (Ctrl+K's "proton ge 10 hades") runs it at once, else a sheet of
        the installed builds. `done()` runs after the jobs are queued."""
        games = [game, *(also or [])]

        def go(p):
            cli, what = ('default', "the default Proton") if p is DEFAULT_PROTON else (p, p)
            for g in games:
                self.run(['--proton', g['slug'], cli],
                         f"Switching {g.get('display_name', g['slug'])} to {what}", g['slug'],
                         'task', bool(g.get('steam')))
            if done is not None:
                done()
        if build:
            go(build)
            return

        def got(data, _err):
            names = [p['name'] for p in (data or {}).get('protons') or []]
            if not names or not alive(self):
                return
            title = (f"Play {len(games)} games with…" if also else
                     f"Play {game.get('display_name', game['slug'])} with…")
            sheet = self.theatre_sheet if self._theatre else self.sheet
            sheet.choose(title, [(p, G['proton'], lambda p=p: go(p)) for p in names])
            self._update_hints()
        cli_json(['--list-protons', '--json'], got, 20000)

    def ask_uninstall(self, game):
        """Uninstall from Ctrl+K (w-194): the details panel's question in the
        modal, with its options: back up the saves first, and delete the
        game's snapshots too when it has some (asked of the CLI)."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        backup = QCheckBox("Back up save-game files first, if any are found")
        backup.setChecked(True)
        backup.setVisible(has('save_backup'))
        snaps = QCheckBox("")
        snaps.hide()
        lay.addWidget(backup)
        lay.addWidget(snaps)

        def yes():
            if self._refused('uninstall', game):         # started or got busy meanwhile
                return
            args = uninstall_argv(slug, has('save_backup') and backup.isChecked(),
                                  not snaps.isHidden() and snaps.isChecked())
            self.run(args, f"Uninstalling {name}", slug, 'task', bool(game.get('steam')))
        m = self.open_modal(f"Uninstall {name}?", body, "Uninstall", yes, glyph=G['trash'],
                            danger=True,
                            text="This deletes its install folder and removes it from Steam, "
                                 "Heroic and the app menu. Logs are kept.")
        if snapshots_shown(game):
            def got(data, _err):
                n = len((data or {}).get('snapshots') or [])
                if n and alive(snaps):
                    snaps.setText(f"Also delete its {n} snapshot{'s' if n > 1 else ''} "
                                  f"(they hold copies of its saves)")
                    snaps.show()
                    m.relayout()
            cli_json(['--snapshots', slug, '--json'], got, 30000)

    def _choose_save_backup(self, game):
        """Restore a game's saves (w-293): which backup, in a sheet when there
        are several, then the question. Desktop and Theatre alike."""
        slug, name = game['slug'], game.get('display_name', game['slug'])

        def restore(r):
            if self._refused('restore-saves', game):     # started or got busy meanwhile
                return
            self.run(['--restore-saves', slug, '--from', r['name']],
                     f"Restoring saves for {name}", slug, 'task', False)

        def ask(r):
            self.confirm(f"Restore {name}'s saves?",
                         f"Copies the backup from {backup_when(r)} ({BACKUP_KINDS[r['kind']]}) "
                         f"over the saves in {'its prefix' if has('proton') else 'its folders'}. "
                         "The current saves are backed up first, so this can be undone.",
                         "Restore saves", lambda: restore(r))

        def got(data, err):
            if not alive(self):
                return
            rows = (data or {}).get('backups') or []
            if data is None:
                self.toast(f"Couldn't read {name}'s save backups: {err}", 'error', None, 5000)
            elif not rows:
                self.toast(f"There is no save backup of {name} yet.", 'info', None, 4000)
            elif len(rows) == 1:
                ask(rows[0])
            else:
                sheet = self.theatre_sheet if self._theatre else self.sheet
                sheet.choose(f"Restore {name}'s saves",
                             [(f"{backup_when(r)}  ·  {BACKUP_KINDS[r['kind']]}  ·  "
                               f"{fmt_bytes(r['size'])}", G['save'], lambda r=r: ask(r))
                              for r in rows],
                             "Choose a backup, newest first. The current saves are kept.")
                self._update_hints()
        cli_json(['--save-backups', slug, '--json'], got, 30000)

    def confirm(self, title, text, yes, on_yes, danger=True):
        """Ask before something that can't simply be clicked back: the
        in-window modal (w-66) with Cancel and `yes`, for mouse, keyboard
        and pad alike (Theatre's at its scale). A danger question starts on
        Cancel."""
        self._clear_for_modal()
        self._modal().ask(title, text, yes, on_yes, danger)
        self._update_hints()

    def open_modal(self, title, body, primary, on_primary, **kw) -> 'Modal':
        """A form in the modal (w-67: shelves, collections, Export): see
        Modal.open for `kw`. Build `body` at `self._modal().scale`. Returns
        the modal, so the body's own signals can reach it."""
        self._clear_for_modal()
        m = self._modal()
        m.open(title, body, primary, on_primary, **kw)
        self._update_hints()
        return m

    def _clear_for_modal(self):
        """One thing at a time: a modal closes the palette, an open sheet
        and Theatre's quick menu (focus goes back first, so the modal
        returns it there)."""
        if self.palette.isVisible():
            self.palette.close_palette()
        sheet = self._open_sheet()
        if sheet is not None:
            sheet.close_sheet()
        if self._theatre and self.quick.isVisible():
            self.quick.close_menu()

    def show_antivirus(self, job):
        """The sheet for an install the antivirus broke (the CLI's `antivirus`
        event): what was quarantined, what it means, and the way to Windows
        Security. No button here changes anything."""
        ev = job.events.get('antivirus') or {}
        title, text = antivirus_text(ev)
        faq = ev['faq'] if str(ev.get('faq') or '').startswith('https://') else FITGIRL_FAQ
        sheet = self.theatre_sheet if self._theatre else self.sheet
        sheet.choose(title, [
            ("Open Windows Security", G['shield'], lambda: platform.open_url(DEFENDER_URL)),
            ("FitGirl's FAQ on false positives", G['external'],
             lambda: QDesktopServices.openUrl(QUrl(faq))),
            ("Show log", G['log'], lambda: self._open_job(job)),
            ("Close", G['close'], lambda: None)], job.name or '', text)
        self._update_hints()

    def review_integrity(self, job, game):
        """After a check found changed or missing files: look at the list,
        accept the current files as the new baseline (an update or a mod),
        or keep the old one. Inline, in the sheet."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        sheet = self.theatre_sheet if self._theatre else self.sheet
        sheet.choose(f"{name}: files changed", [
            ("Show the changed files", G['log'], lambda: self._open_job(job)),
            ("Accept them as the new baseline", G['shield'],
             lambda: self.run(['--check-integrity', slug, '--rebaseline'],
                              f"Accepting {name}'s current files", slug)),
            ("Keep the old baseline", G['close'], lambda: None)], '',
            "If you updated or modded the game, accept the current files. If you didn't, "
            "a snapshot or a reinstall puts the originals back.")
        self._update_hints()

    def open_artwork(self, game, kind='hero'):
        cur = self.current()
        self._art_from = cur if cur in (self.HOME, self.LIBRARY) else self.HOME
        self._art_slug = game.get('slug')
        self.artpage.open(game, kind)
        self.go(self.ARTWORK)

    def _art_back(self):
        self.go(self._art_from)
        slug = getattr(self, '_art_slug', None)
        if slug:
            self.selected = [slug]
            self._sync_selection()

    def _open_protongen(self, game):
        """Open protongen on this game (`protongen --game <id>`: the Steam
        appid, or protongen's hash of the Heroic app name)."""
        pg = shutil.which('protongen') or str(HOME / '.local/bin/protongen')
        gid = game.get('protongen_id') or game.get('appid')
        args = ['--game', str(gid)] if gid else []
        QApplication.clipboard().setText(game.get('display_name') or game['slug'])
        if QProcess.startDetached(pg, args):
            self.toast(f"Opened protongen on {game.get('display_name')}.", 'info', None, 3000)
        else:
            self.toast(f"Couldn't start {pg}.", 'error')

    # ---- job feedback ----
    def _jobs_changed(self):
        self._sync_system()
        busy_now = self.jobs.busy_slugs()
        busy = frozenset(g['slug'] for g in self._games if g['slug'] in busy_now)
        if busy != self._busy:
            # A game's files are being changed (or stopped being): what Play
            # and the menu offer for it changes with that.
            self._busy = busy
            self._mark_states()
            if self.selected:
                self._sync_selection()
        pending = tuple(id(j) for j in self.jobs.jobs if j.kind == 'install' and j.active)
        if pending != self._pending_ids:
            self.apply_filter()
        else:
            self.views.currentWidget().set_jobs(self.jobs)
            self.homeview.set_jobs(self.jobs)
        self._feed_theatre_downloads()

    def _job_done(self, job):
        name = job.name
        if cli_args(job.argv)[:1] == ['--update-fetch']:   # the Updater says how it went
            return
        if cli_args(job.argv)[:1] in (['--steam-base'], ['--steam-base-flush']):
            self.details.steam_base.refresh()           # the game page's row reads it again
            if cli_args(job.argv)[:1] == ['--steam-base-flush'] \
                    and self.SETTINGS not in self._lazy and self.settings.base_page is not None \
                    and not self.settings.owns_base_job(cli_args(job.argv)):
                self.settings.base_page.load()          # the gated write: the counts again
        if self.SETTINGS not in self._lazy and self.settings.owns_base_job(cli_args(job.argv)):
            # Settings › Base launch profile sent it and reads the base again;
            # a save says so there ("Saved · reaches N games"), no toast here.
            # The game page's own base jobs (Add to the base) go on below.
            self.settings.base_job_done(cli_args(job.argv), job.state == 'done',
                                        job.detail or '')
            if self._close_when_idle and not self.settings.base_page._owned:
                QTimer.singleShot(0, self.close)       # quitting: the save is in
            if job.state == 'done' and cli_args(job.argv)[0] != '--apply-base-all':
                cli_cache_clear()
                return
        if job.kind == 'open':                    # a steam:// / heroic:// hand-off
            if job.state == 'failed':
                self.toast(f"{job.title} — failed: {job.detail or 'see the log'}", 'error',
                           self._failure_actions(job, "Details"))
            return
        if job.kind == 'launch' and job.state == 'done' and job.slug in self._launching:
            # --launch has handed the game off; if nothing shows up within a
            # minute it isn't coming (a crash on start, a dialog in Steam).
            self._launching[job.slug] = min(self._launching[job.slug],
                                            time.monotonic() - (self.LAUNCH_WAIT - 60))
        if job.kind == 'launch':
            if job.state == 'failed' and job.slug:
                self._launching.pop(job.slug, None)
                if self._handoff and self._handoff['game'].get('slug') == job.slug:
                    self._handoff = None
                self._mark_states()
                self._home_sig = None
                self.apply_filter()
            if job.state == 'failed':
                self.toast(f"{job.title.replace('Launching ', '')} didn't start — "
                           f"{job.detail or 'see the log'}", 'error',
                           self._failure_actions(job, "Details"))
            else:
                self.toast(f"{job.title.replace('Launching ', '')} is starting…", 'success', None,
                           3500)
            QTimer.singleShot(4000, self.reload_library)       # last-played updates
            return
        if cli_args(job.argv)[:1] == ['--stop']:
            QTimer.singleShot(0, self._poll_running)      # Quit game: notice it now
        if job.kind == 'install':
            self._install_followups(job)
        elif job.state == 'done':
            self.toast(f"{job.title} — done", 'success')
        elif job.state == 'failed' and integrity_changed(job):
            game = self.game(job.slug) or {'slug': job.slug}
            self.toast(f"{game.get('display_name', job.slug)}: files changed since the "
                       f"baseline", 'warn', ("Review", lambda: self.review_integrity(job, game)),
                       15000)
            if not self.isActiveWindow():
                notify_desktop(f"{job.title}: files changed", "Open Nexus to review them.")
        elif job.state == 'failed':
            self.toast(f"{job.title} — failed", 'error', self._failure_actions(job, "Show log"),
                       10000)
            if not self.isActiveWindow():
                notify_desktop(f"{job.title} failed", job.detail or "Open Nexus for "
                               "the log.")
        first = cli_args(job.argv)[:1]
        if first == ['--store-sync'] and self.SETTINGS not in self._lazy:
            self.settings.store_refresh(cli_args(job.argv)[1:2])    # the store's own row
        if first == ['--store-sync'] and job.state == 'done':
            got = job.events.get('adopted') or {}       # games another launcher installed (w-233)
            if got.get('count'):
                from nexus.sources import adopted_text
                self.toast(adopted_text(str(got.get('store') or ''), int(got['count']),
                                        got.get('by') or 'heroic'), 'success', None, 8000)
        if first == ['--store-sync'] and self.theatre_settings.isVisible():
            self._feed_theatre_accounts()           # Theatre's account chips (w-237)
        if job.kind == 'install-proton' or (first and first[0].startswith('--proton')):
            self.protonpage.refresh()
            if job.state == 'done' and job.kind == 'install-proton':
                self.toast("New Proton installed. Restart Steam to see it there; pick it per "
                           "game or as the default in Settings.", 'success', None, 8000)
        if job.slug:                            # Theatre's game page reads it afresh
            self.theatre._launch.pop(job.slug, None)
            self.theatre._tips.pop(job.slug, None)
        if job.state == 'done' and '--set-sgdb' in job.argv and self._showing(self.ARTWORK):
            self.artpage.reload()
        if job.kind != 'tool':
            cli_cache_clear()
            self.reload_library()
            self._health_stale = True
            if self._showing(self.HEALTH):
                self._health_stale = False
                self.health.refresh()
            elif self._showing(self.STORAGE):
                self.storage.load_orphans()

    def _failure_actions(self, job, log_label: str):
        """A failed job's toast buttons: its log, and Report when the CLI hit
        an internal error (it kept a crash file, the newest one)."""
        log = (log_label, lambda: self._open_job(job))
        if not internal_error(job):
            return log                       # one action: the toast's plain tuple
        return [log, ("Report", lambda: self.open_report())]

    def toast(self, text, kind='info', action=None, timeout=6000):
        self.toasts.show_toast(text, kind, action, timeout)
        if kind in ('warn', 'error') and hasattr(self, 'sounds'):
            self.sounds.play('error')        # Theatre's refused action (w-65; silent elsewhere)


def internal_error(job) -> bool:
    """The CLI crashed in this job ("nexus-cli: internal error — ...")."""
    return any('internal error' in line for line in job.log[-200:])


def integrity_changed(job) -> bool:
    """A --check-integrity that failed because files differ from the
    baseline (the CLI then suggests --rebaseline), not for another reason."""
    return ('--check-integrity' in job.argv and '--rebaseline' not in job.argv
            and any('--rebaseline' in line for line in job.log))


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .actions import NOT_WHILE_BUSY, NOT_WHILE_PLAYING  # noqa: E402
from .details import snapshots_shown  # noqa: E402
from .gameinfo import is_installed, play_enabled  # noqa: E402
from .jobs import cli_cache_clear, cli_json, Job  # noqa: E402
from .palette_verbs import ASK, DEFAULT_PROTON  # noqa: E402
from .widgets import notify_desktop  # noqa: E402
