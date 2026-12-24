"""DLC for store games in the GUI (w-249): the install question, Manage → DLC,
the DLC… action, and the toast words. Offscreen, every CLI call stubbed; every
name and id here is made up."""

import unittest
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, stop_leftovers
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers
from tests.patching import linux_features, patch_gui, set_gui  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QPushButton
    from nexus.gui import dlc, widgets

GB = 1_000_000_000


def row(i, name=None, size=GB, state='ok', **extra):
    return {'id': str(i), 'name': name or f"Pack {i}", 'size': size, 'download': size // 2,
            'need': size, 'state': state, **extra}


def plan(n=3, **extra):
    rows = [row(i) for i in range(1, n + 1)]
    return {'choice': 'windows', 'dlc': rows, 'dlc_install': [r['id'] for r in rows], **extra}


class Pure(unittest.TestCase):
    def test_install_rows_tick_what_the_plan_installs_and_note_the_rest(self):
        p = plan(2)
        p['dlc'] += [row(9, state='platform'), row(8, state='none')]
        rows = dlc.install_rows(p)
        self.assertEqual([(r[0], r[2], bool(r[3])) for r in rows],
                         [('1', True, False), ('2', True, False), ('9', False, True),
                          ('8', False, True)])
        self.assertIn("500.0 MB", rows[0][1])             # the download, not the size on disk
        self.assertEqual(rows[2][3], dlc.NOTES['platform'])

    def test_args_say_nothing_for_all_and_name_the_rest(self):
        p = plan(3)
        self.assertEqual(dlc.dlc_args(p, ['1', '2', '3']), [])
        self.assertEqual(dlc.dlc_args(p, ['3', '1']), ['--dlc', '1,3'])
        self.assertEqual(dlc.dlc_args(p, []), ['--dlc', 'none'])
        self.assertEqual(dlc.dlc_args(p, ['7']), ['--dlc', 'none'])      # not one of its ids

    def test_footer_says_what_the_ticks_add(self):
        p = plan(3)
        self.assertEqual(dlc.install_footer(p, ['1', '2']), "2 DLC add 1.0 GB to the download")
        self.assertIn("Manage", dlc.install_footer(p, []))

    def test_manage_change(self):
        listing = [row(1, installed=True), row(2), row(3, installed=True),
                   row(4, state='platform')]
        self.assertEqual(dlc.change(listing, ['1', '2']), (['2'], ['3']))
        self.assertEqual(dlc.change(listing, ['1', '3']), ([], []))
        self.assertEqual(dlc.change_args('gog:5', ['2'], ['3']),
                         ['--store-dlc', 'gog:5', '--add', '2', '--remove', '3'])
        self.assertEqual(dlc.change_args('gog:5', [], ['3']), ['--store-dlc', 'gog:5', '--remove', '3'])
        self.assertEqual(dlc.change_footer(listing, ['1', '2']), "Add 1 (500.0 MB to download) · Remove 1")
        rows = dlc.manage_rows(listing)
        self.assertEqual([(r[0], r[2], bool(r[3])) for r in rows],
                         [('1', True, False), ('2', False, False), ('3', True, False),
                          ('4', False, True)])

    def test_summary_and_wanted(self):
        g = {'store_spec': 'gog:5', 'store_dlc': [{'id': '1', 'name': 'A'}],
             'store_dlc_left_out': [{'id': '2', 'name': 'B'}, {'id': '3', 'name': 'C'}]}
        self.assertEqual(dlc.summary(g), "1 of 3 installed")
        self.assertTrue(dlc.wanted(g))
        self.assertFalse(dlc.wanted({'store_spec': 'gog:5'}))
        self.assertFalse(dlc.wanted({'store_dlc': [{'id': '1', 'name': 'A'}]}))   # not a store game
        self.assertEqual(dlc.summary({}), '')


class Resume(unittest.TestCase):
    def test_a_dlc_jobs_card_keeps_its_command_for_resume(self):
        import time
        from nexus import pipeline
        now = time.time()
        p = {'v': 1, 'hash': 'store-gog-1', 'slug': 'x', 'stage': 'install', 'step': '', 'update': True,
             'started_at': now - 60, 'updated_at': now - 1, 'pid': 1, 'source': 'gog', 'title': 'X',
             'end': 'failed', 'reason': 'network',
             'dlc_args': ['--store-dlc', 'gog:1', '--add', '2,3']}
        card = pipeline.store_cards({'store-gog-1': p}, now, set(), None)[0]
        self.assertEqual((card['state'], card['dlc_args']), ('failed', ['--store-dlc', 'gog:1', '--add', '2,3']))
        plain = pipeline.store_cards({'store-gog-1': {k: v for k, v in p.items() if k != 'dlc_args'}},
                                     now, set(), None)[0]
        self.assertIsNone(plain['dlc_args'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Ticks(unittest.TestCase):
    def make(self, n, **kw):
        t = widgets.TickList("All DLC")
        t.set_rows([(str(i), f"Pack {i}", True, '') for i in range(n)] + kw.get('extra', []))
        t.show()
        self.addCleanup(t.deleteLater)
        return t

    def test_a_short_list_has_no_all_row_and_a_long_one_folds(self):
        t = self.make(3)
        self.assertIsNone(t.all_box)
        self.assertEqual(t.ticked(), ['0', '1', '2'])
        t = self.make(30)
        self.assertEqual(t.all_box.text(), "All DLC (30)")
        self.assertEqual(sum(b.isVisible() for b in t.boxes.values()), 8)
        t.more.click()
        self.assertEqual(sum(b.isVisible() for b in t.boxes.values()), 30)
        self.assertFalse(t.more.isVisible())

    def test_the_all_row_ticks_and_unticks_and_follows(self):
        t = self.make(5)
        seen = []
        t.changed.connect(lambda: seen.append(t.ticked()))
        t.all_box.click()
        self.assertEqual(t.ticked(), [])
        t.all_box.click()
        self.assertEqual(len(t.ticked()), 5)
        t.boxes['2'].click()
        self.assertFalse(t.all_box.isChecked())
        t.boxes['2'].click()
        self.assertTrue(t.all_box.isChecked())
        self.assertTrue(seen)

    def test_return_and_space_toggle_a_focused_tick(self):
        """A pad's A is a Space on a button; Steam's Desktop layout types Return."""
        t = self.make(2)
        b = t.boxes['1']
        b.setFocus()
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Enter):
            was = b.isChecked()
            QTest.keyClick(b, key)
            self.assertNotEqual(b.isChecked(), was, key)

    def test_a_row_that_cant_be_ticked_shows_why_and_is_never_picked(self):
        t = self.make(1, extra=[('x', "Old pack", True, "no version for this system")])
        self.assertEqual(t.ticked(), ['0'])
        self.assertNotIn('x', t.boxes)
        self.assertTrue(any("no version for this system" in b.text()
                            for b in t.findChildren(widgets.TickRow)))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(unittest.TestCase):
    GOG = {'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'gog',
           'app_name': '1000001', 'installed': False,
           'install_url': 'https://www.gog.com/en/game/sample_lantern'}

    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        set_gui('CliQuery', lambda *a, **k: None)

    @classmethod
    def tearDownClass(cls):
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        for name, ret in (('power_caps', set()), ('power', True), ('bluetooth_pads', []),
                          ('bluetooth_disconnect', True)):
            p = mock.patch(f'nexus.platform.{name}', return_value=ret)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(nx.MainWindow, '_poll_running', lambda self: None)
        p.start()
        self.addCleanup(p.stop)
        self.win = nx.MainWindow()
        self.win.resize(1300, 850)
        self.win.prefs.close_to_tray_set = True
        self.win.show()
        self.win._on_library({'games': [], 'disks': []}, '')
        QApplication.processEvents()

        def done():
            from PyQt6.QtCore import QEvent
            stop_leftovers(self.win.jobs)
            self.win.close()
            self.win.deleteLater()
            QApplication.processEvents()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.addCleanup(done)

    def install(self, answer, *, hint=True, config=None):
        """Install pressed with the CLI's dry run answering `answer`."""
        w = self.win
        started, asked = [], []
        if config is not None:
            w.config = {**w.config, **config}

        def cli(argv, cb, *a, **k):
            asked.append(argv)
            cb(answer, '')
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'toast'), \
                mock.patch.object(dlc, 'hint', lambda game: hint), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True), \
                patch_gui('cli_json', cli):
            w._request_install(dict(self.GOG))
        QApplication.processEvents()
        return started, asked

    def modal(self):
        m = self.win._modal()
        return m if m.isVisible() else None

    def boxes(self):
        return self.modal().findChildren(widgets.TickRow)

    def press(self, text):
        b = next(b for b in self.modal().findChildren(QPushButton) if b.text() == text and b.isVisible())
        with mock.patch.object(self.win, '_start_install', lambda cmd, name, slug='':
                               self.started.append(nx.cli_args(cmd))), \
                mock.patch.object(self.win, '_poll_torrents', lambda: None):
            b.click()
        QApplication.processEvents()

    def test_no_dlc_hint_and_no_platform_question_queues_without_asking(self):
        started, asked = self.install(plan(3), hint=False, config={'prefer_native': False})
        self.assertEqual((asked, started), ([], [['--store-install', 'gog:1000001', '--yes', '--log',
                                                   '--defer-steam']]))

    def test_a_plan_without_dlc_just_queues(self):
        for answer in ({'choice': 'windows', 'dlc': []},
                       {'choice': 'windows', 'dlc': [row(1, state='platform')]}, None):
            started, asked = self.install(answer)
            self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                        '--defer-steam']])
            self.assertIsNone(self.modal())

    def test_install_asks_which_dlc_all_ticked_and_queues_with_no_flag(self):
        started, asked = self.install(plan(3))
        self.assertEqual(started, [])
        self.assertEqual(asked, [['--store-install', 'gog:1000001', '--dry-run', '--json']])
        m = self.modal()
        self.assertIsNotNone(m)
        self.assertEqual([b.isChecked() for b in self.boxes()], [True] * 3)
        self.started = started
        self.press("Install")
        self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                    '--defer-steam']])

    def test_unticking_names_the_rest_and_none_says_none(self):
        started, _ = self.install(plan(3))
        self.started = started
        self.boxes()[1].click()
        self.press("Install")
        self.assertEqual(started[-1][-2:], ['--dlc', '1,3'])
        started, _ = self.install(plan(3))
        self.started = started
        for b in self.boxes():
            b.click()
        self.press("Install")
        self.assertEqual(started[-1][-2:], ['--dlc', 'none'])

    def test_cancel_queues_nothing(self):
        started, _ = self.install(plan(3))
        self.win._modal().cancel()
        self.assertEqual(started, [])

    def test_thirty_dlc_fold_and_an_all_row(self):
        self.install(plan(30))
        boxes = self.boxes()
        self.assertEqual(sum(1 for b in boxes if b.isVisible()), 9)      # the All row and 8
        self.assertEqual(boxes[0].text(), "All DLC (30)")
        self.win._modal().cancel()

    def test_the_platform_question_comes_first_and_the_dlc_follow(self):
        w = self.win
        asked, started = [], []
        answers = [{'choice': 'ask', 'platforms': [{'platform': 'linux', 'version': '2.50'},
                                                   {'platform': 'windows', 'version': '2.54'}]},
                   plan(2, choice='linux')]

        def cli(argv, cb, *a, **k):
            asked.append(argv)
            cb(answers.pop(0), '')
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'toast'), \
                mock.patch.object(dlc, 'hint', lambda game: True), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True), \
                patch_gui('cli_json', cli):
            w._request_install(dict(self.GOG))
            QApplication.processEvents()
            pick = next(b for b in w.sheet.findChildren(QPushButton)
                        if b.isVisible() and "Linux version" in b.text())
            pick.click()
            QApplication.processEvents()
            self.assertEqual(asked[-1], ['--store-install', 'gog:1000001', '--dry-run', '--json',
                                         '--platform', 'linux'])
            self.assertEqual(started, [])
            self.started = started
            self.boxes()[0].click()
            self.press("Install")
        self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                    '--defer-steam', '--platform', 'linux', '--dlc', '2']])

    # ---- the toast ----
    def toast_for(self, argv, **inst):
        w = self.win
        job = nx.Job([*nx.CLI, *argv], "Installing X", None, 'install', 'X')
        job.state = 'done'
        job.events = {'installed': {'slug': 'x', 'version': '1', 'source': 'gog:1', **inst}}
        shown = []
        with mock.patch.object(w, 'toast', lambda text, *a, **k: shown.append(text)), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._install_followups(job)
        return shown

    def test_the_done_toast_names_dlc_that_did_not_arrive_and_a_dlc_change(self):
        install = ['--store-install', 'gog:1', '--yes']
        self.assertEqual(self.toast_for(install, dlc_failed=[{'id': '2', 'name': 'Pack 2'}]),
                         ["X is installed (DLC that didn't install: Pack 2)"])
        self.assertEqual(self.toast_for(['--store-dlc', 'gog:1', '--add', '2'], update=True,
                                        dlc_change=True,
                                        dlc_left_out=[{'id': '3', 'name': 'Pack 3'}]),
                         ["X's DLC are updated"])

    def test_install_toast_names_the_dlc_that_came_with_it_unasked(self):
        self.assertEqual(self.toast_for(['--store-install', 'gog:1', '--yes'],
                                        dlc=['Pack 1', 'Pack 2', 'Pack 3', 'Pack 4']),
                         ["X is installed (with DLC: Pack 1, Pack 2, Pack 3 and 1 more)"])
        self.assertEqual(self.toast_for(['--store-install', 'gog:1', '--yes'], dlc=['Pack 1'],
                                        dlc_failed=[{'id': '2', 'name': 'Pack 2'}]),
                         ["X is installed (with DLC: Pack 1; DLC that didn't install: Pack 2)"])

    def test_a_card_resumes_a_dlc_change_as_one_not_as_an_update(self):
        w = self.win
        started = []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._store_install({'spec': 'gog:1', 'update': True, 'title': 'X', 'slug': 'x',
                              'dlc_args': ['--store-dlc', 'gog:1', '--add', '2']})
            w._store_install({'spec': 'gog:1', 'update': True, 'title': 'X', 'slug': 'x'})
        self.assertEqual(started, [['--store-dlc', 'gog:1', '--add', '2', '--yes', '--log',
                                    '--defer-steam'],
                                   ['--store-update', 'gog:1', '--yes', '--log', '--defer-steam']])

    # ---- Manage → DLC ----
    STORE_GAME = {'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'nexus',
                  'launcher': '/g', 'installed': True, 'store_spec': 'gog:1000001', 'exe': '/g/a.exe',
                  'store_dlc': [{'id': '1', 'name': 'Pack 1'}],
                  'store_dlc_left_out': [{'id': '2', 'name': 'Pack 2'}]}
    LISTING = {'dlc': [row(1, installed=True), row(2), row(3, state='platform')],
               'checked': True, 'error': None}

    def panel(self, game=None, answer=None):
        saved = dict(nx.Disclosure.OPEN)
        self.addCleanup(lambda: (nx.Disclosure.OPEN.clear(), nx.Disclosure.OPEN.update(saved)))
        self.asked = []

        def cli(args, cb, *a, **k):
            self.asked.append(args)
            if '--store-dlc' in args:
                cb(answer if answer is not None else self.LISTING, '')
        p = patch_gui('cli_json', cli)
        p.start()
        self.addCleanup(p.stop)
        d = nx.DetailsPanel()
        d.resize(420, 1000)
        d.show()
        self.addCleanup(d.deleteLater)
        self.sent = []
        d.request.connect(lambda args, title, *_: self.sent.append(args))
        d.show_games([dict(game or self.STORE_GAME)])
        QApplication.processEvents()
        return d

    @linux_features
    def test_manage_has_a_dlc_section_with_its_summary_that_loads_when_opened(self):
        d = self.panel()
        self.assertFalse(d.sec_dlc.isHidden())
        self.assertEqual(d.sec_dlc.summary.text(), "1 of 2 installed")
        self.assertFalse([a for a in self.asked if '--store-dlc' in a])   # not asked until it opens
        d.open_section('dlc')
        QApplication.processEvents()
        self.assertEqual(d.current_tab(), 'manage')
        self.assertTrue(d.sec_dlc.is_open)
        self.assertEqual([a for a in self.asked if '--store-dlc' in a],
                         [['--store-dlc', 'gog:1000001', '--list', '--json']])
        self.assertEqual(d.dlc_ticks.ticked(), ['1'])
        self.assertTrue(d.dlc_bar.isHidden())                     # nothing changed yet

    @linux_features
    def test_ticking_waits_for_apply_which_sends_the_change(self):
        d = self.panel()
        d.open_section('dlc')
        d.dlc_ticks.boxes['2'].click()
        d.dlc_ticks.boxes['1'].click()
        self.assertFalse(d.dlc_bar.isHidden())
        self.assertIn("Add 1", d.dlc_text.text())
        self.assertIn("Remove 1", d.dlc_text.text())
        self.assertEqual(self.sent, [])
        d.dlc_apply.click()
        self.assertEqual(self.sent, [['__dlc__', '--store-dlc', 'gog:1000001', '--add', '2',
                                      '--remove', '1']])

    @linux_features
    def test_discard_puts_the_ticks_back(self):
        d = self.panel()
        d.open_section('dlc')
        d.dlc_ticks.boxes['2'].click()
        self.assertTrue(d.dlc_ticks.ticked() == ['1', '2'])
        d._dlc_discard()
        self.assertEqual(d.dlc_ticks.ticked(), ['1'])
        self.assertTrue(d.dlc_bar.isHidden())

    @linux_features
    def test_a_game_without_dlc_or_not_from_a_store_has_no_section(self):
        for g in ({**self.STORE_GAME, 'store_dlc': [], 'store_dlc_left_out': []},
                  {k: v for k, v in self.STORE_GAME.items() if k != 'store_spec'},
                  {**self.STORE_GAME, 'installed': False, 'exe': ''}):
            d = self.panel(g)
            self.assertTrue(d.sec_dlc.isHidden(), g)

    @linux_features
    def test_the_left_out_line_is_a_link_to_the_section(self):
        d = self.panel()
        self.assertFalse(d.dlc_note.isHidden())
        d.dlc_note.click()
        QApplication.processEvents()
        self.assertTrue(d.sec_dlc.is_open)
        self.assertEqual(d.current_tab(), 'manage')

    @linux_features
    def test_the_dlc_action_shows_only_for_a_store_game_with_dlc(self):
        keys = lambda g: [a.key for a in nx.game_actions(g)]    # noqa: E731
        self.assertIn('dlc', keys(self.STORE_GAME))
        self.assertNotIn('dlc', keys({**self.STORE_GAME, 'store_dlc': [], 'store_dlc_left_out': []}))
        self.assertNotIn('dlc', keys({k: v for k, v in self.STORE_GAME.items() if k != 'store_spec'}))
        a = next(a for a in nx.game_actions({**self.STORE_GAME, 'playing': True}) if a.key == 'dlc')
        self.assertFalse(a.enabled)

    def test_dlc_changes_run_as_a_store_job(self):
        w = self.win
        started = []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._change_dlc(dict(self.STORE_GAME), ['--store-dlc', 'gog:1000001', '--add', '2'])
        self.assertEqual(started, [(['--store-dlc', 'gog:1000001', '--add', '2', '--yes', '--log',
                                     '--defer-steam'], 'Sample Lantern', 'gog-1000001')])
        self.assertEqual(nx.win_downloads.store_spec([*nx.CLI, '--store-dlc', 'gog:1000001']),
                         'gog:1000001')

    def test_the_dlc_picks_in_a_modal_for_a_pad_and_apply_runs_the_change(self):
        w = self.win
        started, toasts = [], []
        w._games = [dict(self.STORE_GAME)]
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                patch_gui('cli_json', lambda args, cb, *a, **k: cb(self.LISTING, '')):
            w._dlc_modal(dict(self.STORE_GAME))
            QApplication.processEvents()
            self.assertIsNotNone(self.modal())
            apply = next(b for b in self.modal().findChildren(QPushButton) if b.text() == "Apply")
            self.assertFalse(apply.isEnabled())                 # nothing to apply yet
            self.boxes()[1].click()
            self.assertTrue(apply.isEnabled())
            apply.click()
        self.assertEqual(started, [['--store-dlc', 'gog:1000001', '--add', '2', '--yes', '--log',
                                    '--defer-steam']])


if __name__ == '__main__':
    unittest.main()
