"""Getting games: torrents, the FitGirl feed and index, finished
downloads, the install queue, and Steam shortcuts that wait for Steam
to close."""

import json
import time
from pathlib import Path

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices

from nexus import alerts, hypervisor, instance, net, paths as NX, pipeline, steamlib, torrent
from nexus.features import has

from . import dlc, drops
from .common import alive, CLI, cli_args, DATA_DIR
from .downloads import finishing, grab_fit_line, store_moving, theatre_rows, torrent_cards
from .gameinfo import dlc_names
from .theme import G

UAC_TITLE = "Windows will ask for permission"
UAC_NOTE = ("FitGirl's setup runs as administrator, so Windows asks first whether to let it "
            "make changes, naming an unknown publisher: the installer comes with the repack, "
            "not from Nexus. Choose Yes to install. No cancels it and nothing is installed.")

# Standing in for the background agent (Windows, see _check_repack_feed):
# its alerts pace, artwork every this many checks (6 h), and this many game
# facts per site per check (the CLI keeps to 40 an hour).
STANDIN_MS = 45 * 60 * 1000
STANDIN_ART_EVERY = 8
STANDIN_FACTS = 30


def card_token(c: dict):
    """What names a card's install in a job's argv: the torrent's hash, or
    a store install's STORE:ID."""
    return (c or {}).get('hash') or (c or {}).get('spec')


STORE_FLAGS = ('--store-install', '--store-update', '--store-verify', '--store-dlc')


def store_spec(argv):
    """The STORE:ID a store job (install, update or verify) is for, else None."""
    src = install_source(argv)
    return src[1] if len(src) == 2 else None


def install_source(argv) -> list:
    """What an install job installs, to tell two apart: the repack folder
    (its first argument), or ['store', STORE:ID] for a store install, update
    or verify, which are one game whichever of them it is."""
    args = cli_args(argv)
    return ['store', args[1]] if args[:1] and args[0] in STORE_FLAGS and len(args) > 1 \
        else args[:1]


def _store_name(other: str) -> str:
    """The store Epic says manages a game, as people know it."""
    low = ' '.join(other.lower().split())
    if low in ('origin', 'ea', 'ea app', 'the ea app', 'ea desktop'):
        return "the EA app"
    if low in ('uplay', 'ubisoft', 'ubisoft connect'):
        return "Ubisoft Connect"
    return other


class DownloadsMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    def _default_install_cmd(self, path: str) -> list[str]:
        """An install with the Settings defaults (what the Install page would
        start with), for one-click installs from a toast."""
        cmd = [*CLI, path, '--yes', '--log', '--defer-steam']
        if not self.config.get('unattended', True):
            cmd.append('--interactive')
        if has('launch_profiles') and base_new_games():
            cmd.append('--use-base-profile')
        return cmd

    def _repack_ready(self, c: dict):
        if not self.repacks_on():                 # Settings > Repack features off
            return
        name, path = c['name'], c['path']
        if c.get('update_for'):
            text, verb = f"A new release of {name} has finished downloading.", "Update"
        else:
            text, verb = f"{name} has finished downloading and is ready to install.", "Install"
        if self._theatre:
            self.theatre.moment(text, None, f"torrent:{c.get('hash')}" if c.get('hash') else None)
        else:
            self.toast(text, 'info', [
                (verb, lambda: self._start_install(self._default_install_cmd(path), name,
                                                   c.get('slug') or '')),
                ("Options…", lambda: (self.open_install(), self.install._pick(path, name)))],
                30000)
        if not self.isActiveWindow():
            notify_desktop(f"{name} is ready to install", "Open Nexus to install it.")
        if self.tray is not None and not self.isVisible():
            self.tray.add_ready(c)

    def _add_torrent(self, src: str, auto: bool, undo: bool = False):
        """Hand a magnet or .torrent to the client. `undo` (a drop or a
        paste, which start a download without a button press) puts Undo
        on the toast: it removes the torrent and keeps what was downloaded."""
        def done(data, err):
            if not alive(self):
                return
            if data is None or (data or {}).get('error'):
                msg = ((data or {}).get('error') or {}).get('message') or err or "it failed"
                self.toast(f"Couldn't hand it to the torrent client — {msg}", 'error', None, 0)
                return
            h = data.get('hash')
            self.toast(f"Downloading {data.get('name') or 'the repack'}"
                       + (" — it installs when it's done." if auto else "."), 'success',
                       ("Undo", lambda: self._undo_torrent(h)) if undo and h else None,
                       8000 if undo else 5000)
            self._poll_torrents()
        cli_json(['--torrent-add', src, '--json'] + (['--auto-install'] if auto else []),
                 done, 30000)

    def _set_auto_install(self, h: str, on: bool):
        """The Install page's "Installs when done" toggle."""
        def done(data, err):
            if not alive(self):
                return
            if data is None or err:
                self.install.auto_install_failed(h)
                self.toast(f"Couldn't change that — {err or 'it failed'}", 'error', None, 0)
            self._poll_torrents()
        cli_json(['--torrent-auto-install', h, 'on' if on else 'off', '--json'], done, 30000)

    def _undo_torrent(self, h: str):
        def done(data, err):
            if alive(self):
                if err and data is None:
                    self.toast(f"Couldn't remove it — {err}", 'error', None, 0)
                self._poll_torrents()
        cli_json(['--torrent-remove', h, '--json'], done, 30000)

    def _poll_torrents(self):
        """Follow the torrent client: every torrent for the Downloads page,
        Nexus's own on the Install page and Deals cards, and install a
        finished one that asked for it. Every 2 s while Downloads is on
        screen, a download is seconds from done or a Get it moves on Deals
        (or Theatre's Discover), 10 s while something downloads, a minute
        otherwise; stops when no client is set up. With Settings > Repack
        features off it still follows the store installs (--no-client: the
        torrent client is never asked), while one is queued, runs or shows."""
        repacks = self.repacks_on()
        # (one look after a start: a store install run elsewhere shows too)
        if self._torrent_polling or not (repacks or self._store_jobs()
                                         or self.downloads.store_cards()
                                         or not getattr(self, '_store_checked', False)):
            return
        self._torrent_polling = True

        def done(data, err):
            self._torrent_polling = False
            if not alive(self):
                return
            if data is None and err:
                data = {'error': {'kind': 'torrent', 'message': err}, 'torrents': []}
            self._store_checked = True
            data = self._with_waiting(data or {})
            rows = data.get('torrents') or []
            mine = [r for r in rows if r.get('tracked')]
            self._mine_torrents = mine
            try:
                self.downloads.set_data(data)
                self.install.set_downloads(mine, torrent_cards(
                    self.downloads.data.get('pipeline')) or None)
                self._feed_deal_statuses()
                self._feed_theatre_downloads()
            except RuntimeError:
                return
            st = self.pages.get(self.SETTINGS)
            if isinstance(st, SettingsPage):        # not the lazy spot, nor while it's built
                st.set_torrent_problem(torrent_problem(data))
            if data.get('configured') is False and self.downloads._detected is None \
                    and not self._torrent_detecting:
                self._torrent_detecting = True
                cli_json(['--torrent-detect', '--json'], self._torrent_detected, 10000)
            for r in mine:
                # Once: the install marks the download installed only when it
                # succeeds, and a failed one is retried by hand (Install it now).
                # claim_install: the background agent may be about to start it.
                if r.get('done') and r.get('auto_install') and not r.get('installed') \
                        and not r.get('install_started') \
                        and r['hash'] not in self._torrents_started \
                        and r.get('path') and Path(r['path']).is_dir() \
                        and torrent.claim_install(r['hash']):
                    self._install_download(r)
            active = self.downloads.active_count()
            icon = self.icons[self.DOWNLOADS]
            icon.set_badge(active or None)
            icon.setVisible(self.repacks_on() or bool(self.downloads.store_cards()))
            moving = bool(store_moving(data.get('pipeline')))
            # The ring (w-118): how far the running downloads are, together.
            running = [r for r in self.downloads.data.get('torrents') or []
                       if not r.get('done') and not r.get('gone') and r.get('state') != 'paused']
            prog = (sum(float(r.get('percent') or 0) for r in running) / len(running) / 100
                    if running else None)
            if prog != icon.progress:
                icon.progress = prog
                icon.update()
            if (data.get('configured') is False or data.get('no_client')) and not moving:
                self._torrent_timer.stop()
            elif self._showing(self.DOWNLOADS) or (
                    self._theatre and self.theatre.tabs.current() == 'downloads'
                    and any(r['group'] != 'ready' for r in self._theatre_rows)):
                self._torrent_timer.start(2000)       # Theatre idles at 60 s on a finished list
            elif finishing(rows):
                self._torrent_timer.start(2000)       # see the finish (and install) at once
            elif self.dealspage.busy() and (self._showing(self.DEALS) or (
                    self._theatre and self.theatre.tabs.current() == 'discover')):
                self._torrent_timer.start(2000)       # a Get it on screen moves (w-193)
            elif active or any(not r.get('done') and r.get('auto_install') for r in mine):
                self._torrent_timer.start(10_000)
            else:
                self._torrent_timer.start(60_000)
        cli_json(['--torrents', '--all', '--json'] + ([] if repacks else ['--no-client']),
                 done, 20000)

    def _store_jobs(self) -> list:
        """This window's store installs that are queued or running."""
        return [j for j in self.jobs.jobs if j.kind == 'install' and j.active
                and store_spec(j.argv)]

    def _with_waiting(self, data: dict) -> dict:
        """The poll's cards plus a waiting card for each store install of
        this window that has none moving yet (queued, or starting and not
        yet writing its progress file); it replaces the card an earlier
        run ended with."""
        jobs = self._store_jobs()
        if not jobs:
            return data
        cards = list(data.get('pipeline') or [])
        live = {c.get('spec') for c in store_moving(cards)}
        for j in jobs:
            spec = store_spec(j.argv)
            if spec in live:
                continue
            cards = [c for c in cards if c.get('spec') != spec]
            cards.append(pipeline.waiting_card(spec, j.name, j.slug))
            live.add(spec)
        return {**data, 'pipeline': cards}

    def _feed_deal_statuses(self):
        """The pipeline's torrent cards onto Deals and Theatre's Discover (w-193)."""
        self.dealspage.set_downloads(torrent_cards(self.downloads.data.get('pipeline')),
                                     {g['appid'] for g in self._games if g.get('appid')})
        if self._theatre:
            self.theatre.discover.set_statuses(self.dealspage.status_for,
                                               self.dealspage.repacks())

    # ---- Theatre's Downloads tab ----
    def _feed_theatre_downloads(self):
        """Rebuild the rows from the last torrent poll, the install jobs and
        Steam/Heroic's downloads, and give them to Theatre."""
        rows = theatre_rows(self._mine_torrents, self.jobs.jobs, self._games, self._ready_at,
                            time.time(), time.monotonic(),
                            cards=self.downloads.data.get('pipeline') or None)
        had = bool(self._theatre_rows)
        self._theatre_rows = rows
        if had != bool(rows):
            self._sync_theatre_tabs()                 # Downloads shows while there's something
        if self._theatre:
            self.theatre.downloads_page.set_downloads(rows)
            self.theatre.refresh_ribbon()             # the Ribbon's Downloads line (w-108)

    def _theatre_download(self, action: str, r: dict):
        """A Downloads row's action (A) or options (X)."""
        ref = r['ref']
        if r['kind'] == 'card' and action != 'options':
            self._theatre_card_action(action, r)
        elif action == 'options':
            self._download_options(r)
        elif action in ('pause', 'resume'):
            self._torrent_send(action, [ref['hash']], False)
        elif action == 'install':
            self._install_download(ref)
        elif action == 'play':
            self.on_game_action('launch', ref)
        elif action == 'show':
            self.theatre.open_game(ref)
        elif action == 'retry':
            self._resubmit(ref, ref.argv)

    def _theatre_card_action(self, action: str, r: dict):
        """A pipeline card's row (w-96): the same actions the page's buttons run."""
        c = r['ref']
        if action in ('pause', 'resume') and c.get('hash'):
            self._torrent_send(action, [c['hash']], False)
        elif action == 'stop':
            self._ask_stop_download(r)
        elif action == 'room':
            self._pipeline_action('room', c)
        elif action in ('install', 'retry', 'verify'):
            if self._card_queued_job(c) is not None:     # already waiting: its queue controls
                self._download_options(r)
            else:
                self._pipeline_action(action, c)
        elif action in ('play', 'show'):
            g = self._card_game(c)
            if g is None:                                # never a silent no-op
                self.toast(f"{c.get('title') or 'This game'} isn't in your library yet.",
                           'warn', None, 5000)
            elif action == 'play':
                self.on_game_action('launch', g)
            else:
                self.theatre.open_game(g)
        elif action == 'log':
            self._pipeline_action('log', c)

    def _card_queued_job(self, c: dict):
        """The install job of this window that waits in the queue for a card."""
        queued, token = self.jobs.queued_installs(), card_token(c)
        return next((j for j in queued if token and token in j.argv), None)

    def _download_options(self, r: dict, focus: int = 0):
        """X on a row: its choices in the sheet. Move up / down keep it open
        (the row moves, the sheet follows it)."""
        sheet, ref, items, text = self.theatre_sheet, r['ref'], [], ''
        title = r['title']
        card = r['kind'] == 'card'
        qjob = self._card_queued_job(ref) if card else None
        labels = {}
        if card:                                         # the page's own words ("Try again")
            from .pipeline_view import buttons
            labels = {a: t for a, t, _p in buttons(
                ref, has_log=self._card_job(ref) is not None,
                has_game=self._card_game(ref) is not None)}
        if r['primary'] and r['primary'] != 'options' and not (qjob and r['primary'] == 'install'):
            from .downloads import PRIMARY_LABELS
            glyph = {'pause': 'pause', 'resume': 'play', 'play': 'play', 'install': 'download',
                     'show': 'search', 'retry': 'reset', 'room': 'storage',
                     'stop': 'close'}.get(r['primary'],
                                                                                 'check')
            items.append((labels.get(r['primary'], PRIMARY_LABELS[r['primary']]),
                          G.get(glyph, G['check']),
                          lambda: self._theatre_download(r['primary'], r)))
        if card:
            if ref['state'] == 'failed' and ref.get('reason') not in ('uac', 'cancelled') \
                    and not ref.get('store'):
                items.append((labels.get('verify', "Verify & retry"), G['check'],
                              lambda: self._theatre_card_action('verify', r)))
            if 'log' in labels:
                items.append((labels['log'], G['search'],
                              lambda: self._theatre_card_action('log', r)))
            if ref['state'] == 'ready' and r['primary'] != 'show':
                items.append((labels.get('show', "Show"), G['search'],
                              lambda: self._theatre_card_action('show', r)))
            if qjob is not None:
                queued = self.jobs.queued_installs()
                i = queued.index(qjob)
                jr = {**r, 'kind': 'job', 'ref': qjob}
                if i > 0:
                    items.append(("Move up", G['chevron_up'],
                                  lambda: self._move_install(jr, i - 1)))
                if i < len(queued) - 1:
                    items.append(("Move down", G['chevron_down'],
                                  lambda: self._move_install(jr, i + 1)))
                items.append(("Remove from the queue", G['close'], lambda: qjob.cancel()))
            if ref['stage'] == 'download' and ref['state'] != 'ready' and ref.get('hash'):
                items.append(("Stop…", G['close'], lambda: self._ask_stop_download(r)))
            token = card_token(ref)
            job = next((j for j in self.jobs.jobs if j.kind == 'install' and j.active
                        and j.state != 'queued' and token and token in j.argv), None)
            if job is not None and job.stoppable and r['primary'] != 'stop':
                # the install this card shows (a store card's Stop is its primary)
                jr = {**r, 'kind': 'job', 'ref': job}
                items.append(("Stop…", G['close'], lambda: self._ask_stop_download(jr)))
        elif r['kind'] == 'torrent' and not ref.get('done'):
            items.append(("Stop…", G['close'], lambda: self._ask_stop_download(r)))
        elif r['kind'] == 'job':
            queued = self.jobs.queued_installs()
            if ref in queued:
                i = queued.index(ref)
                if i > 0:
                    items.append(("Move up", G['chevron_up'],
                                  lambda: self._move_install(r, i - 1)))
                if i < len(queued) - 1:
                    items.append(("Move down", G['chevron_down'],
                                  lambda: self._move_install(r, i + 1)))
                items.append(("Remove from the queue", G['close'], lambda: ref.cancel()))
            elif ref.active:
                if ref.stoppable:
                    items.append(("Stop…", G['close'], lambda: self._ask_stop_download(r)))
                else:
                    text = ("An administrator installer is running. It can't be stopped from "
                            "here; finish or cancel it on the PC.")
        if not items and not text:
            return
        sheet.choose(title, items, text=text, focus=focus, keep_open=False)

    def _move_install(self, r: dict, index: int):
        self.jobs.move(r['ref'], index)
        self._feed_theatre_downloads()
        self._theatre_download('options', next((x for x in self._theatre_rows
                                                if x['key'] == r['key']), r))

    def _ask_stop_download(self, r: dict):
        """Stop on a torrent or an install, asked in the sheet with Keep
        downloading focused (A out of habit changes nothing)."""
        sheet, ref = self.theatre_sheet, r['ref']
        if r['kind'] == 'card' and ref.get('store'):
            self._store_stop(ref)
        elif r['kind'] in ('torrent', 'card'):
            h = ref['hash']
            sheet.choose(f"Stop {r['title']}?", [
                ("Keep downloading", G['check'], lambda: None),
                ("Stop and delete what's downloaded", G['trash'],
                 lambda: self._torrent_send('remove', [h], True), 'danger'),
                ("Stop, keep the files", G['close'],
                 lambda: self._torrent_send('remove', [h], False))], focus=0)
        else:
            sheet.choose(f"Stop installing {r['title']}?", [
                ("Keep installing", G['check'], lambda: None),
                ("Stop the install", G['close'], ref.cancel, 'danger')],
                text="What it has done so far is left as it is.", focus=0)

    def _install_download(self, r: dict, extra: tuple = ()):
        """Install a finished download; the CLI records on the download that
        it started, and that it's installed once it succeeds."""
        self._torrents_started.add(r['hash'])
        self.repacks.mark_seen(r['path'])
        self._start_install(self._default_install_cmd(r['path']) + ['--from-torrent', r['hash']]
                            + list(extra),
                            r.get('title') or r.get('name') or Path(r['path']).name, '')

    # ---- the Downloads page's pipeline cards (w-94) ----
    def _card_game(self, c: dict) -> dict | None:
        """A card's (or a Done recently row's) game: by slug, then by the
        store appid the Grab saved."""
        g = self.game(c['slug']) if c.get('slug') else None
        if g is None and c.get('appid'):
            appid = str(c['appid'])
            g = next((x for x in self._games if str(x.get('appid') or '') == appid), None)
        return g

    def _card_job(self, c: dict):
        """The install job of this window that failed for a card (Show log)."""
        h = card_token(c)
        return next((j for j in reversed(self.jobs.jobs) if h and j.kind == 'install'
                     and j.state == 'failed' and h in j.argv), None)

    def _pipeline_action(self, action: str, c: dict):
        """A pipeline card's button, or Done recently's (Play, Show, Clear)."""
        if action == 'clear':
            hashes = list(c['hashes'])

            def done(data, err):
                if not alive(self):
                    return
                if not (data or {}).get('cleared'):
                    self.downloads.clear_failed(hashes)
                    self.toast(f"Couldn't clear Done recently — {err or 'it failed'}",
                               'error', None, 6000)
                    return
                self.downloads.clear_failed((data or {}).get('unknown') or [])
                self._poll_torrents()
            cli_json(['--torrent-clear-history', *hashes, '--json'], done, 10000)
        elif action == 'room':
            self._card_make_room(c)
        elif action == 'stop' and c.get('store'):
            self._store_stop(c)
        elif action in ('retry', 'install') and c.get('store'):
            self._store_install(c)
        elif action in ('retry', 'verify', 'install'):
            r = next((x for x in self.downloads.data.get('torrents') or []
                      if x.get('hash') == c.get('hash')), None)
            if r is None or not r.get('path') or not Path(r['path']).is_dir():
                self.toast(f"The downloaded files of {c.get('title') or 'this game'} "
                           "aren't there any more.", 'warn', None, 6000)
                return
            self._install_download(r, ('--verify',) if action == 'verify' else ())
        elif action == 'play':
            g = self._card_game(c)
            if g is not None:
                self.on_game_action('launch', g)
        elif action == 'show':
            g = self._card_game(c)
            if g is not None:
                self._reveal_game(g['slug'])
            else:                                   # not in the library (yet): look for it
                self.go(self.LIBRARY)
                self.search.setText(c.get('title') or '')
        elif action == 'log':
            job = self._card_job(c)
            if job is not None:
                self._open_job(job)

    # ---- Make room before an install (w-192) ----
    def _forecast_make_room(self, d: dict):
        """The forecast's "Make room…" on a short drive. Once there's room,
        Install now re-runs the installs on that drive refused for space."""
        drive = str(d.get('id'))

        def then():         # asked once the removals are done: a refusal meanwhile counts
            return (("Install now", lambda: self._reinstall_disk(drive))
                    if self._disk_failed(drive) else None)
        self.room.open([{'path': d.get('mount'), 'short_by': d.get('short_by') or 0,
                         'incoming': d.get('to_write') or 0}], then)

    def _card_make_room(self, c: dict):
        """A card whose install was refused for space: room on its install
        drive, then Install now (the same as its Retry)."""
        drive = str((c.get('drives') or {}).get('install'))
        d = next((x for x in self.downloads.data.get('drives') or []
                  if str(x.get('id')) == drive), None)
        if d is None:
            self.toast("Couldn't tell which drive it installs to.", 'warn', None, 5000)
            return
        dl = c.get('download') or {}
        need = (c.get('original_bytes') or c.get('repack_bytes')
                or max(0, (dl.get('total') or 0) - (dl.get('done') or 0)))
        short = max(d.get('short_by') or 0, need - (d.get('free') or 0), 0)
        again = {k: c.get(k) for k in ('hash', 'title', 'store', 'spec', 'slug')}
        self.room.open([{'path': d.get('mount'), 'short_by': short, 'incoming': need}],
                       ("Install now", lambda: self._pipeline_action('retry', again)),
                       title=c.get('title') or '')

    # ---- a store install's card (--store-install) ----
    def _store_install(self, c: dict):
        """Install (or resume: the CLI picks up from the folder's marker) a
        store game from its card; the card of an update runs the update again."""
        spec = c.get('spec')
        if not spec:
            return
        if c.get('dlc_args'):                    # a DLC change runs as it was asked (w-249)
            cmd = [*CLI, *c['dlc_args']]
        else:
            cmd = [*CLI, '--store-update' if c.get('update') else '--store-install', spec]
        self._start_install([*cmd, '--yes', '--log', '--defer-steam'],
                            c.get('title') or spec, c.get('slug') or '')
        self._poll_torrents()

    def _store_stop(self, c: dict):
        """Stop on a store install's card: asked first; this window's job is
        cancelled (queued or running). One another Nexus runs (the agent,
        another window) can't be stopped from here."""
        spec, title = c.get('spec'), c.get('title') or "the install"
        job = next((j for j in self.jobs.jobs if j.kind == 'install' and j.active
                    and store_spec(j.argv) == spec), None)
        if job is None:
            self.toast(f"{title} is installing in another Nexus window or the background "
                       "agent. Stop it there.", 'info', None, 6000)
            return
        if not job.stoppable:
            self.toast("An administrator installer is running. It can't be stopped from "
                       "here.", 'info', None, 6000)
            return

        def stop():
            job.cancel()
            self._poll_torrents()
        if self._theatre:
            self.theatre_sheet.choose(f"Stop installing {title}?", [
                ("Keep installing", G['check'], lambda: None),
                ("Stop the install", G['close'], stop, 'danger')],
                text="What it downloaded stays, so Resume carries on from there.", focus=0)
        else:
            self.confirm(f"Stop installing {title}?",
                         "What it downloaded stays, so Resume carries on from there.",
                         "Stop", stop)

    def _disk_failed(self, drive: str) -> list[dict]:
        """What was refused for space on this drive: the downloads' torrent
        rows, and the store installs' cards (they have a `spec`)."""
        rows = {r.get('hash'): r for r in self.downloads.data.get('torrents') or []}
        out = []
        for c in self.downloads.data.get('pipeline') or []:
            if c.get('state') == 'failed' and c.get('reason') == 'disk' \
                    and str((c.get('drives') or {}).get('install')) == drive:
                if c.get('store'):
                    out.append(c)
                    continue
                r = rows.get(c.get('hash'))
                if r and r.get('path') and Path(r['path']).is_dir():
                    out.append(r)
        return out

    def _reinstall_disk(self, drive: str):
        busy = {h for j in self.jobs.active() for h in j.argv}
        for r in self._disk_failed(drive):
            if r.get('spec'):
                if r['spec'] not in busy:
                    self._store_install(r)
            elif r['hash'] not in busy:
                self._install_download(r)

    def _install_make_room(self, path: str, short_by: int, incoming: int):
        """The Install page's "won't fit": room, then Install now (its button)."""
        self.room.open([{'path': path, 'short_by': short_by, 'incoming': incoming}],
                       ("Install now", self._install_page_go),
                       title=self.install.name.text().strip() if alive(self.install) else '')

    def _install_page_go(self):
        if alive(self.install):
            self.install._go()

    def _agent_message(self, argv: list[str]):
        """From the background agent (nexus/cli/agent.py), which watches the
        same folders and client while the window may be closed: a finished
        download to offer, or a download it claimed for installing — run here
        so it shows as this window's job. Checked, since any local program
        of this user can write to the socket."""
        if len(argv) == 2 and argv[0] == '--agent-ready':
            try:
                c = json.loads(argv[1])
            except ValueError:
                return
            if isinstance(c, dict) and isinstance(c.get('path'), str) \
                    and Path(c['path']).is_dir() and isinstance(c.get('name'), str):
                self._repack_ready(c)
        elif len(argv) == 3 and argv[0] == '--agent-install':
            path, h = argv[1], argv[2]
            meta = torrent.load_tracked().get(h)
            if not isinstance(meta, dict) or not meta.get('install_started') \
                    or meta.get('installed') or not Path(path).is_dir() \
                    or h in self._torrents_started:
                return
            self._install_download({'hash': h, 'path': path,
                                    'title': meta.get('title'), 'name': meta.get('name')})

    def _torrent_detected(self, data, _err):
        self._torrent_detecting = False
        if alive(self):
            self.downloads.set_detected((data or {}).get('found') or False)

    def _use_torrent_client(self, found: dict):
        """"Use Transmission": write [torrent] client/url, then look again."""
        try:
            save_config({('torrent', 'client'): found['client'],
                         ('torrent', 'url'): found['url']})
        except (ConfigError, OSError) as e:
            self.toast(f"Couldn't save the setting — {e}", 'error', None, 0)
            return
        self.config = load_config()
        self.toast(f"Nexus now manages your {found['client'].capitalize()} downloads.",
                   'success', None, 5000)
        self._poll_torrents()

    def _torrent_control(self, action: str, hashes: list, delete: bool):
        if action == 'remove' and delete:
            n = len(hashes)
            what = (next((r.get('name') for r in self.downloads.data.get('torrents') or []
                          if r['hash'] == hashes[0]), None) if n == 1 else f"{n} torrents")
            self.confirm(f"Delete {what or 'this torrent'}?",
                         "The torrent is removed from the client and its downloaded files "
                         "are deleted. This can't be undone.", "Remove and delete files",
                         lambda: self._torrent_send(action, hashes, True))
            return
        self._torrent_send(action, hashes, False)

    def _torrent_send(self, action: str, hashes: list, delete: bool):
        def done(data, err):
            if data is None or (data or {}).get('error'):
                msg = ((data or {}).get('error') or {}).get('message') or err or "it failed"
                self.toast(f"The torrent client said no — {msg}", 'error', None, 0)
            self._poll_torrents()
        cli_json([f'--torrent-{action}', *hashes, '--json']
                 + (['--delete-data'] if delete else []), done, 20000)

    def _torrent_queue(self, where: str, h: str):
        """Move a download in the client's queue (top|up|down|bottom), then
        poll so the cards follow the client's order."""
        def done(data, err):
            if data is None or (data or {}).get('error'):
                msg = ((data or {}).get('error') or {}).get('message') or err or "it failed"
                self.toast(f"The torrent client said no — {msg}", 'error', None, 0)
            self._poll_torrents()
        cli_json(['--torrent-queue', where, h, '--json'], done, 20000)

    def _apply_downloads_config(self):
        """[downloads] queue_reorder (config only; old configs mean on)."""
        self.downloads.reorder = self.config.get('queue_reorder', True) is not False

    def _download_action(self, action: str, r: dict):
        path = r.get('path')
        if action == 'folder' and path:
            target = Path(path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(
                str(target if target.is_dir() else target.parent)))
        elif action == 'install' and path and Path(path).is_dir():
            self._install_download(r)
        elif action == 'forget':
            cli_json(['--torrent-forget', r['hash']], lambda *_: self._poll_torrents(), 10000)

    # ---- FitGirl repacks of wishlist games (Deals) ----
    def _deal_repack(self, action: str, item: dict, match: dict):
        url = match.get('url') or ''
        if action == 'page':
            if url.startswith('https://fitgirl-repacks.site/'):   # never a clone domain
                QDesktopServices.openUrl(QUrl(url))
        elif action == 'reject':
            appid = str(item.get('appid'))
            cli_json(['--repack-reject', appid, match['slug']], lambda *_: None, 10000)
            self.dealspage.forget_repack(appid)
            self.toast(f"Won't suggest “{match.get('title')}” for {item.get('title')} again.",
                       'info', None, 5000)
        elif action in ('get', 'get_only'):
            self._get_it(item, match, action == 'get')
        elif action == 'grab':                           # always the sheet (the spotlight)
            self.toast(f"Reading the repack page for {item.get('title')}…", 'info', None, 3000)
            cli_json(['--repack-page', match['slug'], '--json'],
                     lambda data, err: self._grab_sheet(item, match, data, err), 40000)

    def _get_it(self, item: dict, match: dict, auto: bool):
        """Get it (w-193): read the repack page, then start at once when it
        fits (installing when done unless `auto` is off: Download only), or
        ask in the sheet why not (no client or magnet, a guessed match, an
        HV repack, a drive short of space). The deal shows Starting… meanwhile."""
        key = f"slug:{match['slug']}"
        self.dealspage.mark_pending(key)

        def done(page, err):
            if not alive(self):
                return
            if page is None or page.get('error'):
                self.dealspage.clear_pending(key)
                self.toast("Couldn't read the repack page — "
                           f"{(page or {}).get('error') or err}", 'error', None, 0)
                return
            plan, why = pipeline.get_it_plan(page, match)
            if plan == 'go':
                self._grab(item, match, auto)
                return
            self.dealspage.clear_pending(key)
            self._grab_sheet(item, match, page, None, why)
        cli_json(['--repack-page', match['slug'], '--json'], done, 40000)

    def _grab_sheet(self, item: dict, match: dict, page, err, why: str | None = None):
        """The Grab sheet: sizes, the fit line, the choices. `why` (Get it's
        reason to ask, w-193) comes first: a guessed match or an HV repack."""
        if not alive(self):
            return
        if page is None or page.get('error'):
            self.toast("Couldn't read the repack page — "
                       f"{(page or {}).get('error') or err}", 'error', None, 0)
            return
        title = item.get('title') or match.get('title')
        sub = (f"{page.get('repack_size') or '?'} download · "
               f"{page.get('original_size') or '?'} installed")
        fit = grab_fit_line(page)
        if fit:
            sub += "\n" + fit
        elif page.get('dest'):
            sub += f" · to {page['dest']}"
        hv = page.get('hv') or match.get('hv')
        if why == 'guess':
            sub = "FitGirl matched this by name — check it's the right game\n" + sub
        elif why == 'hv' and hv:
            sub = hypervisor.note(hv) + "\n" + sub
        if hv and why != 'hv':
            sub += "\n" + hypervisor.note(hv)
        sheet = self.theatre_sheet if self._theatre else self.sheet
        items = []
        if not page.get('client'):
            items.append(("Set up a torrent client first", G['settings'],
                          lambda: self.go(self.DOWNLOADS)))
        elif not page.get('magnets'):
            sub += " — the page has no magnet link"
        else:
            items += [("Download — install when it's done", G['download'],
                       lambda: self._grab(item, match, True), True),
                      ("Download only", G['download'], lambda: self._grab(item, match, False))]
            fit = pipeline.grab_fit(page)
            needs = [{'path': ln['where'], 'short_by': ln['short_by'], 'incoming': ln['need']}
                     for ln in fit['drives'] if ln['short_by']]
            if needs:                                    # w-192: Get it now reads the page again
                items.append(("Make room for it…", G['storage'], lambda: self.room.open(
                    needs, ("Get it now", lambda: self._deal_repack('get', item, match)),
                    title=match.get('title') or item.get('title') or '')))
        items.append(("Open the repack page", G['external'],
                      lambda: self._deal_repack('page', item, match)))
        sheet.choose(f"{title}: {page.get('title') or match.get('title')}", items, sub)
        self._update_hints()

    def _grab(self, item: dict, match: dict, auto: bool):
        key = f"slug:{match['slug']}"
        self.dealspage.mark_pending(key)                  # Starting… (w-193)

        def done(data, err):
            if not alive(self):
                return
            if data is None or (data or {}).get('error'):
                self.dealspage.clear_pending(key)
                msg = ((data or {}).get('error') or {}).get('message') or err or "it failed"
                self.toast(f"Couldn't start the download — {msg}", 'error', None, 0)
                return
            self.dealspage.mark_pending(key, data.get('hash'))
            self.toast(f"Downloading {item.get('title')} ({data.get('repack_size') or '?'})"
                       + (" — it installs when it's done." if auto else "."), 'success',
                       [("Downloads", lambda: self.go(self.DOWNLOADS))], 6000)
            self._poll_torrents()
        # A FitGirl catalogue game has no appid: never send "None" (w-146).
        appid = ['--appid', str(item['appid'])] if item.get('appid') is not None else []
        cli_json(['--repack-grab', match['slug']] + appid + ['--json']
                 + (['--auto-install'] if auto else []), done, 40000)

    # ---- a deal surface's pipeline actions (w-193) ----
    def _deal_card(self, c: dict) -> dict | None:
        """The card as the last poll has it (the surface's copy may be old)."""
        h = (c or {}).get('hash')
        return next((x for x in self.downloads.data.get('pipeline') or []
                     if h and x.get('hash') == h), None)

    def _card_has_log(self, c: dict) -> bool:
        """Whether a card's failed install left a log here (Show log)."""
        return self._card_job(c) is not None

    def _deal_card_action(self, action: str, c: dict):
        """Pause, Resume, Cancel…, Install, Play… from a Deals card or row,
        or Theatre's deal sheet: the Downloads page's own actions."""
        c = self._deal_card(c)
        if c is None:
            self._poll_torrents()
            return
        if action in ('pause', 'resume'):
            self._torrent_send(action, [c['hash']], False)
        elif action == 'cancel':
            self._deal_cancel(c)
        elif self._theatre:
            self._theatre_card_action(action, {'kind': 'card', 'ref': c, 'primary': None,
                                               'title': c.get('title') or "Game"})
        else:
            self._pipeline_action(action, c)

    def _deal_cancel(self, c: dict):
        """Cancel… asks first, Keep downloading focused; Cancel removes the
        torrent from the client and keeps what it downloaded."""
        sheet = self.theatre_sheet if self._theatre else self.sheet
        h = c['hash']
        sheet.choose(f"Cancel {c.get('title') or 'the download'}?", [
            ("Keep downloading", G['check'], lambda: None),
            ("Cancel, keep the files", G['close'],
             lambda: self._torrent_send('remove', [h], False))],
            text="The torrent leaves the client; what it downloaded stays in its folder.",
            focus=0)

    def _check_repack_feed(self):
        """Ask the CLI whether FitGirl posted newer repacks of installed
        games (it fetches at most every 6 h); reload the library when the
        answer differs from what the tiles show.

        On Windows there's no agent service: Start with Windows opens this
        window in the tray instead, so with no console agent running the
        window keeps the agent's pace here (alerts and game facts every 45
        min, artwork every 6 h). The torrent and folder watchers run all the
        time anyway."""
        agent = instance.agent_running()
        standin = not agent and not has('systemd_agent')
        self._feed_timer.start(STANDIN_MS if standin else 6 * 3600 * 1000)
        self._feed_checks += 1
        if self.config.get('gamedb_enabled') and self.repacks_on():
            self._sync_repack_index()
        if not agent:                             # else the agent checks, more often
            cli_json(['--check-alerts', '--json'], self._alerts_checked, 120000)
        if standin and self._feed_checks % STANDIN_ART_EVERY == 0 \
                and self.config.get('api_key') and not self._playing:
            # The first fill ran when the library loaded; the CLI stamps it
            # and skips it when it already ran today.
            cli_json(['--fill-art', '--if-stale', '--json'], self._art_fill_done, 600000)
        if not agent and not self._playing:
            cli_json(['--game-facts', '--fill', str(STANDIN_FACTS), '--json'],
                     lambda *_: None, 600000)
        if not self.repacks_on() or \
                not any(g.get('source', 'nexus') == 'nexus' for g in self._games):
            return

        def done(data, _err):
            if data is None:
                return
            found = data.get('updates') or {}
            shown = {g['slug']: g.get('repack_online') for g in self._games
                     if g.get('source', 'nexus') == 'nexus' and g.get('repack_online')}
            if found != shown:
                fresh = [p['title'] for k, p in found.items() if k not in shown]
                self.reload_library()
                if fresh:
                    self.toast(f"FitGirl posted an update for {', '.join(fresh[:2])}"
                               + (f" and {len(fresh) - 2} more" if len(fresh) > 2 else '')
                               + ".", 'info', None, 8000)
        cli_json(['--repack-feed', '--json'], done, 120000)

    def _art_fill_done(self, data, _err):
        if (data or {}).get('filled') and alive(self):
            self.reload_library()

    def _alerts_checked(self, data, _err):
        """What --check-alerts just pushed to the phone (once each): deals get
        a toast too; repack updates and GE-Proton have their own already.
        Hidden in the tray, the window says all of them on the desktop, as
        the agent would."""
        if not data or not alive(self):
            return
        if data.get('alerts') and not self.isVisible():
            for title, body in alerts.messages(data['alerts']):
                notify_desktop(title, body)
        free = [a for a in data.get('alerts') or () if a.get('kind') == 'free']
        if free:
            text = (free[0]['text'] + "." if len(free) == 1 else
                    f"{len(free)} new free games to claim: "
                    + ", ".join(a['title'] for a in free[:3]) + ("…" if len(free) > 3 else "."))
            self.toast(text, 'info', [("Free", self._show_free)], 10000)
        deals = [a for a in data.get('alerts') or () if a.get('kind') in ('atl', 'sale')]
        if not deals:
            return
        text = (deals[0]['text'] + "." if len(deals) == 1 else
                f"{len(deals)} wishlist games just hit a low or a sale: "
                + ", ".join(a['title'] for a in deals[:3]) + ("…" if len(deals) > 3 else "."))
        self.toast(text, 'info', [("Deals", lambda: self.go(self.DEALS))], 10000)

    def _show_free(self):
        self.dealspage.show_section('free')
        self.dealspage.refresh_free(force=True)         # the check just fetched it
        self.go(self.DEALS)

    def _sync_repack_index(self):
        """FitGirl's catalogue against the wishlist (the CLI syncs at most
        every 6 h, and pushes new matches to the phone): toast what's new,
        and show the matches on Deals."""
        def done(data, _err):
            if not data or not alive(self):
                return
            news = data.get('new_matches') or []
            if news:
                names = [n.get('title') or n['slug'] for n in news]
                text = (f"{len(names)} wishlist games are on FitGirl." if data.get('first')
                        else f"On FitGirl: {', '.join(names[:2])}"
                        + (f" and {len(names) - 2} more." if len(names) > 2 else "."))
                self.toast(text, 'info', [("Show", self._show_fitgirl_deals)], 10000)
            if news or (data.get('matches') and not self.dealspage.repacks()):
                self.dealspage._loaded = False         # pick the matches up from the CLI
                if self._showing(self.DEALS):
                    self.dealspage.refresh()
        cli_json(['--repack-index', '--json'], done, 300000)

    def _show_fitgirl_deals(self):
        self.dealspage.see_all('fitgirl')
        self.go(self.DEALS)

    def _repack_scanned(self, cands: list[dict]):
        if not self.repacks_on():
            cands = []
        updates = {c['update_for']: c['path'] for c in cands
                   if c.get('update_for') and c.get('complete', True)}
        if updates == self._repack_updates:
            return
        self._repack_updates = updates
        for g in self._games:
            if g.get('source', 'nexus') != 'nexus':
                continue
            g['repack_update'] = updates.get(g['slug'])
            if g['repack_update']:
                g['update_pending'] = True
        self._home_sig = None
        self.apply_filter()
        self.dash_update('updates')

    def open_install(self, path: str | None = None):
        self.install.open(self.config)
        self.go(self.INSTALL)
        if path:
            self.install._pick(path)

    def dragEnterEvent(self, ev):
        # A repack folder, .torrent, magnet link, .exe or installer dropped on
        # the window opens the Install page with it (never in Theatre).
        if not self._theatre and drops.from_mime(ev.mimeData()):
            ev.acceptProposedAction()
            self._drop_hover(self._showing(self.INSTALL))
        else:
            super().dragEnterEvent(ev)

    def dragLeaveEvent(self, ev):
        self._drop_hover(False)
        super().dragLeaveEvent(ev)

    def _drop_hover(self, on: bool):
        """Light the Install page's drop zone while a usable drag is over it."""
        self.install.drop_zone.set_hover(on)

    def dragMoveEvent(self, ev):
        if not self._theatre and drops.from_mime(ev.mimeData()):
            ev.acceptProposedAction()
        else:
            super().dragMoveEvent(ev)

    def dropEvent(self, ev):
        self._drop_hover(False)
        items = [] if self._theatre else drops.from_mime(ev.mimeData())
        if items:
            ev.acceptProposedAction()
            self.take_items(items)
        else:
            super().dropEvent(ev)

    def _take_pasted(self, items: list):
        self.take_items(items, pasted=True)

    def take_items(self, items: list[tuple[str, str]], pasted: bool = False):
        """What a drop or a paste on the Install page brought (drops.classify):
        links go to the torrent client, installing when done, with Undo; the
        first folder, .exe or installer is picked on the Install page."""
        if not items:
            if pasted:
                self.toast("Nothing to add there. Copy a magnet link, a .torrent file or "
                           "a game folder, then paste.", 'info')
            return
        links = [v for k, v in items if k in drops.LINKS]
        local = [(k, v) for k, v in items if k not in drops.LINKS]
        if links and not self.repacks_on():
            self.toast("Repack features are off, so Nexus doesn't download torrents.", 'warn',
                       ("Turn on", lambda: self._open_settings('installing', 'repacks')))
            links = []
        elif links and (self.downloads.data or {}).get('configured') is False:
            self.toast("Set up a torrent client first.", 'warn',
                       ("Set up", lambda: self.go(self.DOWNLOADS)))
            links = []
        if local:
            kind, path = local[0]
            self.open_install()
            if kind == 'folder':
                self.install._pick(path)
            elif kind == 'exe':
                self.install.pick_exe(path)
            else:
                self.install.pick_import(path)
        elif links and not self._showing(self.INSTALL):
            self.open_install()
        for src in links:
            self._add_torrent(src, True, undo=True)

    # ---- installs through Steam / Heroic ----
    def _resume_install(self, game):
        """Run an unfinished install again with the arguments it started with
        (the CLI recorded them); it reuses what's already in the prefix."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        if any(j.active and j.kind == 'install' and j.slug == slug for j in self.jobs.jobs):
            self.toast(f"{name} is already installing.", 'info', None, 3000)
            return
        argv = list(game['incomplete'].get('argv') or [])
        if not argv:
            self.toast(f"Nexus doesn't know how {name} was started — install it again from "
                       f"the Install page.", 'warn')
            return
        for flag in ('--yes', '--log', '--defer-steam'):
            if flag not in argv:
                argv.append(flag)
        game['resuming'] = True
        self._start_install([*CLI, *argv], name, slug)

    def _request_install(self, game):
        """Install pressed on a game you own: Steam's install dialog (or
        Heroic's prompt) opens; Nexus then follows the download."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        url = game.get('install_url') or ''
        if game.get('source') == 'gog' and game.get('app_name'):
            # Nexus installs it from GOG itself: a card on Downloads follows
            # it (on Windows too; GOG Galaxy is the game's second action).
            self._install_from_store(game)
            return
        if game.get('source') == 'epic' and game.get('app_name'):
            other = str((game.get('epic') or {}).get('third_party') or '')
            if other:                       # Epic only lists it: another store installs it
                self.toast(f"Install {name} in {_store_name(other)}: Epic doesn't install "
                           f"that game.", 'info', None, 5000)
            else:                           # Nexus installs it from Epic (w-232; Windows w-234)
                self._install_from_store(game)
            return
        if game.get('source') == 'gog':
            # A row without its product id: GOG Galaxy at the game, or its
            # gog.com page: nothing to follow.
            if not url:
                self.toast(f"Install {name} from GOG.", 'info', None, 4000)
                return
            web = url.startswith('https://')
            self.run(['--open-url', url], f"Opening {name} on "
                     f"{'gog.com' if web else 'GOG Galaxy'}", slug, 'launch')
            if web:
                self.toast(f"{name}'s gog.com page is open: download it there.", 'info', None,
                           5000)
            return
        store = "Steam" if game.get('source') == 'steam' else "Heroic"
        self._install_req[slug] = time.monotonic()
        game['install_requested'] = True
        self.run(['--open-url', url], f"Installing {name} with {store}",
                 slug, 'launch')
        self.toast(f"{store} will ask where to install {name} — Nexus follows the download.",
                   'info', None, 5000)
        self._home_sig = None
        self.apply_filter()
        self._game_changed(slug)
        self._watch_installs()

    def _install_from_store(self, game):
        """Install an owned store game (GOG, Epic) from the store itself:
        --store-install SOURCE:APP. When a GOG game has a Linux version that
        is older than the Windows one (and Linux versions are preferred),
        ask which to install; otherwise queue it and let the CLI pick
        (`--platform auto`)."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        spec = f"{game['source']}:{game['app_name']}"
        base = [*CLI, '--store-install', spec, '--yes', '--log', '--defer-steam']

        def queue(*extra):
            self._start_install([*base, *extra], name, slug)
            self._poll_torrents()

        def dlc_then(plan, extra=()):
            """The plan has DLC to pick from: ask, then queue with the choice."""
            if not dlc.tickable(plan.get('dlc')):
                queue(*extra)
                return
            dlc.ask_dlc(self, name, plan, lambda ids: queue(*extra, *dlc.dlc_args(plan, ids)))
            self._update_hints()

        asks_platform = game['source'] == 'gog' and has('native_games') \
            and self.config.get('prefer_native', True)
        asks_dlc = dlc.hint(game)
        if not asks_platform and not asks_dlc:
            queue()
            return

        def pick_platform(platform):
            extra = ('--platform', platform)
            if not asks_dlc:
                queue(*extra)
                return
            cli_json(['--store-install', spec, '--dry-run', '--json', *extra],
                     lambda d, _e: alive(self) and dlc_then(d or {}, extra), 90000)

        def got(data, _err):
            if not alive(self):
                return
            data = data or {}
            if data.get('choice') != 'ask':
                dlc_then(data)
                return
            versions = {p.get('platform'): p.get('version') or ''
                        for p in data.get('platforms') or [] if isinstance(p, dict)}
            sheet = self.theatre_sheet if self._theatre else self.sheet
            sheet.choose(f"Install {name}", [
                (f"Linux version {versions.get('linux', '?')} (older)", G['download'],
                 lambda: pick_platform('linux'), True),
                (f"Windows version {versions.get('windows', '?')} (runs through Proton)",
                 G['proton'], lambda: pick_platform('windows'))],
                "GOG's Linux version of this game is older than its Windows one.")
            self._update_hints()
        self.toast("Checking GOG's versions" if asks_platform else "Checking for DLC",
                   'info', None, 2500)
        cli_json(['--store-install', spec, '--dry-run', '--json'], got, 90000)

    def _change_dlc(self, game, args):
        """Add or remove a store game's DLC (`--store-dlc SPEC --add/--remove`):
        one install-kind job, so its card and toast follow it."""
        spec = game.get('store_spec')
        if not spec or not args:
            return
        self._start_install([*CLI, *args, '--yes', '--log', '--defer-steam'],
                            game.get('display_name', game['slug']), game['slug'])
        self._poll_torrents()

    def _manage_dlc(self, game):
        """The DLC… action: the game's Manage → DLC on the desktop; in
        Theatre (a pad can't reach a panel) the same picks in a modal."""
        slug, name = game['slug'], game.get('display_name', game['slug'])
        spec = game.get('store_spec')
        if not spec:
            return
        if not self._theatre:
            self._reveal_game(slug)
            self.details.open_section('dlc')
            return
        self._dlc_modal(game)

    def _dlc_modal(self, game):
        """Manage → DLC's picks in the modal (Theatre's, at its scale)."""
        name, spec = game.get('display_name', game['slug']), game.get('store_spec')

        def got(data, err):
            if not alive(self):
                return
            rows = (data or {}).get('dlc')
            if not rows:
                why = ((data or {}).get('error') or {}).get('message') or err or 'try again'
                self.toast(f"Couldn't read {name}'s DLC — {why}", 'warn', None, 6000)
                return
            dlc.ask_manage(self, name, rows, spec, lambda args: self._change_dlc(game, args))
        self.toast("Checking DLC", 'info', None, 2000)
        cli_json(['--store-dlc', spec, '--list', '--json'], got, 90000)

    def _watch_installs(self):
        """Poll while something is downloading or was just asked for."""
        now = time.monotonic()
        for slug, t0 in list(self._install_req.items()):
            if now - t0 > 600:                         # the dialog was closed, most likely
                del self._install_req[slug]
        busy = self._install_req or any(g.get('installing') for g in self._games)
        if busy and not self._install_timer.isActive():
            self._install_timer.start()
        elif not busy:
            self._install_timer.stop()

    def _install_tick(self):
        """While Steam/Heroic download something: read just their manifests
        and queue (in-process, on the thread pool). Progress repaints the
        tile; a download starting, finishing or vanishing reloads the
        library once."""
        if self._install_query:
            return
        self._install_query = True
        cfg = steamlib.find_heroic_config()
        in_thread(lambda: steamlib.downloads(NX.STEAM_ROOT, cfg), self._on_downloads)

    def _on_downloads(self, d, error):
        self._install_query = False
        if error is not None or d is None:
            return
        steam, done = d.get('steam') or {}, set(d.get('steam_installed') or [])
        queued = set(d.get('heroic') or [])
        changed = False
        for g in self._games:
            if is_installed(g):
                continue
            if g.get('source') == 'steam':
                new = steam.get(g.get('appid'))
                if g.get('appid') in done or bool(new) != bool(g.get('installing')):
                    changed = True
                elif new and new != g.get('installing'):
                    g['installing'] = new                # just progress: repaint in place
                    self._game_changed(g['slug'])
            elif g.get('source') == 'heroic':
                if (g.get('app_name') in queued) != bool(g.get('installing')):
                    changed = True
        if changed:
            # Whatever was downloading (or asked for) and is installed after
            # the reload gets a "ready to play" toast (see _on_library).
            self._watch_finish = {g['slug'] for g in self._games if not is_installed(g)
                                  and (g.get('installing') or g['slug'] in self._install_req)}
            self._home_sig = None
            self.reload_library()
            return
        self._watch_installs()

    def _start_install(self, cmd, name, slug=''):
        """Installs start at once: with --defer-steam the CLI leaves the Steam
        shortcut for later if Steam is running (see _install_followups)."""
        src = install_source(cmd)
        if any(j.active and j.kind == 'install' and ((slug and j.slug == slug)
                                                      or (src and install_source(j.argv) == src))
               for j in self.jobs.jobs):
            self.toast(f"{name} is already being installed.", 'info', None, 3000)
            return
        if self._uac_note_first(cmd, name, slug):
            return
        self.jobs.submit(Job(cmd, f"Installing {name}", slug or None, 'install', name))
        # From the Install page, on to the library to watch it; started from a
        # toast or a menu, stay where you are (the bottom strip shows it).
        if self.current() == self.INSTALL:
            self.go(self.LIBRARY)

    def _uac_note_first(self, cmd, name, slug) -> bool:
        """Windows, before the first install: a note that setup runs as
        administrator, so Windows asks (UAC). Shown once (library.json
        `uac_note_shown`); installs asked for while it's up wait for it too. Not for the Install
        button's own submit, whose footer says it. True when this one waits."""
        if has('proton'):
            return False
        modal = self._open_modal()
        waiting = getattr(self, '_uac_waiting', None)
        if waiting and modal is not None and modal.title.text() == UAC_TITLE:
            waiting.append((cmd, name, slug))
            return True
        args = cli_args(cmd)
        if self.current() == self.INSTALL and self.install._from_panel:
            # The Install button's own submit: its footer already says it ("Windows asks for admin once").
            if not self.prefs.uac_note_shown:
                self.prefs.uac_note_shown = True
                self.prefs.save()
            return False
        if self.prefs.uac_note_shown or (args[:1] == ['--import'] and len(args) > 1
                                         and Path(args[1]).is_dir()):
            return False                    # seen, or a game folder: nothing runs as admin
        self._uac_waiting = [(cmd, name, slug)]
        self.prefs.uac_note_shown = True
        self.prefs.save()

        def go():
            queued, self._uac_waiting = self._uac_waiting, []
            for c, n, s in queued:
                self._start_install(c, n, s)
        self.confirm(UAC_TITLE, UAC_NOTE, "Install", go, danger=False)
        return True

    def _install_followups(self, job):
        """What an install job's events ask for once it ends: the success
        toast (with a way to change the picked .exe and to bin the repack),
        a deferred Steam shortcut, or the right kind of retry."""
        ev, name = job.events, job.name
        if store_spec(job.argv):
            self._poll_torrents()                   # its card moves on: Ready or Failed
        if job.state == 'done':
            inst = ev.get('installed') or {}
            slug = inst.get('slug') or job.slug
            picked = ev.get('exe-candidates') or {}
            cands = picked.get('candidates') or []
            actions = []
            if len(cands) > 1:
                actions.append(("Change game file", lambda: self._open_job(job)))
            src = inst.get('source')
            if src and not inst.get('repack_trashed') and not store_spec(job.argv):
                actions.append(("Trash repack", lambda: self.run(
                    ['--trash-repack-dir', src], f"Moving the {name} repack to the Trash")))
            if slug:
                actions.insert(0, ("Play", lambda: (g := self.game(slug)) is not None
                                   and self.on_game_action('launch', g)))
            text = (f"{name} updated to {inst['version']}" if inst.get('update') and inst.get('version')
                    else f"{name} is updated" if inst.get('update') else f"{name} is installed")
            if inst.get('skipped'):                     # the admin prompt was declined
                text += " (redistributables skipped)"
            if inst.get('dlc_change'):                       # Manage → DLC (w-249)
                text = f"{name}'s DLC are updated"
            notes = []                                       # what happened to the store's DLC
            names = [str(n) for n in inst.get('dlc') or () if n]
            if names and not inst.get('dlc_change'):         # installed with no question asked too
                notes.append("with DLC: " + dlc_names([{'name': n} for n in names]))
            if dlc_names(inst.get('dlc_failed')):            # one the store sent but didn't arrive
                notes.append(f"DLC that didn't install: {dlc_names(inst['dlc_failed'])}")
            elif dlc_names(inst.get('dlc_left_out')) and not inst.get('dlc_change'):
                notes.append(f"owned DLC not installed: {dlc_names(inst['dlc_left_out'])}")
            if notes:
                text += f" ({'; '.join(notes)})"
            if len(cands) > 1 and picked.get('chosen'):
                text += f" — it starts {Path(picked['chosen']).name}"
            if slug:
                self._ready_at[slug] = time.time()
            if self._theatre:                              # a pad can't reach a toast
                self.theatre.moment(text, self.game(slug) if slug else None,
                                    f"game:{slug}" if slug else None)
                self._feed_theatre_downloads()
            else:
                self.toast(text, 'success', actions or None, 12000)
            if not self.isActiveWindow():
                notify_desktop(text, "Ready to play.")
            if inst.get('steam_pending') and slug:
                self._add_to_steam_later(slug, name)
        elif job.state == 'failed':
            argv = [a for a in job.argv if a not in ('--interactive', '--unattended')]
            log = ("Show log", lambda: self._open_job(job))
            if (ev.get('install-cancelled') or {}).get('why') == 'uac':
                # No at the admin prompt: the user's choice, not a failure.
                self.toast(f"{name or 'The game'} wasn't installed — Windows' admin prompt "
                           f"was declined.", 'info',
                           [("Try again", lambda: self._resubmit(job, job.argv))], 10000)
                return
            if 'antivirus' in ev:
                # What Defender took, in a sheet; the toast brings it back.
                self.show_antivirus(job)
                actions = [("What happened", lambda: self.show_antivirus(job)),
                           ("Retry", lambda: self._resubmit(job, job.argv)), log]
            elif 'retry-interactive' in ev:
                actions = [("Retry with setup window", lambda: self._resubmit(
                    job, [*argv, '--interactive'])), log]
            else:
                actions = [("Retry", lambda: self._resubmit(job, job.argv))]
                if '--verify' not in job.argv and not store_spec(job.argv):
                    actions.append(("Verify & retry", lambda: self._resubmit(
                        job, [*job.argv, '--verify'])))
                actions.append(log)
            self.toast(f"{job.title} — failed", 'error', actions, 15000)
            if not self.isActiveWindow():
                notify_desktop(f"{job.title} failed", job.detail or "Open Nexus for the log.")

    def _resubmit(self, job, argv):
        self.jobs.submit(Job(list(argv), job.title, job.slug, job.kind, job.name))

    STEAM_PENDING = DATA_DIR / 'steam-pending.json'

    def _steam_pending(self, slug=None, name=None, add=True) -> list[dict]:
        """Shortcuts still owed to Steam, on disk: quitting Nexus before
        Steam doesn't lose them (they're picked up at the next start)."""
        try:
            items = json.loads(self.STEAM_PENDING.read_text(encoding='utf-8'))
            items = [i for i in items if isinstance(i, dict) and i.get('slug')]
        except (OSError, ValueError):
            items = []
        if slug is not None:
            items = [i for i in items if i['slug'] != slug]
            if add:
                items.append({'slug': slug, 'name': name or slug})
            net.save_json(self.STEAM_PENDING, items)
        return items

    def _resume_steam_pending(self):
        known = {g['slug']: g for g in self._games if g.get('source', 'nexus') == 'nexus'}
        for i in self._steam_pending():
            g = known.get(i['slug'])
            if g is None or g.get('steam'):          # gone, or added some other way
                self._steam_pending(i['slug'], add=False)
            else:
                self._add_to_steam_later(i['slug'], i.get('name') or i['slug'])

    def _resume_steam_base(self):
        """Steam launch options for the base profile that waited for Steam to
        close last time (w-242): written as soon as it is closed."""
        if not has('launch_profiles'):
            return

        def got(info, _err):
            apps = (info or {}).get('apps') or {}
            if any(str(e.get('state', '')).startswith('pending') for e in apps.values()):
                self.run(['--steam-base-flush'], STEAM_FLUSH_TITLE, steam=True)
        cli_json(['--steam-base-status', '--json'], got, 60000, ttl=0)

    def _add_to_steam_later(self, slug, name):
        """The Steam shortcut an install skipped because Steam was running:
        written as soon as Steam is closed (the banner waits for it)."""
        self._steam_pending(slug, name)

        def go():
            self._steam_pending(slug, add=False)
            j = Job([*CLI, '--steam', slug], f"Adding {name} to Steam", slug, 'task', name)
            j.done.connect(lambda code: code == 0 and self.toast(
                f"{name} is in Steam now.", 'success', ("Start Steam", start_steam), 10000))
            self.jobs.submit(j)
        self.gate.run(f"add {name} to Steam", go)


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .baseprofile import STEAM_FLUSH_TITLE  # noqa: E402
from .config import ConfigError, load_config, save_config  # noqa: E402
from .gameinfo import is_installed  # noqa: E402
from .install import base_new_games  # noqa: E402
from .jobs import cli_json, in_thread, Job  # noqa: E402
from .settings import SettingsPage  # noqa: E402
from .settings_play import torrent_problem  # noqa: E402
from .widgets import notify_desktop, start_steam  # noqa: E402
