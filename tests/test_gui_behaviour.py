"""Operational behaviour of the main window: what survives a failed reload,
what a game being busy or running allows, duplicate jobs, confirmations,
search. Offscreen, one window for the class, every CLI call stubbed."""

import time
import unittest
from datetime import datetime
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, stop_leftovers, flush_deletes, check_no_leaked_windows
    from test_gui_window import fake_games
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers, flush_deletes, check_no_leaked_windows
    from tests.test_gui_window import fake_games
from tests.patching import linux_features, patch_gui, set_gui  # noqa: E402
from nexus.gui.palette_verbs import ASK, DEFAULT_PROTON  # noqa: E402
from nexus.gui.win_actions import backup_when  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import Qt, QPoint, QPointF, QProcess
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QApplication, QPushButton, QWidget


@unittest.skipIf(nx is None, "PyQt6 not available")
class Gates(unittest.TestCase):
    def keys(self, g):
        return {a.key: a for a in nx.game_actions(g)}

    @linux_features
    def test_running_game_cant_be_uninstalled_or_restored(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a', 'playing': True}
        acts = self.keys(g)
        for k in ('uninstall', 'restore-saves'):
            self.assertFalse(acts[k].enabled, k)
            self.assertIn("running", acts[k].label)
        self.assertTrue(acts['tool:kill'].enabled)          # the way out stays open
        self.assertFalse(nx.play_enabled(g))

    def test_busy_game_offers_no_second_job(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a', 'busy': True}
        acts = self.keys(g)
        self.assertFalse(acts['uninstall'].enabled)
        self.assertFalse(acts['add-steam'].enabled)
        self.assertTrue(acts['favorite'].enabled)
        self.assertFalse(nx.play_enabled(g))
        self.assertEqual(nx.play_label(g), "Working…")

    def test_idle_game_is_untouched(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a'}
        self.assertTrue(all(a.enabled for a in nx.game_actions(g)))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Widgets(unittest.TestCase):
    def test_wheel_passes_over_an_unfocused_combo(self):
        cb = nx.NoWheelCombo()
        cb.addItems(["a", "b", "c"])
        fired = []
        cb.activated.connect(fired.append)
        ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, -120),
                         Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                         Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(cb, ev)
        self.assertEqual(cb.currentIndex(), 0)
        self.assertEqual(fired, [])
        self.assertFalse(ev.isAccepted())                 # on to the scroll area
        cb.deleteLater()

    def test_toast_action_runs_once(self):
        calls = []
        t = nx.Toast("x", 'info', ("Retry", lambda: calls.append(1)))
        b = t._buttons[0]
        b.click()
        b.click()
        self.assertEqual(calls, [1])
        t.deleteLater()

    def test_error_toasts_stay(self):
        host_parent = QWidget()
        host = nx.ToastHost(host_parent)
        host.show_toast("boom", 'error')
        t = host.lay.itemAt(0).widget()
        self.assertIsNone(t._timer)
        host_parent.deleteLater()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Regressions(unittest.TestCase):
    def test_list_view_keeps_every_selected_row(self):
        lv = nx.ListView()
        self.addCleanup(lv.deleteLater)
        lv.set_games(fake_games())
        lv.mark_selected({'alpha', 'gamma'})
        rows = {i.row() for i in lv.selectedIndexes()}
        got = {lv.item(r, 1).data(Qt.ItemDataRole.UserRole) for r in rows}
        self.assertEqual(got, {'alpha', 'gamma'})

    def test_list_view_asks_for_icons_of_visible_rows_only(self):
        import tempfile
        from pathlib import Path
        from PyQt6.QtGui import QImage
        with tempfile.TemporaryDirectory() as d:
            im = QImage(8, 12, QImage.Format.Format_RGB32)
            im.fill(0x00ff00)
            games = []
            for i in range(300):
                f = Path(d, f'{i:03}.png')
                im.save(str(f))
                games.append({'slug': f'g{i:03}', 'display_name': f'G{i:03}', 'cover': str(f)})
            lv = nx.ListView()
            self.addCleanup(lv.deleteLater)
            lv.resize(600, 400)
            asked, keyed = [], []
            real_key = nx.ART.key
            with mock.patch.object(nx.ART, 'request_key', lambda k, cb=None: asked.append(k[0])), \
                    mock.patch.object(nx.ART, 'key', lambda *a, **k: keyed.append(a[0]) or real_key(*a, **k)):
                lv.show()
                lv.set_games(games)
                QApplication.processEvents()
                lv._load_visible()
                self.assertGreater(len(asked), 0)
                self.assertLess(len(asked), 50)
                self.assertNotIn(str(Path(d, '299.png')), asked)
                lv.verticalScrollBar().setValue(lv.verticalScrollBar().maximum())
                lv._load_visible()
                self.assertIn(str(Path(d, '299.png')), asked)
                lv._load_visible()
                self.assertEqual(len(keyed), len(set(keyed)))      # one key per row
                self.assertEqual(len(asked), len(set(asked)))

    def test_hero_download_for_a_game_left_behind_is_dropped(self):
        import tempfile
        from pathlib import Path
        from PyQt6.QtGui import QImage
        pending = {}
        hb = nx.HeroBanner()
        self.addCleanup(hb.deleteLater)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nx.ART, 'fetch', lambda url, cb: pending.__setitem__(url, cb)):
            img = Path(d, 'a.png')
            im = QImage(8, 8, QImage.Format.Format_RGB32)
            im.fill(0xff0000)
            im.save(str(img))
            hb.set_game({'slug': 'a', 'hero_url': 'https://x/a.png'})
            hb.set_game({'slug': 'b', 'hero_url': 'https://x/b.png'})
            pending['https://x/a.png'](str(img))           # A's art lands late
            self.assertIsNone(hb._pm)
            pending['https://x/b.png'](str(img))
            self.assertIsNotNone(hb._pm)

    def test_big_hero_art_decodes_off_the_gui_thread(self):
        import tempfile
        from pathlib import Path
        from PyQt6.QtCore import QThreadPool
        from PyQt6.QtGui import QImage
        hb = nx.HeroBanner()
        self.addCleanup(hb.deleteLater)
        hb.resize(600, 176)
        logos = []
        hb.logo_changed.connect(logos.append)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nx.HeroBanner, 'SYNC_BYTES', 0), \
                mock.patch.object(nx.HeroBanner, '_RECENT', {}):
            def game(slug, w, rgb):
                art = Path(d, slug)
                art.mkdir()
                im = QImage(w, w // 3, QImage.Format.Format_RGB32)
                im.fill(rgb)
                im.save(str(art / 'hero.png'))
                QImage(300, 100, QImage.Format.Format_ARGB32).save(str(art / 'logo.png'))
                return {'slug': slug, 'artwork_dir': str(art)}
            a, b = game('a', 3000, 0xff0000), game('b', 2400, 0x0000ff)
            colour = lambda: hb._pm.toImage().pixel(5, 5) & 0xffffff
            hb.set_game(a)
            self.assertIsNone(hb._pm)                      # not decoded on this thread
            self.assertTrue(hb.has_logo())                 # ...but the name stays hidden
            hb.set_game(b)                                 # moved on before A finished
            QThreadPool.globalInstance().waitForDone()
            QApplication.processEvents()
            self.assertEqual(hb._pm.width(), nx.HeroBanner.DECODE_W)   # panel's widest, not 2400
            self.assertEqual(colour(), 0x0000ff)           # B's, not A's late one
            self.assertLessEqual(hb._logo.height(), 176)
            self.assertEqual(logos[-1], True)
            decodes = []
            real = nx.fit_image
            with patch_gui('fit_image',
                                   lambda *a, **k: decodes.append(a) or real(*a, **k)):
                hb.set_game(b)                             # same files: nothing to do
                hb.set_game(a)                             # A's late decode was kept
                QThreadPool.globalInstance().waitForDone()
                QApplication.processEvents()
                self.assertEqual(colour(), 0xff0000)
                hb.set_game(b)
                self.assertEqual(colour(), 0x0000ff)
            self.assertEqual(decodes, [])

    def test_tiles_follow_jobs_without_busy_work(self):
        lv = nx.LibraryView()
        self.addCleanup(lv.deleteLater)
        lv.resize(900, 600)
        lv.show()
        lv.set_games(fake_games())
        QApplication.processEvents()                           # tiles show on the next pass
        jm = nx.JobManager()
        job = nx.Job(['x'], 'Installing Alpha', 'alpha', 'install')
        tool = nx.Job(['y'], 'Tool', 'gamma', 'tool')
        job.state = tool.state = 'running'
        jm.jobs += [job, tool]
        self.assertEqual(jm.tile_jobs(), {'alpha': job})       # tools get no ring
        self.assertEqual(jm.busy_slugs(), {'alpha'})
        lv.set_jobs(jm)
        tile = lv.tiles['alpha'][0]
        self.assertIs(tile.job, job)
        self.assertTrue(tile._spinner.isActive())              # no percentage yet
        with mock.patch.object(tile, 'update') as upd:
            job.detail = 'another output line'
            lv.set_jobs(jm)
            upd.assert_not_called()                            # nothing it shows changed
            job.progress = (5, 10)
            lv.set_jobs(jm)
            upd.assert_called()
        self.assertFalse(tile._spinner.isActive())             # a percentage: no spin
        job.progress = None
        lv.set_jobs(jm)
        lv.hide()
        self.assertFalse(tile._spinner.isActive())             # off screen: no spin
        lv.show()
        self.assertTrue(tile._spinner.isActive())

    def test_job_manager_move_reorders_queued_installs_only(self):
        jm = nx.JobManager()
        run = nx.Job(['r'], 'Run', 'r', 'install')
        a, b, c = (nx.Job(['x'], n, n, 'install') for n in 'abc')
        tool = nx.Job(['t'], 'Tool', 't', 'tool')
        run.state = 'running'
        for j in (a, run, b, tool, c):
            jm.jobs.append(j)
        for j in (a, b, c):
            self.assertEqual(j.state, 'queued')
        order = lambda: [j.slug for j in jm.jobs]                       # noqa: E731
        changed = []
        jm.changed.connect(lambda: changed.append(1))
        self.assertTrue(jm.move(c, 0))                                  # first in line
        self.assertEqual(order(), ['c', 'r', 'a', 't', 'b'])            # others keep their slots
        self.assertEqual(jm.queued_installs(), [c, a, b])
        self.assertTrue(jm.move(c, 99))                                 # clamped to the end
        self.assertEqual(jm.queued_installs(), [a, b, c])
        self.assertFalse(jm.move(a, 0))                                 # already there
        self.assertFalse(jm.move(run, 0))                               # running: stays
        self.assertFalse(jm.move(tool, 0))                              # not an install
        self.assertEqual(len(changed), 2)

    def test_elapsed_timers_tick_while_output_streams(self):
        import time
        jm = nx.JobManager()
        job = nx.Job(['x'], 'X')
        job.state = 'running'
        jm.active = lambda: [job]
        page, strip = nx.ActivityPage(jm), nx.ActivityStrip(jm)
        self.addCleanup(page.deleteLater)
        self.addCleanup(strip.deleteLater)
        jm.changed.emit()
        time.sleep(0.3)
        jm.changed.emit()                                  # output keeps arriving
        for t in (page.timer, strip.timer):
            self.assertTrue(t.isActive())
            self.assertLess(t.remainingTime(), 900)        # not restarted from 1000

    def test_a_deleted_page_isnt_called_by_its_jobs(self):
        # The JobManager outlives the window's pages; a job still running
        # then (a test's leftover) used to call a lambda into the dead page.
        from PyQt6.QtCore import QEvent
        jm = nx.JobManager()
        page = nx.ActivityPage(jm)
        page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        jm.changed.emit()                                  # nothing listens now

    def test_a_widget_waiting_for_deletion_keeps_its_lambda_slots(self):
        # deleteLater() let sip drop the wrapper; a collection then cleared
        # the lambda's closure while the timer still ran, and its next tick
        # crashed natively (the Windows runner's access violation). Without
        # the keep-alive in common.py this test takes the whole run down.
        import gc
        from PyQt6.QtCore import QEvent, QTimer
        ticks = []

        class Ticking(QWidget):
            def __init__(self, parent):
                super().__init__(parent)
                self.timer = QTimer(self)
                self.timer.setInterval(1)
                self.timer.timeout.connect(lambda: ticks.append(self.isHidden()))
                self.timer.start()

        host = QWidget()
        self.addCleanup(host.deleteLater)
        w = Ticking(host)
        key = id(w)
        w.deleteLater()
        del w
        gc.collect()
        time.sleep(0.02)
        QApplication.processEvents()                       # the overdue tick, before the delete
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.assertTrue(ticks)
        self.assertEqual(host.findChildren(Ticking), [])
        self.assertNotIn(key, nx.common._DOOMED)          # let go once Qt deleted it

    def test_seen_repacks_trim_drops_the_oldest(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nx.LibraryPrefs, 'PATH', Path(d, 'prefs.json')):
            prefs = nx.LibraryPrefs()
            prefs.seen_repacks = [f'z{i:03}|f' for i in range(300)] + ['a-newest|f']
            prefs.save()
            saved = json.loads(Path(d, 'prefs.json').read_text())['seen_repacks']
            self.assertIn('a-newest|f', saved)
            self.assertNotIn('z000|f', saved)
            self.assertEqual(nx.LibraryPrefs().seen_repacks[-1], 'a-newest|f')


@unittest.skipIf(nx is None, "PyQt6 not available")
class Behaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        set_gui('CliQuery', lambda *a, **k: None)
        cls.win = nx.MainWindow()
        cls.win.resize(1300, 850)
        cls.win.show()

    @classmethod
    def tearDownClass(cls):
        stop_leftovers(cls.win.jobs)
        cls.win.close()
        cls.win.deleteLater()
        flush_deletes()
        del cls.win
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        self.win._lib_inflight = self.win._lib_again = False
        self.win._playing, self.win._launching = set(), {}
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        self.toasts = []
        self.win.toast = lambda text, kind='info', action=None, timeout=0: \
            self.toasts.append((text, kind, action))

    def tearDown(self):
        del self.win.toast
        stop_leftovers(self.win.jobs)
        self.win._busy = frozenset()

    def test_catalogue_grab_omits_appid(self):
        """A FitGirl catalogue game has no appid: Grab must not send "None" (w-146)."""
        asked = []
        with patch_gui('cli_json', lambda args, *_a, **_k: asked.append(args)):
            self.win._grab({'title': 'Tin Harbour'}, {'slug': 'tin-harbour'}, False)
            self.win._grab({'title': 'Moss Lantern', 'appid': 101}, {'slug': 'moss'}, True)
        self.assertEqual(asked, [['--repack-grab', 'tin-harbour', '--json'],
                                 ['--repack-grab', 'moss', '--appid', '101', '--json',
                                  '--auto-install']])
        # Get it (w-193) reads the page first, then grabs without an appid too.
        asked.clear()
        page = {'magnets': 1, 'client': 'transmission', 'size_bytes': 1 << 30}
        with patch_gui('cli_json', lambda args, cb, *_a, **_k: (
                asked.append(args), cb(page if args[0] == '--repack-page' else None, 'x'))):
            self.win._deal_repack('get', {'title': 'Tin Harbour'},
                                  {'slug': 'tin-harbour', 'confidence': 'exact'})
        self.assertEqual(asked, [['--repack-page', 'tin-harbour', '--json'],
                                 ['--repack-grab', 'tin-harbour', '--json', '--auto-install']])

    def test_same_reload_keeps_the_views(self):
        """An answer that says what the last one did rebuilds nothing (w-122);
        the games the tiles hold stay, and playing is still read again."""
        w = self.win
        w.go(w.LIBRARY)                         # its views are built: off screen they wait
        self.addCleanup(w.go, w.HOME)
        self.win._on_library({'games': fake_games(), 'disks': []}, '')     # the first full one
        first = list(w._games)
        self.win._playing = {'alpha'}
        with mock.patch.object(w, 'apply_filter') as rebuilt:
            w._on_library({'games': fake_games(), 'disks': []}, '')
        rebuilt.assert_not_called()
        self.assertTrue(all(a is b for a, b in zip(first, w._games)))
        self.assertTrue(next(g for g in w._games if g['slug'] == 'alpha')['playing'])

    def test_changed_reload_rebuilds(self):
        w = self.win
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        changed = fake_games()
        changed[0]['playtime_minutes'] = (changed[0].get('playtime_minutes') or 0) + 5
        with mock.patch.object(w, 'apply_filter') as rebuilt:
            w._on_library({'games': changed, 'disks': []}, '')
        rebuilt.assert_called_once()
        with mock.patch.object(w, 'apply_filter') as rebuilt:       # its inputs move too
            w.prefs.favorites.add('alpha')
            try:
                w._on_library({'games': changed, 'disks': []}, '')
            finally:
                w.prefs.favorites.discard('alpha')
        rebuilt.assert_called_once()

    def test_failed_reload_keeps_the_library(self):
        self.win._playing = {'alpha'}
        self.win._on_library(None, "timed out")
        self.assertEqual(len(self.win._games), 3)
        self.assertEqual(self.toasts[-1][1], 'error')
        self.assertEqual(self.toasts[-1][2][0], "Retry")
        stopped = []
        with mock.patch.object(self.win, '_game_stopped', stopped.append):
            # The running poll still sees alpha's entry: nothing "stops".
            self.win._apply_running({'alpha'})
        self.assertEqual(stopped, [])

    def test_reloads_coalesce(self):
        calls = []
        def fake(args, cb, *a, **k):
            if args[0] == '--library':
                calls.append(cb)
        with patch_gui('cli_json', fake):
            self.win.reload_library()
            self.win.reload_library()
            self.win.reload_library()
            self.assertEqual(len(calls), 1)               # one scan out at a time
            calls[0]({'games': fake_games()}, '')
            QApplication.processEvents()                  # the queued follow-up
            self.assertEqual(len(calls), 2)
            calls[1]({'games': fake_games()}, '')
            QApplication.processEvents()
            self.assertEqual(len(calls), 2)

    def test_same_job_twice_is_refused(self):
        with mock.patch.object(nx.Job, 'start', lambda self: None):
            self.win.run(['--refetch-art', 'alpha'], "Fetching artwork", 'alpha')
            self.win.run(['--refetch-art', 'alpha'], "Fetching artwork", 'alpha')
        self.assertEqual(len(self.win.jobs.jobs), 1)
        self.assertIn("already queued", self.toasts[-1][0])

    def test_busy_game_is_marked_and_guarded(self):
        with mock.patch.object(nx.Job, 'start', lambda self: None):
            self.win.run(['--check-integrity', 'alpha'], "Checking", 'alpha')
        self.assertTrue(self.win.game('alpha')['busy'])
        self.win.on_game_action('uninstall', self.win.game('alpha'))
        self.assertIn("busy", self.toasts[-1][0])

    def test_storage_uninstall_runs_the_cli_and_skips_a_running_game(self):
        """w-48: the Storage page's answer becomes one --uninstall job per
        repack, with the same gates as the game menu."""
        self.win._playing = {'gamma'}
        self.win._mark_states()
        ran = []
        with mock.patch.object(self.win, 'run', lambda args, *a, **k: ran.append(args)):
            self.win.storage.uninstall.emit(['alpha', 'gamma', 'steam-1'], True, True)
            self.win.storage.uninstall.emit(['alpha'], False, False)
        self.assertEqual(ran, [['--uninstall', 'alpha', '--yes', '--save-backup',
                                '--remove-snapshots'],
                               ['--uninstall', 'alpha', '--yes']])
        self.assertIn("Gamma is running", self.toasts[0][0])
        with mock.patch.object(self.win, 'on_game_action') as act:
            self.win.storage.game_action.emit('steam-uninstall', 'steam-1')
        act.assert_called_once_with('steam-uninstall', self.win.game('steam-1'))

    def test_storage_refreshes_when_an_uninstall_ends(self):
        """The drive bars, the table and the cleanup list catch up with a
        finished uninstall while the Storage page is shown."""
        w = self.win
        asked = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: asked.append((args, cb))):
            w.go(w.STORAGE)
            QApplication.processEvents()
            asked.clear()
            job = nx.Job(['x', '--uninstall', 'alpha', '--yes'], "Uninstalling Alpha",
                         'alpha', 'task')
            job.state = 'done'
            w._job_done(job)
            QApplication.processEvents()
            lib = next(cb for a, cb in asked if a[0] == '--library')
            self.assertTrue(any(a[0] == '--cleanup-scan' for a, _cb in asked))
            disk = {'path': '/g', 'free': 9 << 30, 'total': 20 << 30, 'used': 11 << 30}
            lib({'games': [g for g in fake_games() if g['slug'] != 'alpha'],
                 'disks': [disk]}, '')
            QApplication.processEvents()
        rows = {w.storage.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
                for r in range(w.storage.table.rowCount())}
        self.assertNotIn('alpha', rows)
        self.assertEqual(w.storage.disks, [disk])
        w.go(w.HOME)

    BACKUPS = [{'name': '20261223-214000-auto', 'when': '2026-12-23T21:40:00', 'kind': 'auto',
                'files': 3, 'size': 3_400_000},
               {'name': '20251212-090500', 'when': '2025-12-12T09:05:00', 'kind': 'manual',
                'files': 3, 'size': 900}]

    def _backups(self, rows, err=''):
        """patch cli_json: what --save-backups answers."""
        def fake(args, cb, *_a, **_k):
            self.assertEqual(args[0], '--save-backups')
            cb(None if rows is None else {'slug': args[1], 'backups': rows}, err)
        return patch_gui('cli_json', fake)

    def test_restore_saves_lets_you_choose_the_backup(self):
        """w-293: several backups: a list first, then the question about that one."""
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)), \
                self._backups(self.BACKUPS):
            self.win.on_game_action('restore-saves', self.win.game('alpha'))
            sheet = self.win.sheet
            self.assertTrue(sheet.isVisible())
            rows = [b for b in sheet.findChildren(QPushButton) if b.objectName() == 'SheetRow'
                    and b.isVisibleTo(sheet)]
            self.assertEqual(len(rows), 2)
            self.assertIn("after playing", rows[0].text())
            self.assertIn("3.4 MB", rows[0].text())
            self.assertIn("2025 09:05", rows[1].text())
            rows[1].click()
            self.assertEqual(ran, [])
            self.assertFalse(sheet.isVisible())
            self.assertTrue(self.win.modal.isVisible())
            self.win.modal.primary.click()
        self.assertEqual(ran[0][0], ['--restore-saves', 'alpha', '--from', '20251212-090500'])

    def test_restore_saves_with_none_or_an_error_only_says_so(self):
        for rows, err, said in (([], '', "no save backup"), (None, 'boom', "boom")):
            with self._backups(rows, err):
                self.win.on_game_action('restore-saves', self.win.game('alpha'))
            self.assertFalse(self.win.modal.isVisible())
            self.assertIn(said, self.toasts[-1][0])

    def test_backup_when(self):
        now = datetime(2026, 12, 23, 22, 0)
        when = lambda iso: backup_when({'name': 'n', 'when': iso}, now)   # noqa: E731
        self.assertEqual(when('2026-12-23T21:40:00'), "today 21:40")
        self.assertEqual(when('2026-12-22T23:59:00'), "yesterday 23:59")
        self.assertTrue(when('2026-12-02T09:05:00').startswith("2 "))
        self.assertTrue(when('2025-12-02T09:05:00').endswith("2025 09:05"))
        self.assertEqual(when(None), 'n')

    def test_restore_saves_asks_first(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)), \
                self._backups(self.BACKUPS[:1]):
            self.win.on_game_action('restore-saves', self.win.game('alpha'))
            self.assertEqual(ran, [])
            modal = self.win.modal
            self.assertTrue(modal.isVisible())
            self.assertEqual(modal.primary.text(), "Restore saves")
            self.assertEqual(modal.btn_cancel.text(), "Cancel")
            modal.primary.click()
        self.assertFalse(self.win.modal.isVisible())
        self.assertEqual(ran[0][0], ['--restore-saves', 'alpha', '--from',
                                     '20261223-214000-auto'])

    # ---- w-194: Back up saves now, a game's Proton, Ctrl+K's uninstall ----
    def test_backup_saves_runs_the_cli(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('backup-saves', self.win.game('alpha'))
        self.assertEqual(ran, [(['--backup-saves', 'alpha'], "Backing up Alpha's saves",
                                'alpha', 'task', False)])
        ran.clear()
        self.win._playing = {'alpha'}
        self.win._mark_states()
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('backup-saves', self.win.game('alpha'))
        self.assertEqual(ran, [])
        self.assertIn("running", self.toasts[-1][0])

    def test_a_steam_game_backs_up_its_saves_through_the_cli(self):
        """w-248: a Steam library game's id goes to --backup-saves as it is."""
        ran = []
        g = {'slug': 'steam-1', 'display_name': 'Beta', 'source': 'steam', 'appid': 1,
             'installed': True}
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('backup-saves', g)
        self.assertEqual(ran, [(['--backup-saves', 'steam-1'], "Backing up Beta's saves",
                                'steam-1', 'task', False)])

    def test_set_proton_with_build_runs_cli(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('set-proton', self.win.game('alpha'), 'GE-Proton10-3')
        self.assertEqual(ran, [(['--proton', 'alpha', 'GE-Proton10-3'],
                                "Switching Alpha to GE-Proton10-3", 'alpha', 'task', False)])

    def test_set_proton_without_build_opens_picker(self):
        ran, asked = [], []

        def fake(args, cb, *a, **k):
            asked.append(args)
            cb({'protons': [{'name': 'GE-Proton10-3'}, {'name': 'Proton 9.0'}]}, None)
        with patch_gui('cli_json', fake), \
                mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('set-proton', self.win.game('alpha'))
            sheet = self.win.sheet
            self.assertTrue(sheet.isVisible())
            rows = {b.text(): b for b in sheet.findChildren(QPushButton)
                    if b.objectName() == 'SheetRow' and b.isVisibleTo(sheet)}
            self.assertEqual(list(rows), ['GE-Proton10-3', 'Proton 9.0'])
            rows['Proton 9.0'].click()
        self.assertEqual(asked, [['--list-protons', '--json']])
        self.assertEqual(ran[0][0], ['--proton', 'alpha', 'Proton 9.0'])

    def uninstall_modal(self, snaps=0, features=None):
        asked = []

        def fake(args, cb, *a, **k):
            asked.append(args)
            cb({'snapshots': [{}] * snaps}, None)
        game = dict(self.win.game('alpha'), owned_dir=True)
        with patch_gui('cli_json', fake), \
                mock.patch.object(self.win, 'game', lambda slug: game if slug == 'alpha' else None):
            self.win.on_game_action('uninstall', game, ASK)
        return asked

    @linux_features
    def test_palette_uninstall_asks_in_a_modal(self):
        from PyQt6.QtWidgets import QCheckBox
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            asked = self.uninstall_modal(snaps=2)
            m = self.win.modal
            self.assertTrue(m.isVisible())
            self.assertEqual(asked, [['--snapshots', 'alpha', '--json']])
            self.assertEqual(m.primary.text(), "Uninstall")
            self.assertTrue(m.btn_cancel.hasFocus() or m.focusWidget() is m.btn_cancel)
            boxes = {b.text(): b for b in m.findChildren(QCheckBox) if b.isVisibleTo(m)}
            self.assertEqual(list(boxes), ["Back up save-game files first, if any are found",
                                           "Also delete its 2 snapshots (they hold copies "
                                           "of its saves)"])
            self.assertTrue(boxes["Back up save-game files first, if any are found"].isChecked())
            boxes["Also delete its 2 snapshots (they hold copies of its saves)"].setChecked(True)
            m.primary.click()
        self.assertFalse(m.isVisible())
        from nexus.gui.win_actions import uninstall_argv
        self.assertEqual(ran, [(uninstall_argv('alpha', True, True), "Uninstalling Alpha",
                                'alpha', 'task', False)])

    def test_palette_uninstall_skips_running_game(self):
        self.win._playing = {'alpha'}
        self.win._mark_states()
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('uninstall', self.win.game('alpha'), ASK)
        self.assertFalse(self.win.modal.isVisible())
        self.assertEqual(ran, [])
        self.assertIn("running", self.toasts[-1][0])

    @linux_features
    def test_palette_uninstall_rechecks_gates_at_confirm(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.uninstall_modal()
            self.assertTrue(self.win.modal.isVisible())
            self.win._playing = {'alpha'}                  # it started meanwhile
            self.win._mark_states()
            self.win.modal.primary.click()
        self.assertEqual(ran, [])
        self.assertEqual(self.toasts[-1][0], "Alpha is running — close it first.")

    def test_palette_steam_uninstall_asks_first(self):
        ran = []
        beta = self.win.game('steam-1')
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('steam-uninstall', beta, ASK)
            m = self.win.modal
            self.assertTrue(m.isVisible())
            self.assertEqual(ran, [])
            self.assertEqual(m.title.text(), "Uninstall Beta through Steam?")
            self.assertEqual(m.primary.text(), "Uninstall in Steam")
            m.primary.click()
        self.assertEqual(ran[0][0], ['--open-url', 'steam://uninstall/1'])
        ran.clear()
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('steam-uninstall', beta, ASK)
            self.win._playing = {'steam-1'}
            self.win._mark_states()
            self.win.modal.primary.click()
        self.assertEqual(ran, [])
        self.assertEqual(self.toasts[-1][0], "Beta is running — close it first.")

    def test_palette_discard_incomplete_asks_first(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('discard-incomplete', self.win.game('alpha'), ASK)
            m = self.win.modal
            self.assertEqual(ran, [])
            self.assertEqual(m.primary.text(), "Discard unfinished install")
            m.primary.click()
        self.assertEqual(ran[0][0], ['--discard-incomplete', 'alpha'])

    def test_set_proton_default_sentinel_runs_default(self):
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            self.win.on_game_action('set-proton', self.win.game('alpha'), DEFAULT_PROTON)
        self.assertEqual(ran[0][:2], (['--proton', 'alpha', 'default'],
                                      "Switching Alpha to the default Proton"))

    def test_changed_files_offer_a_new_integrity_baseline(self):
        job = nx.Job(['nexus-cli', '--check-integrity', 'alpha'], "Checking", 'alpha')
        job.state = 'failed'
        job.log = ["  [!] 1 file(s) changed:\n",
                   "    nexus-cli --check-integrity alpha --rebaseline\n"]
        other = nx.Job(['nexus-cli', '--check-integrity', 'alpha'], "Checking", 'alpha')
        other.state = 'failed'
        other.log = ["'alpha' is not a managed game with a prefix\n"]
        with mock.patch.object(self.win, 'reload_library', lambda: None):
            self.win._job_done(other)                 # another failure: the plain toast
            self.assertEqual(self.toasts[-1][2][0], "Show log")
            self.win._job_done(job)
        text, kind, (label, review) = self.toasts[-1]
        self.assertEqual((kind, label), ('warn', "Review"))
        self.assertIn("files changed", text)
        ran = []
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)):
            review()
            sheet = self.win.sheet
            self.assertTrue(sheet.isVisible())
            rows = {b.text(): b for b in sheet.findChildren(QPushButton)}
            self.assertEqual(list(rows), ["Show the changed files",
                                          "Accept them as the new baseline",
                                          "Keep the old baseline"])
            rows["Accept them as the new baseline"].click()
        self.assertFalse(sheet.isVisible())
        self.assertEqual(ran[0][0], ['--check-integrity', 'alpha', '--rebaseline'])

    def test_launch_that_never_shows_up_is_cleared(self):
        # Long ago. Not 0.0: monotonic() counts from boot, and on a freshly
        # started CI runner that can be less than LAUNCH_WAIT.
        self.win._launching['alpha'] = time.monotonic() - self.win.LAUNCH_WAIT - 1
        self.win._mark_states()
        self.assertEqual(nx.play_label(self.win.game('alpha')), "Starting…")
        self.win._poll_running()
        self.assertNotIn('alpha', self.win._launching)
        self.assertEqual(nx.play_label(self.win.game('alpha')), "Play")
        self.assertIn("doesn't seem to have started", self.toasts[-1][0])

    def test_base_jobs_route_only_when_settings_sent_them(self):
        """w-186 review 2: the game page's own --base-edit keeps its toast;
        the Settings page's saves go back to it, quietly."""
        from nexus import features as _f
        if not _f.has('launch_profiles'):
            self.skipTest('base launch profile is Linux only')
        st = self.win.settings
        st.base_page.set_data({'profile': {'env': [], 'wrappers': [], 'args': []},
                               'tiles': [], 'counts': {'follow': 2}, 'this_pc': {}})
        theirs = nx.Job([*nx.CLI, '--base-edit', '--try-env', 'A=1'], "Adding A", None)
        theirs.state = 'done'
        with mock.patch.object(self.win, 'reload_library', lambda: None), \
                mock.patch.object(st.base_page, 'job_done') as routed:
            self.win._job_done(theirs)
        self.assertFalse(routed.called)
        self.assertIn("done", self.toasts[-1][0])
        st.base_page.new_games.setChecked(not st.base_page.new_games.isChecked())
        args = list(st.base_page._owned[-1][0])
        mine = nx.Job([*nx.CLI, *args], "New games", None)
        mine.state = 'done'
        n = len(self.toasts)
        with mock.patch.object(self.win, 'reload_library', lambda: None), \
                mock.patch.object(st.base_page, 'job_done') as routed:
            self.win._job_done(mine)
        routed.assert_called_once()
        self.assertEqual(len(self.toasts), n)
        st.base_page._owned.clear()

    def test_quit_saves_a_pending_base_edit_first(self):
        """w-186 review 7: a real quit flushes the debounced base save and
        waits for it, instead of losing it."""
        from nexus import features as _f
        if not _f.has('launch_profiles'):
            self.skipTest('base launch profile is Linux only')
        from PyQt6.QtGui import QCloseEvent
        page = self.win.settings.base_page
        from nexus import launchtiles
        pc = {'tools': {'mangohud': True}}
        prof = {'env': [], 'wrappers': [], 'args': []}
        page.set_data({'profile': prof, 'counts': {}, 'this_pc': pc,
                       'tiles': launchtiles.tiles(pc, None, prof, None, 'base')})
        page.panel.set_tile('mangohud', True)
        self.assertTrue(page._save_timer.isActive())
        ran = []
        ev = QCloseEvent()
        with mock.patch.object(self.win, 'run', lambda *a, **k: ran.append(a)), \
                mock.patch.object(self.win, '_ask_tray_first_close', lambda: False):
            self.win.closeEvent(ev)
        self.assertFalse(ev.isAccepted())
        self.assertEqual(ran[0][0], ['--base-perf', 'mangohud=on'])
        self.assertTrue(self.win._close_when_idle)
        self.win._close_when_idle = False
        page._owned.clear()
        page._inflight.clear()

    def test_open_jobs_dont_claim_a_launch(self):
        job = nx.Job(['x'], "Opening Beta in Steam", 'steam-1', 'open')
        job.state = 'done'
        self.win._job_done(job)
        self.assertEqual(self.toasts, [])

    def test_rebuilt_shelves_keep_the_focused_game(self):
        w = self.win
        w.prefs.dashboard = nx.dash_kind_defaults()          # shelves that are rebuilt
        w.dashboard.refresh()
        w.go(w.HOME)
        w.activateWindow()
        QApplication.processEvents()
        tiles = [t for t in w.homeview.findChildren(nx.GameTile)
                 if not t.isHidden() and not t.pending]
        self.assertTrue(tiles)
        tile = tiles[-1]
        slug = tile.game['slug']
        tile.setFocus()
        QApplication.processEvents()
        w._home_sig = None                                # force a full rebuild
        w._refresh_home()
        for _ in range(3):
            QApplication.processEvents()
        f = QApplication.focusWidget()
        self.assertIsInstance(f, nx.GameTile)
        self.assertIsNot(f, tile)                         # a new tile…
        self.assertEqual(f.game['slug'], slug)            # …for the same game

    def test_leaving_theatre_leaves_no_focus_move_behind(self):
        """Leaving Theatre focuses the default target within the pass under
        NEXUS_NO_MOTION. A wall-clock 80 ms there fired in whichever test ran
        next and moved its focus to Home's Play (CI, 0.5.2)."""
        w = self.win
        w.go(w.HOME)
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        w.set_theatre(False)
        QApplication.processEvents()
        tile = [t for t in w.homeview.findChildren(nx.GameTile)
                if not t.isHidden() and not t.pending][-1]
        tile.setFocus()
        end = time.monotonic() + 0.2
        while time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        self.assertIs(QApplication.focusWidget(), tile)

    def test_library_waits_while_off_screen(self):
        w = self.win
        w.go(w.HOME)
        w.apply_filter()
        self.assertTrue(w._filter_dirty)
        w.go(w.LIBRARY)
        self.assertFalse(w._filter_dirty)
        w.go(w.HOME)

    def test_queue_reorder_config(self):
        from nexus.gui.common import CONFIG_PATH
        old = CONFIG_PATH.read_text() if CONFIG_PATH.exists() else None
        self.addCleanup(lambda: CONFIG_PATH.write_text(old) if old is not None
                        else CONFIG_PATH.unlink(missing_ok=True))
        w = self.win
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        for text, want in (("", True), ("[torrent]\nclient = 'transmission'\n", True),
                           ("[downloads]\nqueue_reorder = true\n", True),
                           ("[downloads]\nqueue_reorder = false\n", False),
                           ("[downloads]\nqueue_reorder = 'no'\n", True),
                           ("downloads = 3\n", True)):
            CONFIG_PATH.write_text(text)
            with self.subTest(text=text):
                self.assertIs(nx.load_config()['queue_reorder'], want)
                w.config = nx.load_config()
                w._apply_downloads_config()
                self.assertIs(w.downloads.reorder, want)
        # A config read without the key (an old saved one) means on.
        w.config = {k: v for k, v in nx.load_config().items() if k != 'queue_reorder'}
        w._apply_downloads_config()
        self.assertTrue(w.downloads.reorder)

    def test_queue_move_goes_to_the_cli_then_polls(self):
        w = self.win
        sent, polls = [], []
        set_gui('cli_json', lambda args, done, *a, **k: sent.append((args, done)))
        self.addCleanup(set_gui, 'cli_json', lambda *a, **k: None)
        w._poll_torrents = lambda *a, **k: polls.append(1)
        self.addCleanup(lambda: w.__dict__.pop('_poll_torrents', None))
        h = 'a' * 40
        w.downloads.queue_move.emit('top', h)
        args, done = sent[-1]
        self.assertEqual(args, ['--torrent-queue', 'top', h, '--json'])
        done({'ok': True}, None)
        self.assertEqual(polls, [1])
        self.assertEqual(self.toasts, [])
        done({'error': {'kind': 'torrent', 'message': 'queueing is off in your client'}}, None)
        self.assertIn('queueing is off', self.toasts[-1][0])
        self.assertEqual(len(polls), 2)

    def test_back_and_forward(self):
        w = self.win
        w.go(w.HOME)
        w.go(w.LIBRARY)
        w.go(w.SETTINGS)
        self.assertTrue(w.go_back())
        self.assertEqual(w.current(), w.LIBRARY)
        self.assertTrue(w.go_forward())
        self.assertEqual(w.current(), w.SETTINGS)
        w._escape()                                       # a side page: back, not Home
        self.assertEqual(w.current(), w.LIBRARY)
        w.go(w.HOME)

    def test_settings_save_as_you_go(self):
        from nexus.gui.common import CONFIG_PATH
        old = CONFIG_PATH.read_text() if CONFIG_PATH.exists() else None
        self.addCleanup(lambda: CONFIG_PATH.write_text(old) if old is not None
                        else CONFIG_PATH.unlink(missing_ok=True))
        w = self.win
        st = w.settings
        w.go(w.SETTINGS)
        st.scan_more.setText("~/Elsewhere")
        self.assertTrue(st.dirty)                         # typed, not left yet
        w.go(w.HOME)                                      # leaving saves it
        self.assertFalse(st.dirty)
        self.assertEqual(nx.load_config()['scan_dirs'], ['~/Elsewhere'])
        w.go(w.SETTINGS)
        st.tor_client.setCurrentIndex(st.tor_client.findData('transmission'))
        st._sync_torrent_rows()                           # its rows show with a client
        st.tor_ratio.setText("lots")                      # can't be saved
        st.tor_ratio.editingFinished.emit()
        self.assertIn("A number", st.row_of[st.tor_ratio].error.text())
        st.steam.setChecked(False)                        # the rest still saves
        self.assertFalse(nx.load_config()['steam'])
        w.go(w.HOME)
        self.assertIn("Not saved", self.toasts[-1][0])
        self.assertIsNone(nx.load_config().get('torrent_seed_ratio'))
        fix = dict(self.toasts[-1][2])["Fix it"]
        fix()                                             # lands on the row, Advanced open
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertEqual(st.current_category(), 'installing')
        self.assertTrue(st.categories['installing'].adv.is_open)
        self.assertEqual(st.tor_ratio.text(), "lots")     # still there to fix
        st.load()                                         # Discard
        self.assertFalse(st.dirty)
        self.assertEqual(st.tor_ratio.text(), "")
        w.go(w.HOME)

    def test_settings_search_and_sections(self):
        w = self.win
        st = w.settings
        w._open_settings('library')
        st.categories['installing'].adv.set_open(False)
        st.search.setText("seeding")
        shown = [k for k, cat in st.categories.items() if not cat.isHidden()]
        self.assertEqual(shown, ['installing'])
        self.assertFalse(st.row_of[st.tor_client].isHidden())   # what turns it on
        self.assertFalse(st.nav_btns['installing'].isHidden())
        self.assertTrue(st.nav_btns['look'].isHidden())
        self.assertTrue(st.nav_btns['overview'].isHidden())
        self.assertTrue(st.overview.isHidden())
        st.search.setText("also look")                    # a match in Advanced opens it
        self.assertTrue(st.categories['installing'].adv.is_open)
        st.search.setText("zzz no such setting")
        self.assertFalse(st.no_match.isHidden())
        st.search.clear()
        self.assertFalse(st.categories['installing'].adv.is_open)   # as it was
        self.assertEqual([k for k, cat in st.categories.items() if not cat.isHidden()],
                         ['library'])
        self.assertTrue(st.nav_btns['library'].isChecked())
        w._open_settings('alerts')                        # Deals / Downloads link in
        self.assertEqual(st.current_category(), 'alerts')
        w._open_settings('torrent')                       # an old section key
        self.assertEqual(st.current_category(), 'installing')
        w.go(w.HOME)

    def test_torrent_fields_only_with_a_client(self):
        st = self.win.settings
        st.tor_client.setCurrentIndex(st.tor_client.findData(None))
        st._sync_torrent_rows()
        self.assertFalse(any(r.available for r in st.tor_rows))
        st.tor_client.setCurrentIndex(st.tor_client.findData('transmission'))
        st._sync_torrent_rows()
        self.assertTrue(all(r.available for r in st.tor_rows))

    def test_controls_reach_theatre_and_hints(self):
        w = self.win
        w._apply_controls({'pad_a': 'play', 'double_click': 'details'})
        self.assertTrue(w.theatre.a_plays)
        self.assertFalse(w.theatre.double_plays)
        acts = []
        with mock.patch.object(w, 'on_game_action', lambda a, g: acts.append(a)):
            w._tile_activated(w.game('alpha'))
            w._tile_double(w.game('alpha'))
        self.assertEqual(acts, ['launch'])                # A plays, double click opens
        w._apply_controls({'pad_a': 'details', 'double_click': 'play'})
        # Theatre's hints follow where you are: the stage, the drawer, the
        # reader, a trailer, Home's spotlight.
        w.set_theatre(True)
        th = w.theatre
        try:
            def shown():
                w._update_hints()
                return [text for _b, text in w.hints._shown[1]]
            w.activateWindow()
            QApplication.processEvents()
            th.hero.btn.setFocus()
            self.assertEqual(shown(), ['Play', 'Options', 'Your games', 'Search',
                                       'Tabs', 'Quick menu'])
            th.open_game(w.game('steam-1'))
            d = th.details
            d.set_info(news=[{'appid': 1, 'title': 'Patch', 'summary': 'Fixes'}])
            d.btn_play.setFocus()
            self.assertEqual(shown(), ['Play', 'Options', 'More about this game', 'Back',
                                       'Quick menu'])
            d.cycle_section(1)
            self.assertEqual(shown(), ['Select', 'Section', 'Play', 'Back to game'])
            d.band_play.setFocus()
            self.assertEqual(shown(), ['Play', 'Section', 'More', 'Back to game'])
            d.drawer.show_section('news')
            row = d.drawer.sections['news'].findChild(nx.TheatreRow)
            row.setFocus()
            self.assertEqual(shown()[0], 'Read')
            d._open_row(row)
            self.assertEqual(shown(), ['Scroll', 'Section', 'Close'])
            th.trailer.show()
            self.assertEqual(shown(), ['Close'])
            th.trailer.hide()
            # The quick menu: its list, then its question.
            w.toggle_quick()
            self.assertEqual(shown(), ['Select', 'Close', 'Close'])
            with mock.patch.object(w, '_quit_reasons', return_value=["busy"]):
                w.quick.buttons['quit'].click()
            self.assertEqual(shown(), ['Select', 'Cancel'])
            w._escape()
            self.assertEqual(shown(), ['Select', 'Close', 'Close'])
        finally:
            w.set_theatre(False)

    def test_guide_and_start_buttons(self):
        """The pad's Guide and Start reach the window as 'quick' and 'start';
        the window decides what they do (Theatre: the quick menu)."""
        from nexus.gui.input import ControllerInput
        ctrl = ControllerInput(self.win)            # not the window's: nothing acts on it
        got = []
        ctrl.action.connect(got.append)
        for name in ('guide', 'start', 'y'):
            ctrl._button(name)
        self.assertEqual(got, ['quick', 'start', 'search'])
        ctrl.deleteLater()

    def test_guide_acts_on_release_after_a_short_press(self):
        """w-74: Guide acts when let go, only after a press under GUIDE_HOLD;
        a pad that goes away during a long hold (or just after) was turned
        off, so `turned_off` comes before `disconnected`. Other buttons still
        act on press."""
        from nexus.gui.input import ControllerInput
        ctrl = ControllerInput(self.win)            # not the window's: nothing acts on it
        got, off, gone = [], [], []
        ctrl.action.connect(got.append)
        ctrl.turned_off.connect(off.append)
        ctrl.disconnected.connect(gone.append)
        clock = [1000.0]

        def feed(*events, at=0.0):
            clock[0] += at
            with mock.patch.object(ctrl.pads, 'poll', return_value=list(events)), \
                    mock.patch('nexus.gui.input.time.monotonic', lambda: clock[0]), \
                    mock.patch.object(self.win, 'isActiveWindow', return_value=True):
                ctrl._tick()
        feed(('button', 'guide', True))
        self.assertEqual(got, [])                               # not on press
        feed(('button', 'guide', False), at=0.3)
        self.assertEqual(got, ['quick'])                        # a short press: on release
        feed(('button', 'guide', True))
        feed(('button', 'guide', False), at=ctrl.GUIDE_HOLD + 0.5)
        self.assertEqual(got, ['quick'])                        # a long hold: nothing
        feed(('button', 'guide', False), at=0.1)                # a release with no press
        self.assertEqual(got, ['quick'])
        feed(('button', 'start', True), ('button', 'y', True))
        self.assertEqual(got, ['quick', 'start', 'search'])     # the rest act on press
        # Held until the pad went (a DualSense turns off after ~10 s).
        feed(('button', 'guide', True), at=5)
        feed(('removed', 'DualSense'), at=9)
        self.assertEqual((off, gone), (['DualSense'], ['DualSense']))
        # The pad sent the release first, then went.
        feed(('button', 'guide', True), at=5)
        feed(('button', 'guide', False), at=9)
        feed(('removed', 'DualSense'), at=0.5)
        self.assertEqual(off, ['DualSense'] * 2)
        # A pad unplugged after a short press, or long after a hold: not turned off.
        feed(('removed', 'DualSense'), at=ctrl.GUIDE_AFTER + 1)
        feed(('button', 'guide', True))
        feed(('removed', 'Xbox'), at=0.2)
        self.assertEqual(off, ['DualSense'] * 2)
        self.assertEqual(gone, ['DualSense'] * 3 + ['Xbox'])
        self.assertIsNone(ctrl.guide_at)                        # the removal forgot the press
        self.assertEqual(got, ['quick', 'start', 'search'])
        ctrl.deleteLater()

    def test_connected_signal_carries_hotplug(self):
        """A pad's ADDED reaches the window with its GUID and whether it was
        really plugged in (w-64: only that may bring Theatre)."""
        from nexus.gui.input import ControllerInput
        ctrl = ControllerInput(self.win)            # not the window's: nothing acts on it
        got, gone = [], []
        ctrl.connected.connect(lambda *a: got.append(a))
        ctrl.disconnected.connect(gone.append)
        events = [('added', 'DualSense', 'ps', 'abc', True), ('added', 'Xbox', 'xbox', '', False),
                  ('removed', 'Xbox')]
        with mock.patch.object(ctrl.pads, 'poll', return_value=events):
            ctrl._tick()
        self.assertEqual(got, [('DualSense', 'ps', 'abc', True), ('Xbox', 'xbox', '', False)])
        self.assertEqual(gone, ['Xbox'])
        ctrl.deleteLater()

    def test_install_cancel_asks_first(self):
        job = nx.Job(['x'], "Installing T", 't', 'install', 'T')
        job.state = 'running'
        card = nx.ActivityCard(job)
        self.win.activity.list.insertWidget(0, card)      # inside the window
        cancelled = []
        with mock.patch.object(job, 'cancel', lambda: cancelled.append(1)):
            card.btn_cancel.click()
            self.assertEqual(cancelled, [])
            self.assertTrue(self.win.modal.isVisible())
            self.assertEqual(self.win.modal.primary.text(), "Stop install")
            self.win.modal.primary.click()
        self.assertEqual(cancelled, [1])
        card.deleteLater()

    def test_elevated_installer_greys_out_stop(self):
        job = nx.Job(['x'], "Installing T", 't', 'install', 'T')
        job.state = 'running'
        card = nx.ActivityCard(job)
        job._emit_text("[2/3] Running setup.exe as administrator...\n")
        self.assertTrue(job.elevated)
        card.refresh()
        self.assertFalse(card.btn_cancel.isEnabled())
        self.assertIn("close it from its own window", card.btn_cancel.toolTip())
        job.cancel()                                  # Quit's cancel waits instead
        self.assertEqual(job.state, 'running')
        job._emit_text("[3/3] Searching for the game executable...\n")
        card.refresh()
        self.assertTrue(card.btn_cancel.isEnabled())
        card.deleteLater()

    def test_cancel_sets_the_jobs_event_when_it_has_one(self):
        class Event:
            def __init__(self, ok):
                self.ok, self.sets, self.closed = ok, 0, False

            def set(self):
                self.sets += 1
                return self.ok

            def close(self):
                self.closed = True
        job = nx.Job(['x'], "Task", 't', 'task')
        ev = Event(True)
        job.state, job.proc, job._cancel_event = 'running', QProcess(), ev
        with mock.patch.object(QProcess, 'terminate') as term:
            job.cancel()                              # Windows: the CLI watches it
        self.assertEqual(ev.sets, 1)
        term.assert_not_called()
        self.assertEqual(job.state, 'cancelling')
        job._finished(130, None)
        self.assertEqual(job.state, 'cancelled')
        self.assertTrue(ev.closed)
        self.assertIsNone(job._cancel_event)
        job2 = nx.Job(['x'], "Task", 't', 'task')
        job2.state, job2.proc = 'running', QProcess()     # Linux: no event
        with mock.patch.object(QProcess, 'terminate') as term:
            job2.cancel()                             # SIGTERM as before
        term.assert_called_once()
        job3 = nx.Job(['x'], "Task", 't', 'task')
        job3.state, job3.proc, job3._cancel_event = 'running', QProcess(), Event(False)
        with mock.patch.object(QProcess, 'terminate') as term:
            job3.cancel()                             # couldn't set it: terminate()
        term.assert_called_once()

    def test_a_job_hands_its_event_to_the_cli(self):
        import sys
        from nexus.gui import jobs

        class Event:
            name, closed = 'Local\\nexus-cancel-test', False

            def close(self):
                self.closed = True
        ev = Event()
        code = "import os; print('event=' + str(os.environ.get('NEXUS_CANCEL_EVENT')))"
        job = nx.Job([sys.executable, '-c', code], "Task", None, 'tool')
        with mock.patch.object(jobs.platform, 'cancel_event', return_value=ev):
            job.start()
        self.assertTrue(job.proc.waitForFinished(30000))
        self.assertEqual(job.state, 'done', job.log)
        self.assertIn('event=Local\\nexus-cancel-test', ''.join(job.log))
        self.assertTrue(ev.closed)
        job2 = nx.Job([sys.executable, '-c', code], "Task", None, 'tool')
        with mock.patch.object(jobs.platform, 'cancel_event', return_value=None):
            job2.start()                              # Linux: the environment as before
        self.assertTrue(job2.proc.waitForFinished(30000))
        self.assertIn('event=None', ''.join(job2.log))

    def test_search_matches_words_not_punctuation(self):
        games = fake_games()
        games[0]['display_name'] = "The Witcher® 3: Wild Hunt"
        self.win._on_library({'games': games, 'disks': []}, '')
        self.win.go(self.win.LIBRARY)
        self.win.search.setText("witcher 3")
        self.win.apply_filter()
        shown = self.win._shown_view()
        self.assertEqual(set(shown.tiles), {'alpha'})
        self.win.search.clear()
        self.win.apply_filter()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Settings(unittest.TestCase):
    """Settings → System → Privacy (w-102)."""

    def page(self, cfg: dict):
        from nexus.gui.config import load_config
        base = {**load_config(), **cfg}
        saved, answers = [], []
        stack = [mock.patch.dict('os.environ', {'DO_NOT_TRACK': '', 'NEXUS_NO_STATS': ''}),
                 patch_gui('save_config', lambda u: (saved.append(u), base.update(
                     {('stats_count' if k == ('stats', 'count') else
                       'report_relay' if k == ('report', 'relay') else
                       'import_steam_log' if k == ('history', 'import_steam_log') else
                       'ledger' if k == ('history', 'ledger') else
                       'auto_save_backup' if k == ('saves', 'auto_backup') else
                       f'send_playtime_{k[0]}' if k[1] == 'send_playtime' else '_'): v
                      for k, v in u.items()}))),
                 patch_gui('load_config', lambda: dict(base)),
                 patch_gui('cli_json', lambda args, cb, *a, **k: answers.append(args))]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        page.load()
        return page, saved, answers

    def test_privacy_unset_survives_save(self):
        page, saved, _ = self.page({'stats_count': None})
        self.assertFalse(page.stats_count.isChecked())
        page.news.toggle()                       # any other save
        page.commit()
        self.assertTrue(saved)
        self.assertFalse(any(('stats', 'count') in u for u in saved), saved)
        page.load()                              # a reload doesn't count as an answer
        page.steam.toggle()
        self.assertFalse(any(('stats', 'count') in u for u in saved), saved)
        page.stats_count.toggle()                # the user's own flip does
        self.assertIs(saved[-1][('stats', 'count')], True)
        page.stats_count.toggle()
        self.assertIs(saved[-1][('stats', 'count')], False)

    def test_answered_stays_and_relay_off_says_why(self):
        page, saved, answers = self.page({'stats_count': True})
        self.assertTrue(page.stats_count.isChecked())
        self.assertTrue(page.stats_row.note.isHidden())
        page.report_relay.toggle()
        self.assertEqual(saved[-1], {('report', 'relay'): False})
        self.assertIn("Send reports anonymously", page.stats_row.note.text())
        page.stats_preview.button.click()
        self.assertEqual(answers[-1], ['--stats-preview', '--json'])
        page._stats_previewed({'state': 'blocked', 'blocked': 'relay', 'url': None,
                               'payload': {'schema': 1, 'lang': 'de'}}, '')
        self.assertIn('"lang": "de"', page.stats_preview.text())
        self.assertIn("stopped by Send reports anonymously", page.stats_preview.text())
        page.stats_sent.button.click()
        self.assertEqual(answers[-1], ['--stats-sent', '--json'])
        page._stats_sent_loaded({'sent': [{'at': '2026-11-09T10:00:00Z', 'answer': {
            'status': 'counted'}, 'payload': {'schema': 1}}]}, '')
        self.assertIn("2026-11-09 10:00:00  counted", page.stats_sent.text())
        page._stats_sent_loaded({'sent': []}, '')
        self.assertEqual(page.stats_sent.text(), "Nothing sent yet.")

    @linux_features
    def test_steam_log_switch_saves_and_is_hidden_on_windows(self):
        from nexus import features
        page, saved, _ = self.page({'import_steam_log': True})
        self.assertTrue(page.steam_log.isChecked())
        forgot = []
        with mock.patch('nexus.gui.settings_system.cli_cache_forget', lambda args: forgot.append(list(args))):
            page.steam_log.toggle()                       # nothing else wired it: must save by itself
        self.assertEqual(saved[-1], {('history', 'import_steam_log'): False})
        self.assertIn(['--history', '--json'], forgot)
        self.assertIn(['--insights', '--json'], forgot)
        page.load()
        self.assertFalse(page.steam_log.isChecked())      # read back from the config
        page.steam_log.toggle()
        self.assertEqual(saved[-1], {('history', 'import_steam_log'): True})
        with mock.patch.object(features, 'FEATURES', features.ALL - {'steam_log'}):
            win_page, win_saved, _ = self.page({'import_steam_log': True})
            self.assertFalse(hasattr(win_page, 'steam_log'))
            win_page.news.toggle()
            self.assertFalse(any(('history', 'import_steam_log') in u for u in win_saved))

    def test_auto_save_backup_switch_saves(self):
        """w-247: Playing › Saves, on unless switched off."""
        page, saved, _ = self.page({})
        self.assertTrue(page.auto_saves.isChecked())
        self.assertTrue(page.rows['playing.auto_save_backup'].available)
        page.auto_saves.toggle()
        self.assertEqual(saved[-1], {('saves', 'auto_backup'): False})
        page.load()
        self.assertFalse(page.auto_saves.isChecked())

    def test_store_playtime_switches_save(self):
        """w-261: Accounts › Play time for the stores, off until switched on."""
        page, saved, _ = self.page({})
        self.assertFalse(page.epic_time.isChecked() or page.gog_time.isChecked())
        page.gog_time.toggle()
        self.assertEqual(saved[-1], {('gog', 'send_playtime'): True})
        page.epic_time.toggle()
        self.assertEqual(saved[-1], {('epic', 'send_playtime'): True})
        page.load()
        self.assertTrue(page.epic_time.isChecked() and page.gog_time.isChecked())

    def test_ledger_switch_saves(self):
        """w-151: on both editions; nothing else wires it, so it must save by itself."""
        from nexus import features
        for feats in (features.ALL, features.ALL - {'steam_log'}):
            with mock.patch.object(features, 'FEATURES', feats):
                page, saved, _ = self.page({'ledger': True})
                self.assertTrue(page.ledger.isChecked())
                forgot = []
                with mock.patch('nexus.gui.settings_system.cli_cache_forget',
                                lambda args: forgot.append(list(args))):
                    page.ledger.toggle()
                self.assertEqual(saved[-1], {('history', 'ledger'): False})
                self.assertIn(['--history', '--json'], forgot)
                self.assertIn(['--insights', '--json'], forgot)
                page.load()
                self.assertFalse(page.ledger.isChecked())     # read back from the config
                page.ledger.toggle()
                self.assertEqual(saved[-1], {('history', 'ledger'): True})


@unittest.skipIf(nx is None, "PyQt6 not available")
class Storage(unittest.TestCase):
    def test_delete_forever_deletes_what_was_confirmed(self):
        page = nx.StoragePage()
        sent = []
        page.request.connect(lambda args, *_: sent.append(args))
        a = {'id': 'a', 'size': 10}
        b = {'id': 'b', 'size': 20}
        sel = [a]
        with mock.patch.object(page, '_selected', lambda: list(sel)):
            page._ask_forever()
            sel.append(b)                                 # ticked after the question
            page._clean(True)
        self.assertEqual(sent[0][:2], ['--cleanup', 'a'])
        self.assertNotIn('b', sent[0])
        page.deleteLater()

    # w-48: Uninstall from the "Games by size" table.
    GAMES = [{'slug': 'a', 'display_name': 'A', 'source': 'nexus', 'disk_bytes': 9 << 30,
              'owned_dir': True},
             {'slug': 'b', 'display_name': 'B', 'source': 'nexus', 'disk_bytes': 5 << 30},
             {'slug': 'run', 'display_name': 'Run', 'source': 'nexus', 'disk_bytes': 3 << 30,
              'playing': True},
             {'slug': 's', 'display_name': 'S', 'source': 'steam', 'appid': 7,
              'disk_bytes': 2 << 30},
             {'slug': 'h', 'display_name': 'H', 'source': 'heroic', 'disk_bytes': 1 << 30}]

    def page(self, snaps=None):
        asked = []

        def fake(args, cb, *a, **k):
            asked.append(args)
            cb({'snapshots': [{}] * (snaps or {}).get(args[1], 0)}, None)
        p = patch_gui('cli_json', fake)
        p.start()
        self.addCleanup(p.stop)
        page = nx.StoragePage()
        self.addCleanup(page.deleteLater)
        page.set_library([dict(g) for g in self.GAMES], [])
        page.resize(900, 900)
        page.show()
        self.sent, self.acts, self.asked = [], [], asked
        page.uninstall.connect(lambda *a: self.sent.append(a))
        page.game_action.connect(lambda *a: self.acts.append(a))
        page.request.connect(lambda *a: self.fail(f"ran a job without asking: {a}"))
        return page

    def idle_page(self):
        page = self.page()
        games = [dict(g) for g in self.GAMES]
        games[0]['last_played'] = '2026-11-01T10:00:00'          # a: recent
        games[1]['last_played'] = '2020-01-01T10:00:00'          # b: idle over a year
        games[3]['last_played'] = '2021-05-01T10:00:00'          # s: idle over a year
        games[4]['installed'] = False
        games[4]['last_played'] = '2019-01-01T10:00:00'          # h: not installed, not counted
        page.set_library(games, [])
        self.idle_games = games
        order = lambda: [page.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
                         for r in range(page.table.rowCount())]
        return page, order

    def test_sort_by_idle_lists_the_counted_games_first(self):
        page, order = self.idle_page()
        self.assertEqual(order()[0], 'a')                     # the default: biggest first
        page.sort_by('idle')       # idle over a year, longest first; never played; the rest
        self.assertEqual(order()[:2], ['b', 's'])
        self.assertEqual(order()[2], 'run')                   # never played comes after them
        self.assertEqual(order()[-1], 'a')
        page.set_library([dict(g) for g in self.idle_games], [])   # a reload keeps it for now
        self.assertEqual(order()[:2], ['b', 's'])

    def test_the_idle_sort_is_one_shot(self):
        page, order = self.idle_page()
        page.sort_by('idle')
        page.table.horizontalHeader().sectionClicked.emit(3)  # a header click ends it
        page.set_library([dict(g) for g in self.idle_games], [])
        self.assertEqual(order()[0], 'a')                     # size order again
        page.sort_by('idle')
        page.hide()
        page.show()                                           # leaving the page ends it too
        page.set_library([dict(g) for g in self.idle_games], [])
        self.assertEqual(order()[0], 'a')

    def select(self, page, *slugs):
        from PyQt6.QtCore import QItemSelectionModel
        page.table.clearSelection()
        for r in range(page.table.rowCount()):
            if page.table.item(r, 0).data(Qt.ItemDataRole.UserRole) in slugs:
                page.table.selectionModel().select(
                    page.table.model().index(r, 0),
                    QItemSelectionModel.SelectionFlag.Select
                    | QItemSelectionModel.SelectionFlag.Rows)

    @linux_features
    def test_uninstall_asks_inline_with_the_game_pages_choices(self):
        page = self.page(snaps={'a': 2})
        tops = set(QApplication.topLevelWidgets())
        self.assertFalse(page.btn_uninstall.isEnabled())       # nothing selected
        self.select(page, 'a')
        self.assertTrue(page.btn_uninstall.isEnabled())
        self.assertEqual([t for t, _f, _on in page._menu_entries()],
                         ["Open game page", "Uninstall…"])
        page.btn_uninstall.click()
        self.assertTrue(page.un_bar.isVisible())               # inline, no window
        self.assertEqual(set(QApplication.topLevelWidgets()), tops)
        self.assertIn("Uninstall A?", page.un_text.text())
        self.assertTrue(page.un_backup.isVisible() and page.un_backup.isChecked())
        self.assertEqual(self.asked, [['--snapshots', 'a', '--json']])
        self.assertTrue(page.un_snaps.isVisible())
        self.assertFalse(page.un_snaps.isChecked())            # kept unless ticked
        self.assertEqual(self.sent, [])
        page.un_snaps.setChecked(True)
        page.un_go.click()
        self.assertEqual(self.sent, [(['a'], True, True)])
        self.assertFalse(page.un_bar.isVisible())

    @linux_features
    def test_uninstall_several_leaves_out_what_it_cant(self):
        page = self.page()
        self.select(page, 'a', 'b', 'run', 's', 'h')
        self.assertEqual(page.btn_uninstall.text(), "Uninstall 2 games…")
        page.ask_uninstall()
        self.assertFalse(page.un_snaps.isVisible())            # none to delete
        skip = page.un_skip.text()
        for why in ("Run is running", "S: one at a time", "uninstall it in Heroic"):
            self.assertIn(why, skip)
        page.un_backup.setChecked(False)
        page.un_go.click()
        self.assertEqual(self.sent, [(['a', 'b'], False, False)])

    @linux_features
    def test_running_game_alone_cant_be_asked(self):
        page = self.page()
        self.select(page, 'run')
        self.assertFalse(page.btn_uninstall.isEnabled())
        self.assertIn("running", page.btn_uninstall.toolTip())
        page.ask_uninstall()
        self.assertFalse(page.un_bar.isVisible())

    @linux_features
    def test_steam_game_goes_to_steam(self):
        page = self.page()
        self.select(page, 's')
        self.assertEqual(page.btn_uninstall.text(), "Uninstall in Steam…")
        page.btn_uninstall.click()
        self.assertEqual(self.acts, [('steam-uninstall', 's')])
        self.assertFalse(page.un_bar.isVisible())

    @linux_features
    def test_question_follows_the_selection_and_survives_a_reload(self):
        page = self.page()
        self.select(page, 'a', 'b')
        page.ask_uninstall()
        page.set_library([dict(g) for g in self.GAMES], [])    # a job finished elsewhere
        self.assertTrue(page.un_bar.isVisible())
        self.assertEqual(set(page.selected_slugs()), {'a', 'b'})
        self.select(page, 'a')                                 # asked about two
        self.assertFalse(page.un_bar.isVisible())
        page.ask_uninstall()
        page.set_library([dict(g) for g in self.GAMES if g['slug'] != 'a'], [])
        self.assertFalse(page.un_bar.isVisible())              # it's gone


@unittest.skipIf(nx is None, "PyQt6 not available")
class CliQuery(unittest.TestCase):
    """w-201: a secret (GOG's sign-in code) goes to the CLI on stdin, never
    on its command line, and an answer to such a call is never remembered."""

    def test_stdin_reaches_cli_not_argv(self):
        import sys
        from nexus.gui import jobs

        def wait(cond):
            end = time.monotonic() + 10
            while not cond() and time.monotonic() < end:
                QApplication.processEvents()
                time.sleep(0.01)
        script = ("import json, sys; print(json.dumps({'argv': sys.argv[1:], "
                  "'stdin': sys.stdin.read()}))")
        got = []
        self.addCleanup(jobs.cli_cache_clear)
        with mock.patch.object(jobs, 'CLI', [sys.executable, '-c', script]):
            for i in range(2):
                jobs.cli_json(['--store-sign-in', 'gog', '--json'], lambda d, e: got.append((d, e)),
                              ttl=60, stdin=b'fakeCODE-1234\n')
                wait(lambda: len(got) == i + 1)
        self.assertEqual(got, [({'argv': ['--store-sign-in', 'gog', '--json'],
                                 'stdin': 'fakeCODE-1234\n'}, '')] * 2)   # ran twice
        self.assertNotIn(('--store-sign-in', 'gog', '--json'), jobs._CLI_MEMO)


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(nx is None, "PyQt6 not available")
class CliErrorBodies(unittest.TestCase):
    """A --json command that fails but prints {"error": ...} on stdout: the
    GUI gets that body and its message, not a bare 'exit 1' (w-13)."""

    def finish(self, code, out, err=b'', error_body=True):
        from PyQt6.QtCore import QObject
        from nexus.gui import jobs

        class Proc:
            def readAllStandardOutput(self):
                return out

            def readAllStandardError(self):
                return err
        got = []
        q = jobs.CliQuery.__new__(jobs.CliQuery)
        QObject.__init__(q)
        q._cb, q._done, q._error_body, q.proc = (lambda o, e: got.append((o, e)),
                                                  False, error_body, Proc())
        q._finished(code, None)
        return got[0]

    def test_error_body_and_its_message_reach_the_caller(self):
        body = b'{"error": {"kind": "torrent", "message": "Transmission is not running"}}'
        out, err = self.finish(1, body, b'Torrent client: Transmission is not running')
        self.assertEqual(err, "Transmission is not running")
        self.assertIn('"torrent"', out)
        out, err = self.finish(1, b'{"error": "site down"}')
        self.assertEqual(err, "site down")

    def test_crash_and_plain_failures_still_give_none(self):
        crash = b'{"error": {"kind": "internal", "message": "KeyError: x"}}'
        self.assertEqual(self.finish(1, crash), (None, "KeyError: x"))
        self.assertEqual(self.finish(2, b'', b'--x isn\'t available'),
                         (None, "--x isn't available"))
        self.assertEqual(self.finish(1, b'{"error": "x"}', error_body=False), (None, "exit 1"))

    def test_success_has_no_error_text(self):
        # It used to say "exit 0", so cli_json's ttl memo never kept an answer
        # and the news source switch toasted "Couldn't change the sources".
        self.assertEqual(self.finish(0, b'{"a": 1}'), ('{"a": 1}', ''))
        self.assertEqual(self.finish(0, b'{}', b'warning: x'), ('{}', ''))

    def test_ttl_memo_answers_the_second_call_at_once(self):
        from nexus.gui import jobs
        started, got = [], []

        def fake(args, cb, timeout_ms=0, error_body=False):
            started.append(args)
            cb('{"n": 1}', '')
        saved = jobs.CliQuery
        jobs.CliQuery = fake
        self.addCleanup(setattr, jobs, 'CliQuery', saved)
        self.addCleanup(jobs.cli_cache_clear)
        jobs.cli_cache_clear()
        for _ in range(2):
            jobs.cli_json(['--w47-memo', '--json'], lambda d, e: got.append((d, e)), ttl=60)
        self.assertEqual(len(started), 1)
        self.assertEqual(got, [({'n': 1}, '')] * 2)


_PROF = {'env': [['X', '1']], 'wrappers': ['mangohud'], 'args': []}
_PC = {'amd': True, 'wayland': True, 'ntsync': True,
       'tools': {'gamescope': False, 'mangohud': True, 'game-performance': True,
                 'gamemoderun': False}}


def _info():
    from nexus import launchtiles
    return {'proton': 'GE-Proton10-1', 'proton_pinned': None,
            'protons': ['GE-Proton10-1', 'cachy'], 'launch_options': 'X=1 mangohud %command%',
            'owns_options': True, 'profile': dict(_PROF, source='nexus'),
            'perf': {'mangohud': True}, 'lsfg': None, 'launch_via': 'nexus', 'in_steam': True,
            'base': {'state': 'follow', 'changes': ['mangohud'], 'n_changes': 1,
                     'stale': False, 'base_launch_options': 'X=1 %command%'},
            'this_pc': _PC, 'game_facts': None,
            'tiles': launchtiles.tiles(_PC, None, _PROF, {'unset': ['mangohud']})}


INFO = _info()


@unittest.skipIf(nx is None, "PyQt6 not available")
class GamePanel(unittest.TestCase):
    """The game panel's tabs and Manage's sections (w-54), and Launch's one
    Apply bar (w-29)."""
    REPACK = {'slug': 'r', 'display_name': 'R', 'source': 'nexus', 'launcher': '/r',
              'installed': True, 'launch_options': 'X=1 %command%', 'steam': False}

    def setUp(self):
        # Sections remember being open (Disclosure.OPEN, for the whole app):
        # give it back as it was, or later tests start with Launch open.
        saved = dict(nx.Disclosure.OPEN)
        self.addCleanup(lambda: (nx.Disclosure.OPEN.clear(), nx.Disclosure.OPEN.update(saved)))
        self.asked = []
        p = patch_gui('cli_json', lambda args, cb, *a, **k: self.asked.append(args))
        p.start()
        self.addCleanup(p.stop)
        self.p = nx.DetailsPanel()
        self.p.resize(400, 900)
        self.p.show()
        self.addCleanup(self.p.deleteLater)
        self.sent = []
        self.p.request.connect(lambda args, title, *_: self.sent.append(args))

    def repack(self, **extra):
        self.p.show_games([dict(self.REPACK, **extra)])
        self.p._apply_info(dict(INFO), None)
        self.p.sec_launch.set_open(True, remember=False)

    def visible_sections(self):
        lay = self.p.sections
        return [lay.itemAt(i).widget().key for i in range(lay.count())
                if not lay.itemAt(i).widget().isHidden()]

    def visible_tabs(self):
        return [k for k in self.p.tabs.keys() if not self.p.tabs.item(k).isHidden()]

    @linux_features
    def test_roll_back_is_offered_only_when_it_can_be_undone(self):
        # Old snapshots of a game that is a plain folder now: the CLI refuses
        # to roll back, so the page offers Enable snapshots instead.
        snap = {'name': '20261020-120000-update', 'label': "Before an update",
                'created': '2026-10-20T12:00:00'}

        def buttons():
            return [b.text() for i in range(self.p.snap_rows.count())
                    for b in self.p.snap_rows.itemAt(i).widget().findChildren(QPushButton)
                    if b.text() == "Roll back"]
        self.repack()
        self.p._fill_snapshots({'available': True, 'convertible': False, 'snapshots': [snap]})
        self.assertEqual(buttons(), ["Roll back"])
        self.p._fill_snapshots({'available': False, 'convertible': True, 'why': "x",
                                'snapshots': [snap]})
        self.assertEqual(buttons(), [])
        self.assertFalse(self.p.snap_enable.isHidden())
        self.assertIn("Enable snapshots to roll back", self.p.snap_note.text())

    @linux_features
    def test_a_repack_has_four_tabs_and_old_keys_still_open_them(self):
        self.repack(achievements=[1, 4])
        p = self.p
        self.assertEqual(self.visible_tabs(), ['overview', 'achievements', 'manage'])  # no media yet
        self.assertEqual(self.visible_sections(), ['launch', 'files', 'troubleshoot'])
        self.assertEqual(p.current_tab(), 'overview')
        for old, tab, sec in (('log', 'manage', p.sec_trouble), ('snapshots', 'manage', p.sec_files),
                              ('tune', 'manage', p.sec_launch), ('achievements', 'achievements', None),
                              ('about', 'overview', None), ('notes', 'overview', None)):
            p.open_section(old)
            self.assertEqual(p.current_tab(), tab, old)
            self.assertFalse(p.tab_bodies[tab].isHidden(), old)
            self.assertEqual([k for k, w in p.tab_bodies.items() if not w.isHidden()], [tab])
            if sec is not None:
                self.assertTrue(sec.is_open, old)
        self.assertFalse(p.notes_box.isHidden())                 # 'notes' opened the box
        self.assertIn(['--achievements', 'r', '--json'], self.asked)   # asked when it opened
        p._fill_about({'store': {'screenshots': ['https://x.test/a.jpg', 'https://x.test/b.jpg'],
                                 'trailers': [{'name': 'T', 'url': 'https://x.test/t.m3u8'}]}})
        self.assertIn('media', self.visible_tabs())
        p.open_section('media')
        self.assertEqual(p.current_tab(), 'media')
        self.assertEqual(len(p.media.thumbs), 2)
        p.media.thumbs[1].click()
        self.assertEqual(p.media.big.url, 'https://x.test/b.jpg')
        got = []
        p.trailer.connect(got.append)
        p.media.trailer_rows.itemAt(0).widget().clicked.emit()
        self.assertEqual(got[0]['name'], 'T')
        self.assertEqual(got[0]['game'], 'R')

    @linux_features
    def test_new_game_starts_on_overview_and_tabs_with_nothing_hide(self):
        self.repack(achievements=[1, 4])
        self.p.open_section('launch')
        self.assertEqual(self.p.current_tab(), 'manage')
        self.p.show_games([{'slug': 'h', 'display_name': 'H', 'source': 'heroic',
                            'installed': True}])
        self.assertEqual(self.p.current_tab(), 'overview')
        self.assertEqual(self.visible_tabs(), ['overview'])     # nothing else to show
        self.assertTrue(self.p.tabs.isHidden())                 # so no tab bar at all
        self.p.open_section('launch')                           # hidden: nothing happens
        self.assertEqual(self.p.current_tab(), 'overview')

    @linux_features
    def test_header_line_progress_and_favourite(self):
        p = self.p
        p.show_games([dict(self.REPACK, playtime_minutes=150, disk_bytes=3 * 1024 ** 3,
                           achievements=[3, 12], favorite=True, update_pending=True)])
        self.assertEqual(p.facts_line.text(), f"2.5 h played · {nx.fmt_size(3 * 1024 ** 3)}")
        self.assertTrue(not p.meter_ach.isHidden() and p.meter_story.isHidden())
        self.assertEqual(p.meter_ach.value.text(), "3 / 12")
        self.assertEqual([p.chips.itemAt(i).widget().text() for i in range(p.chips.count())],
                         ["Repack", "Update ready"])
        self.assertTrue(p.btn_fav.property('on'))
        self.assertEqual(p.btn_fav.toolTip(), "Remove from favourites")
        p.btn_fav.click()
        self.assertEqual(self.sent[-1], ['__action__', 'favorite'])
        p.show_games([dict(self.REPACK, installed=False, launcher='', download_bytes=2 ** 30)])
        self.assertEqual(p.facts_line.text(), f"Never played · {nx.fmt_size(2 ** 30)} download")
        self.assertTrue(p.progress.isHidden())

    @linux_features
    def test_apply_bar_counts_changes_and_queues_jobs_in_order(self):
        self.repack()
        p = self.p
        self.assertTrue(p.apply_bar.isHidden())               # nothing changed yet
        p.perf.tile('wayland').toggle()
        p.cb_proton.setCurrentIndex(p.cb_proton.findData('cachy'))
        p._proton_picked(0)
        p.perf.tile('ntsync').toggle()
        p.seg_via.set_current('steam', emit=True)
        self.assertFalse(p.apply_bar.isHidden())
        self.assertEqual(p.pending_text.text(), "4 changes not applied yet")
        p.btn_apply.click()
        self.assertEqual(self.sent, [['--proton', 'r', 'cachy'],
                                     ['--perf', 'r', 'wayland=on'],
                                     ['--keep-try', 'r', '--try-env', 'PROTON_NO_NTSYNC=1'],
                                     ['--launch-via', 'r', 'steam']])
        self.assertTrue(p.apply_bar.isHidden())                # sent; waiting for the jobs
        self.assertTrue(p.perf.tile('wayland').switch.isChecked())   # the edits stay on screen
        # The jobs run (busy) and finish: the settings are read again.
        self.asked.clear()
        p.show_games([dict(self.REPACK, busy=True)])
        p.show_games([dict(self.REPACK)])
        self.assertIn(['--show-launch', 'r', '--json'], self.asked)
        self.assertFalse(p._dirty & p.LAUNCH_KEYS)
        p._apply_info(dict(INFO), None)                        # read again: the edits let go
        self.assertEqual(p.perf.count(), 0)

    @linux_features
    def test_discard_puts_everything_back(self):
        self.repack()
        p = self.p
        p.perf.tile('mangohud').toggle()
        self.assertFalse(p.perf.tile('mangohud').switch.isChecked())
        p.perf.btn_reset.click()
        self.assertEqual(p.pending_text.text(), "1 change not applied yet")   # reset drops it
        p._discard_launch()
        self.assertTrue(p.apply_bar.isHidden())
        self.assertTrue(p.perf.tile('mangohud').switch.isChecked())
        self.assertFalse(p.perf.btn_reset.isHidden())
        self.assertEqual(self.sent, [])

    @linux_features
    def test_reset_to_base_is_a_change(self):
        self.repack()
        self.assertEqual(self.p.sec_launch.summary.text(), "Base + 1 change")
        self.p.perf.btn_reset.click()
        self.p._apply_launch()
        self.assertEqual(self.sent, [['--reset-to-base', 'r']])

    @linux_features
    def test_missing_tools_hide_their_tiles(self):
        self.repack()
        perf = self.p.perf
        self.assertIsNone(perf.tile('gamescope'))             # not installed, not set
        self.assertIsNotNone(perf.tile('mangohud'))
        self.assertIsNone(perf.tile('framegen'))              # lsfg-vk isn't set up

    @linux_features
    def test_steam_game_gets_advice_only(self):
        p = self.p
        p.show_games([{'slug': 'steam-1', 'display_name': 'S', 'source': 'steam',
                       'appid': 1, 'installed': True}])
        self.assertTrue(p.sec_launch.isHidden())             # nothing to say yet
        p._fill_tips({'recipes': [{'name': 'Fix it', 'launch_options': 'A=1 %command%'}],
                      'protondb': {'tier': 'gold', 'total': 3, 'url': 'https://protondb.com'}})
        self.assertFalse(p.sec_launch.isHidden())
        self.assertTrue(p.perf.isHidden())
        self.assertFalse(p.sugg_box.isHidden())
        self.assertIn("1 suggestion", p.sec_launch.summary.text())
        self.assertIn("linux", p.tiles.keys())               # ProtonDB is in the On Linux tile
        self.assertTrue(p.sec_files.isHidden() and p.sec_trouble.isHidden())
        self.assertFalse(p.steam_tools.isHidden())           # Steam's own tools, in Manage
        self.assertIn('manage', self.visible_tabs())


STEAM_OK = {'ok': True, 'reason': None, 'text': '', 'suggestion': None}


def steam_info(**kw):
    return {'appid': '77', 'name': 'S', 'follow': False, 'state': 'off', 'pending': False,
            'steam_running': False, 'skipped': [], 'line': '', 'eligible': STEAM_OK, **kw}


@unittest.skipIf(nx is None, "PyQt6 not available")
class SteamBaseRow(unittest.TestCase):
    """w-242: a Steam game's "Use my base profile" row on its game page."""
    GAME = {'slug': 'steam-77', 'display_name': 'S', 'source': 'steam', 'appid': 77,
            'installed': True}

    def setUp(self):
        saved = dict(nx.Disclosure.OPEN)
        self.addCleanup(lambda: (nx.Disclosure.OPEN.clear(), nx.Disclosure.OPEN.update(saved)))
        self.asked = []
        p = patch_gui('cli_json', lambda args, cb, *a, **k: self.asked.append((args, cb)))
        p.start()
        self.addCleanup(p.stop)
        self.p = nx.DetailsPanel()
        self.p.resize(400, 900)
        self.p.show()
        self.addCleanup(self.p.deleteLater)
        self.sent = []
        self.p.request.connect(lambda args, title, steam, kind: self.sent.append((args, steam)))

    def show(self, info=None, game=None):
        self.p.show_games([dict(self.GAME, **(game or {}))])
        self.answer(info)

    def answer(self, info):
        if info is not None:
            for args, cb in self.asked:
                if args[:1] == ['--steam-base-status']:
                    cb(info, '')
        self.p.sec_launch.set_open(True, remember=False)

    @linux_features
    def test_row_asks_the_cli_and_shows_the_switch(self):
        self.show(steam_info(follow=True, state='on', line='A=1 %command%'))
        self.assertIn((['--steam-base-status', '77', '--json']),
                      [a for a, _cb in self.asked])
        row = self.p.steam_base
        self.assertFalse(row.isHidden())
        self.assertTrue(row.switch.isChecked())
        self.assertFalse(self.p.sec_launch.isHidden())       # Launch shows for the row alone
        self.assertEqual(row.line.text(), 'A=1 %command%')
        self.assertEqual(self.p.sec_launch.summary.text(), "Base profile")

    @linux_features
    def test_switch_pending_while_steam_runs(self):
        from nexus.gui import baseprofile as bpm
        self.show(steam_info())
        row = self.p.steam_base
        with mock.patch.object(bpm, 'steam_running', lambda: True):
            row.switch.setChecked(True)
        self.assertEqual(self.sent, [(['--steam-base', '77', 'on'], False),
                                     (['--steam-base-flush'], True)])    # waits on the gate
        self.assertIn("Waiting for Steam to close", row.status.text())
        self.assertFalse(row.switch.isEnabled())            # on/off/on can't pile up
        row.switch.click()                                  # a disabled switch ignores it
        self.assertEqual(len(self.sent), 2)
        # The CLI records it as pending; the page reads it again after the job.
        row.refresh()
        row._got('77', steam_info(follow=True, state='pending-on', steam_running=True))
        self.assertTrue(row.switch.isChecked())
        self.assertTrue(row.switch.isEnabled())             # read again: free to change
        self.assertIn("Waiting for Steam to close", row.status.text())

    @linux_features
    def test_switch_written_at_once_with_steam_closed(self):
        from nexus.gui import baseprofile as bpm
        self.show(steam_info(follow=True, state='on'))
        with mock.patch.object(bpm, 'steam_running', lambda: False):
            self.p.steam_base.switch.setChecked(False)
        self.assertEqual(self.sent, [(['--steam-base', '77', 'off'], False)])

    @linux_features
    def test_filling_sends_nothing(self):
        self.show(steam_info(follow=True, state='on'))
        self.p.steam_base.fill(steam_info())
        self.assertEqual(self.sent, [])

    @linux_features
    def test_skipped_game_shows_reason_not_switch(self):
        el = {'ok': False, 'reason': 'anticheat', 'suggestion': 'Switch it to GE-Proton10-1',
              'text': 'uses EasyAntiCheat: Nexus leaves it alone'}
        self.show(steam_info(eligible=el))
        row = self.p.steam_base
        self.assertFalse(row.isHidden())
        self.assertTrue(row.switch.isHidden())
        self.assertIn("EasyAntiCheat", row.reason.text())
        self.assertIn("GE-Proton10-1", row.suggestion.text())
        self.assertTrue(row.line_box.isHidden())
        self.assertFalse(self.p.sec_launch.isHidden())
        self.show(steam_info(eligible={'ok': False, 'reason': 'native',
                                       'text': 'is a native Linux game', 'suggestion': None}))
        self.assertIn("native Linux game", row.reason.text())
        self.assertTrue(row.suggestion.isHidden())

    @linux_features
    def test_not_for_other_pages(self):
        self.p.show_games([{'slug': 'r', 'display_name': 'R', 'source': 'nexus',
                            'launcher': '/r', 'installed': True}])
        self.assertTrue(self.p.steam_base.isHidden())
        self.assertFalse([a for a, _cb in self.asked if a[:1] == ['--steam-base-status']])
        self.p.show_games([dict(self.GAME, slug='steam-78', appid=78, installed=False)])
        self.assertTrue(self.p.steam_base.isHidden())

    def test_windows_shows_nothing(self):
        from nexus import features
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.show(steam_info(follow=True, state='on'))
        self.assertTrue(self.p.steam_base.isHidden())
        self.assertFalse([a for a, _cb in self.asked if a[:1] == ['--steam-base-status']])

    @linux_features
    def test_pad_reaches_switch(self):
        from nexus.gui.input import SpatialNav
        from PyQt6.QtTest import QTest
        self.show(steam_info())
        self.p.show_tab('manage')
        QApplication.processEvents()
        sw = self.p.steam_base.switch
        self.assertTrue(sw.isVisibleTo(self.p))
        self.assertTrue(sw.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.p.nav_scope = lambda: self.p              # the panel stands in for the window
        self.p.default_focus = lambda: None
        nav = SpatialNav(self.p)
        QApplication.instance().installEventFilter(nav)
        self.addCleanup(QApplication.instance().removeEventFilter, nav)
        self.p.activateWindow()
        seen = set()
        todo = [w for w in self.p.sec_launch.findChildren(QWidget)
                if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus
                and w is not sw][:1]                 # the section's header: the way in
        while todo:
            w = todo.pop()
            if w in seen:
                continue
            seen.add(w)
            for key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Right, Qt.Key.Key_Left):
                w.setFocus()
                QTest.keyClick(w, key)
                f = QApplication.focusWidget()
                if f is not None and self.p.isAncestorOf(f):
                    todo.append(f)
        self.assertIn(sw, seen)


@unittest.skipIf(nx is None, "PyQt6 not available")
class MenuShape(unittest.TestCase):
    """The game menu: everyday actions at the top, the rest in a few named
    submenus, never a submenu of one (w-27)."""

    def top(self, g):
        self.host = QWidget()                               # the menu's parent lives on
        m = nx.build_game_menu(self.host, g, lambda *a: None)
        return [a.menu().title() + ' >' if a.menu() else a.text()
                for a in m.actions() if not a.isSeparator()]

    @linux_features
    def test_repack(self):
        g = {'slug': 'x', 'display_name': 'X', 'source': 'nexus', 'launcher': '/x',
             'installed': True, 'steam': True, 'owned_dir': '/g/x', 'collections': []}
        self.assertEqual(self.top(g), [
            "Play", "Open game folder", "Game settings…", "Favourite", "Hidden from library",
            "Collections >", "Add to >", "Maintenance >", "Wine tools >", "Uninstall…"])
        sub = {a.sub for a in nx.game_actions(g) if a.key in ('add-steam', 'remove-steam',
                                                               'check-integrity', 'artwork')}
        self.assertEqual(sub, {"Add to", "Maintenance"})

    def test_steam_game(self):
        g = {'slug': 's', 'display_name': 'S', 'source': 'steam', 'launcher': 'steam',
             'installed': True, 'appid': 10, 'collections': []}
        top = self.top(g)
        self.assertEqual(top[:3], ["Play", "Open game folder", "Open in Steam"])
        self.assertIn("Maintenance >", top)
        self.assertEqual(top[-1], "Uninstall in Steam…")

    def test_not_installed_has_no_one_item_submenu(self):
        g = {'slug': 'o', 'display_name': 'O', 'source': 'steam', 'launcher': 'steam',
             'installed': False, 'appid': 11, 'collections': []}
        top = self.top(g)
        self.assertIn("Change artwork…", top)
        self.assertNotIn("Maintenance >", top)

    def test_theatre_sheet_keeps_the_groups_as_headings(self):
        g = {'slug': 'x', 'display_name': 'X', 'source': 'nexus', 'launcher': '/x',
             'installed': True, 'collections': []}
        subs = [a.sub for a in nx.game_actions(g, theatre=True)]
        self.assertNotIn("Wine tools", subs)               # desktop-only, not from the couch
        self.assertIn("Maintenance", subs)
        first = [s for i, s in enumerate(subs) if s and s not in subs[:i]]
        self.assertEqual(len(first), len(set(first)))      # each group in one block


def tearDownModule():
    if nx is not None:
        check_no_leaked_windows()


@unittest.skipIf(nx is None, "PyQt6 not available")
class MotionOverlays(unittest.TestCase):
    """w-219: overlays fade in and out; focus and state never wait for it."""
    setUpClass = classmethod(Behaviour.setUpClass.__func__)
    tearDownClass = classmethod(Behaviour.tearDownClass.__func__)

    def setUp(self):
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        self.win.activateWindow()
        QApplication.processEvents()
        from nexus.gui import motion
        p = mock.patch.object(motion, 'MOTION', True)
        p.start()
        self.addCleanup(p.stop)
        self.clear()

    def tearDown(self):
        stop_leftovers(self.win.jobs)
        self.win.modal.cancel()
        self.win.sheet.close_sheet()
        self.win.filter_pop.close_popover()
        self.win.palette.close_palette()
        self.clear()

    def clear(self):
        for g in self.ghosts():
            g.finish()
        self.assertEqual(self.ghosts(), [])

    def ghosts(self):
        from nexus.gui import motion
        QApplication.sendPostedEvents(None, 52)         # DeferredDelete
        return self.win.findChildren(motion._Ghost)

    def test_enter_and_exit_fade_without_delaying_focus(self):
        w = self.win
        self.assertEqual(self.ghosts(), [])
        w.modal.ask('Title', 'Body', 'Yes', lambda: None)
        self.assertTrue(w.modal.isVisible())
        self.assertEqual(len(self.ghosts()), 1)                       # the way in
        self.assertTrue(w.modal.isAncestorOf(QApplication.focusWidget()))
        w.modal.cancel()
        self.assertTrue(w.modal.isHidden())                           # hidden at once
        self.assertEqual(len(self.ghosts()), 1)                       # the way out
        self.assertFalse(w.modal.isAncestorOf(QApplication.focusWidget()))

    def test_popover_sheet_and_palette_fade(self):
        w = self.win
        w.go(w.LIBRARY)
        QApplication.processEvents()
        self.clear()
        w.filter_pop.open_at(w.page_widget(w.LIBRARY))
        self.assertTrue(w.filter_pop.isVisible())
        self.assertEqual(len(self.ghosts()), 1)
        w.filter_pop.close_popover()
        self.assertTrue(w.filter_pop.isHidden())
        self.assertEqual(len(self.ghosts()), 1)
        self.clear()
        w.palette.open()
        self.assertTrue(w.palette.isVisible())
        self.assertEqual(len(self.ghosts()), 1)
        self.assertTrue(w.palette.edit.hasFocus() or w.palette.isAncestorOf(QApplication.focusWidget()))
        w.palette.close_palette()
        self.assertTrue(w.palette.isHidden())
        self.clear()
        w.sheet.open(w.game('alpha'), [])
        self.assertTrue(w.sheet.isVisible())
        self.assertEqual(len(self.ghosts()), 1)
        w.sheet.close_sheet()
        self.assertTrue(w.sheet.isHidden())

    def test_no_ghost_without_motion(self):
        from nexus.gui import motion
        self.clear()
        with mock.patch.object(motion, 'MOTION', False):
            self.win.modal.ask('Title', 'Body', 'Yes', lambda: None)
            self.win.modal.cancel()
            self.assertEqual(self.ghosts(), [])
