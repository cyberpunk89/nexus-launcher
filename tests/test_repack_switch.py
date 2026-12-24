"""Settings > Repack features (config [repacks] enabled) and the Install
page (w-22, w-23, w-171), plus the first-run setup fixes that came with
them (w-15). Offscreen, every CLI call stubbed."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, stop_leftovers, check_no_leaked_windows
    from test_gui_window import fake_games
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers, check_no_leaked_windows
    from tests.test_gui_window import fake_games
from tests.patching import patch_gui, set_gui  # noqa: E402

from nexus import alerts  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication, QLabel


def _toml(text: str):
    d = tempfile.TemporaryDirectory()
    f = Path(d.name) / 'config.toml'
    f.write_text(text)
    return d, f


class Config(unittest.TestCase):
    def test_default_on_and_off_by_config(self):
        from nexus.cli import config as C
        from nexus.gui import config as GC
        for text, want in (('', True), ('[repacks]\nenabled = false\n', False),
                           ('[repacks]\nenabled = true\n', True), ('repacks = "x"\n', True)):
            d, f = _toml(text)
            self.addCleanup(d.cleanup)
            with mock.patch.object(C, 'CONFIG_PATH', f):
                self.assertIs(C.load_config()['repacks'], want, text)
            with mock.patch.object(GC, 'CONFIG_PATH', f):
                self.assertIs(GC.load_config()['repacks'], want, text)

    def test_repack_alerts_go_with_the_switch(self):
        d, f = _toml('[repacks]\nenabled = false\n[alerts]\nfitgirl = true\n')
        self.addCleanup(d.cleanup)
        with mock.patch.object(alerts, 'CONFIG_PATH', f):
            s = alerts.settings()
        self.assertFalse(s['fitgirl'] or s['repack_updates'])
        self.assertTrue(s['atl'])

    def test_agent_skips_fitgirl_with_the_switch_off(self):
        from nexus.cli import agent as A
        with mock.patch.object(A, 'load_config', return_value={'repacks': False}), \
                mock.patch('nexus.repackfeed.refresh', side_effect=AssertionError("fetched")):
            self.assertEqual(A.Agent.task_feed(mock.Mock()), A.EVERY['feed'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class InstallPage(unittest.TestCase):
    def setUp(self):
        self._cli = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        from nexus.gui.install import InstallPage as IP
        self.page = IP()
        self.page.resize(900, 900)
        self.page.show()

    def tearDown(self):
        set_gui('cli_json', self._cli)
        self.page.deleteLater()

    def test_heading_lanes_and_no_tabs(self):
        p = self.page
        self.assertFalse(hasattr(p, 'tabs') or hasattr(p, 'back') or hasattr(p, 'magnet'))
        self.assertEqual(p.title.text(), "What are we playing next?")
        self.assertTrue(p.repack_box.isVisibleTo(p) and p.other.isVisibleTo(p)
                        and p.panel.isVisibleTo(p) and p.steps.isVisibleTo(p))
        self.assertFalse(p.add_box.isVisibleTo(p))
        p.set_mode('game')                                  # drives the panel only
        self.assertEqual(p.title.text(), "What are we playing next?")
        self.assertTrue(p.repack_box.isVisibleTo(p))
        self.assertTrue(p.add_box.isVisibleTo(p))
        self.assertFalse(p.steps.isVisibleTo(p) or p.silent.isVisibleTo(p))
        self.assertEqual(p.btn_go.text(), "Add game")

    def test_add_exe_builds_the_command(self):
        p = self.page
        p.set_mode('game')
        exe = '/home/u/Games/lutris/x/drive_c/Program Files/X/X.exe'
        p.pick_exe(exe)
        sent = []
        p.submit.connect(lambda cmd, name, slug: sent.append(cmd))
        p._go()
        self.assertIn('--add-exe', sent[0])
        self.assertEqual(sent[0][sent[0].index('--add-exe') + 1], exe)
        self.assertNotIn('--in-prefix', sent[0])
        self.assertNotIn('--interactive', sent[0])          # no setup window to show
        if p.in_prefix.isVisibleTo(p):                      # Linux: offered for a prefix
            p.in_prefix.setChecked(True)
            p._go()
            self.assertIn('--in-prefix', sent[-1])

    def test_steps_follow_the_pick_and_the_safety_look(self):
        p = self.page
        self.assertEqual(p.steps.current, 0)
        with patch_gui('cli_json', lambda *a, **k: None):
            p._pick('/d/repack', 'Game')
        self.assertEqual(p.steps.current, 1)                # being looked over
        p._safety_done('/d/repack', {'verdict': 'ok', 'findings': []})
        self.assertEqual(p.steps.current, 2)

    # ---- the summary panel (w-172) ----
    def picked(self, name='Hollow Pines', verdict=None, findings=(), **extra):
        """A repack picked, `--detect` answered, and (with a verdict) the look done."""
        p = self.page
        p.open({'steam': True, 'heroic': True, 'desktop': True, 'unattended': True})
        p._pick('/d/hp', name)
        p._detected_now(('/d/hp', ''), {'name': name, 'slug': 'hollow-pines', **extra})
        if verdict:
            p._safety_done('/d/hp', {'verdict': verdict, 'findings': list(findings)})
        return p

    def rail(self):
        return [self.page.steps.state(i) for i in range(4)]

    def finding(self, n, level='warn'):
        return {'file': f'f{n}.dll', 'why': f'odd {n}', 'level': level}

    def test_rail_states_ok_warn_danger(self):
        p = self.picked()
        self.assertEqual(self.rail(), ['done', 'busy', 'off', 'off'])      # still looking
        self.assertEqual(p.steps.labels[1].text(), "Looking it over…")
        p._safety_done('/d/hp', {'verdict': 'ok', 'findings': []})
        self.assertEqual(self.rail(), ['done', 'ok', 'current', 'off'])
        self.assertEqual(p.steps.labels[1].text(), "Looks safe")
        self.assertTrue(p.safety.isHidden())                               # a clean look: no words
        p._safety_done('/d/hp', {'verdict': 'warn', 'findings': [self.finding(1)]})
        self.assertEqual((p.steps.state(1), p.steps.labels[1].text()), ('warn', "Check this"))
        self.assertTrue(p.btn_go.isEnabled())
        self.assertIn("f1.dll", p.safety.text())
        p._safety_done('/d/hp', {'verdict': 'danger', 'findings': [self.finding(1, 'danger')]})
        self.assertEqual((p.steps.state(1), p.steps.labels[1].text()),
                         ('danger', "Looks tampered"))
        self.assertFalse(p.btn_go.isEnabled())                             # until the tick
        p.safety_ok.setChecked(True)
        self.assertTrue(p.btn_go.isEnabled())
        p.safety_ok.setChecked(False)
        self.assertFalse(p.btn_go.isEnabled())

    def test_hypervisor_blocks_on_proton_only(self):
        from nexus import features
        r = {'verdict': 'ok', 'hypervisor': True, 'findings': [
            {'file': 'x.dll', 'why': 'hypervisor bypass', 'level': 'info', 'hv': True}]}
        p = self.picked()
        with mock.patch.object(features, 'FEATURES', features.ALL):
            p._safety_done('/d/hp', r)
        self.assertEqual((p.steps.state(1), p.steps.labels[1].text()),
                         ('danger', "Won't run on Proton"))
        self.assertFalse(p.btn_go.isEnabled())
        self.assertIn("x.dll", p.safety.text())
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            p._safety_done('/d/hp', r)
        self.assertEqual(p.steps.state(1), 'ok')
        self.assertTrue(p.btn_go.isEnabled())

    def test_long_findings_fold_after_three(self):
        p = self.picked(verdict='warn', findings=[self.finding(n) for n in range(5)])
        self.assertEqual(p.safety.text().count("<br>•"), 3)
        self.assertFalse(p.show_all.isHidden())
        self.assertEqual(p.show_all.text(), "Show all 5")
        p.show_all.click()
        self.assertEqual(p.safety.text().count("<br>•"), 5)
        self.assertTrue(p.show_all.isHidden())
        p._safety_done('/d/hp', {'verdict': 'warn', 'findings': [self.finding(1)]})
        self.assertTrue(p.show_all.isHidden())

    def test_nothing_picked_disables_install(self):
        p = self.page
        p.open({})
        self.assertFalse(p.btn_go.isEnabled())
        self.assertEqual(p.hint.text(), "Pick a repack, drop one, or paste a link")
        self.assertFalse(p.hint.isHidden())
        self.assertEqual(self.rail(), ['off'] * 4)
        self.assertTrue(p.facts.isHidden() and p.footer.isHidden())
        p.set_mode('game')
        self.assertEqual(p.hint.text(), "Pick what to add on the left")

    def test_facts_follow_detect(self):
        p = self.picked(size_bytes=18.4e9, original_bytes=31e9, free_bytes=212e9,
                        install_dir=str(Path.home() / 'Games/x'), eta_s=540)
        self.assertFalse(p.facts.isHidden())
        self.assertEqual(p.facts.text(), "18.4 GB · needs about 31 GB · 212 GB free")
        from nexus import features
        self.assertEqual(p.footer.text(), "Goes to " + os.path.join("~", "Games", "x") + " · about 9 minutes"
                         + ("" if features.has('proton') else " · Windows asks for admin once"))
        self.assertEqual(p.title_btn.text(), "Hollow Pines")
        p._detected_now(('/d/hp', ''), {'name': 'Hollow Pines', 'size_bytes': 18.4e9,
                                         'free_bytes': 5e9})
        self.assertIn("won't fit", p.facts.text())

    def test_title_click_renames(self):
        p = self.picked()
        p.title_btn.click()
        self.assertFalse(p.name.isHidden())
        self.assertTrue(p.title_btn.isHidden())
        self.assertEqual(p.name.text(), "Hollow Pines")
        p.name.setText("My Pines")
        p.name.editingFinished.emit()
        self.assertTrue(p.name.isHidden())
        self.assertFalse(p.title_btn.isHidden())
        self.assertEqual(p.title_btn.text(), "My Pines")
        self.assertEqual(p.btn_go.text(), "Install My Pines")
        sent = []
        p.submit.connect(lambda cmd, name, slug: sent.append((cmd, name)))
        p._go()
        args = nx.cli_args(sent[0][0])
        self.assertEqual(args[args.index('--name') + 1], "My Pines")
        self.assertEqual(sent[0][1], "My Pines")
        self.assertEqual(p.steps.state(3), 'current')

    def test_name_field_hands_focus_to_the_title(self):
        p = self.picked()
        p.title_btn.click()
        QApplication.processEvents()
        p.name.editingFinished.emit()
        QApplication.processEvents()
        self.assertTrue(p.name.isHidden())
        if QApplication.activeWindow() is not None:
            self.assertIs(QApplication.focusWidget(), p.title_btn)

    def test_base_row_only_when_there_is_a_base(self):
        """"Use my base profile" (w-186): nothing to offer, no switch; with a
        base, its switches as chips and what unticking means."""
        from nexus import features as _f
        if not _f.has('launch_profiles'):
            self.skipTest('base launch profile is Linux only')
        from nexus import features
        from nexus.gui import install
        p = self.picked()
        with mock.patch.object(install, 'base_offer', return_value=(False, False, [])):
            p._sync_base()
        self.assertTrue(p.use_base_row.isHidden())
        self.assertFalse(p.use_base.isChecked())
        from nexus import launchtiles
        tiles = launchtiles.tiles({}, None, {'env': [['PROTON_FSR4_UPGRADE', '1'],
                                                     ['PROTON_USE_NTSYNC', '1']],
                                             'wrappers': ['mangohud', 'game-performance']},
                                  None, 'base')
        with mock.patch.object(install, 'base_offer', return_value=(True, True, tiles)):
            p._sync_base()
        self.assertEqual(p.use_base_row.isHidden(), False)
        self.assertTrue(p.use_base.isChecked())
        chips = [w.text() for i in range(p.use_base_chips.count())
                 if (w := p.use_base_chips.itemAt(i).widget()) is not None]
        self.assertEqual(chips[:1], ["FSR 4"])
        self.assertTrue(chips[-1].startswith("+"))
        self.assertIn("starts plain", p.use_base_row.desc.text())
        p.use_base.setChecked(False)                  # unticked: a plain launch
        self.assertNotIn('--use-base-profile', p._command('/d/hp', ''))
        p.use_base.setChecked(True)
        self.assertIn('--use-base-profile', p._command('/d/hp', ''))
        with mock.patch.object(install, 'base_offer', return_value=(True, False, tiles)):
            p._sync_base()                            # new games start plain: unticked
        self.assertFalse(p.use_base.isChecked())
        self.assertTrue(features.has('launch_profiles'))

    def test_untouched_rename_stays_as_detected(self):
        p = self.picked()
        p.title_btn.click()
        p.name.editingFinished.emit()
        self.assertEqual(p.name.text(), "")                  # no --name for what it already is
        self.assertNotIn('--name', p._command('/d/hp', p.name.text().strip()))

    def test_chips_and_switches_keep_command(self):
        from nexus.features import has
        p = self.picked()
        for w in (p.steam, p.heroic, p.desktop, p.artwork):
            self.assertTrue(w.isCheckable() and w.objectName() == "Chip")
            self.assertTrue(w.accessibleName())
        self.assertEqual([p.artwork.accessibleName(), p.steam.accessibleName(),
                          p.heroic.accessibleName(), p.desktop.accessibleName()],
                         ["Fetch artwork", "Add to Steam", "Add to Heroic",
                          "Add to the app menu" if has('desktop_entry') else "Start Menu shortcut"])
        before = p._command('/d/hp', '')
        p.steam.click()
        p.silent.setChecked(False)
        p.verify.setChecked(True)
        after = p._command('/d/hp', '')
        self.assertEqual([a for a in after if a not in before],
                         ['--interactive', '--verify', '--no-steam'])

    def test_fold_counts_and_marks_on_items(self):
        from nexus import features
        p = self.picked()
        self.assertEqual(p.more.summary.text(), "5 more" if features.has('proton')
                         else "4 more")
        self.assertFalse(p.more.is_open)
        p.verify.setChecked(True)
        self.assertTrue(p.more.summary.text().endswith("· 1 on"))
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            from nexus.gui.install import InstallPage
            w = InstallPage()
            self.addCleanup(w.deleteLater)
            self.assertEqual(w.more.summary.text(), "4 more")
            for sw in (w.heroic, w.use_base, w.deps, w.use_base_row, w.deps_row):
                self.assertTrue(sw.isHidden(), sw)

    def test_button_names_the_game_and_variants(self):
        from nexus import features
        p = self.picked()
        self.assertEqual(p.btn_go.text(), "Install Hollow Pines")
        p._detected_now(('/d/hp', ''), {'name': 'Hollow Pines', 'update': True,
                                         'installed': True})
        self.assertEqual(p.btn_go.text(), "Install update")
        p._detected_now(('/d/hp', ''), {'name': 'Hollow Pines', 'installed': True})
        self.assertEqual(p.btn_go.text(), "Install on top")
        p.pick_import('/g/Some Game')
        self.assertEqual(p.btn_go.text(), "Add game")
        self.assertFalse(p.silent_row.isVisibleTo(p) or p.more.isVisibleTo(p))
        self.assertTrue(p.steam.isVisibleTo(p))
        self.assertEqual(p.use_base_row.isVisibleTo(p), not p.use_base_row.isHidden())

    def test_long_name_is_cut_with_the_whole_text_as_tooltip(self):
        p = self.page
        p.resize(1300, 900)
        QApplication.processEvents()
        p.open({})
        p._pick('/d/hp', 'A' * 80)
        p._detected_now(('/d/hp', ''), {'name': 'A' * 80})
        QApplication.processEvents()
        self.assertIn("…", p.btn_go.text())
        self.assertEqual(p.btn_go.toolTip(), "Install " + "A" * 80)

    def scan(self, *cands, mtimes=True):
        rows = [{'name': n, 'path': f'/d/{n}', 'size_bytes': 10, 'mtime': i * 100 if mtimes else 0,
                 **extra} for i, (n, extra) in enumerate(cands, 1)]
        with patch_gui('cli_json', lambda *a, **k: None):
            self.page._scanned({'candidates': rows, 'scan_dirs': ['/d']}, '')

    def cards(self):
        f = self.page.scan_flow
        return [f.itemAt(i).widget() for i in range(f.count())]

    def test_found_repacks_are_cards(self):
        p = self.page
        p._scanned({'candidates': [{'name': 'A Game', 'path': '/d/a', 'size_bytes': 10}],
                    'scan_dirs': ['/d']}, '')
        self.assertEqual(p.scan_flow.count(), 1)
        with patch_gui('cli_json', lambda *a, **k: None):
            p.scan_flow.itemAt(0).widget().click()
        self.assertEqual(p.folder.text(), '/d/a')

    def test_ready_shows_only_installable(self):
        self.scan(('Fresh', {'complete': True, 'installed': False}),
                  ('Partial', {'complete': False}),
                  ('Done', {'installed': True}),
                  ('Newer', {'installed': True, 'update_for': 'newer'}))
        self.assertEqual([c.accessibleName() for c in self.cards()], ['Fresh', 'Newer'])
        self.assertIn("2 in your repack folders", self.page.ready_count.text())
        self.assertTrue(self.page.scan_label.isVisibleTo(self.page))

    def test_picked_card_is_checked_and_pill_shows(self):
        self.scan(('A', {}), ('B', {}), ('C', {}))
        p = self.page
        a, b, c = self.cards()
        with patch_gui('cli_json', lambda *x, **k: None):
            p._pick('/d/A', 'A')
            self.assertEqual([x.isChecked() for x in (a, b, c)], [True, False, False])
            b.click()
            self.assertEqual([x.isChecked() for x in (a, b, c)], [False, True, False])
            pill = lambda card: [w for w in card.art.findChildren(QLabel)
                                 if w.objectName() == 'OvPill'][0]
            self.assertTrue(pill(b).isVisibleTo(b))
            self.assertFalse(pill(a).isVisibleTo(a))
            p._pick('/elsewhere/Browsed')                   # not a card: none marked
            self.assertFalse(any(x.isChecked() for x in (a, b, c)))
            p._pick('/d/C', 'C')
            p._clear_pick()
            self.assertFalse(any(x.isChecked() for x in (a, b, c)))
            self.assertEqual(p.ready_group.checkedButton(), None)

    def test_newest_ready_is_picked_on_open(self):
        self.scan(('Old', {}), ('Mid', {}), ('New', {}))     # mtimes 100, 200, 300
        p = self.page
        self.assertEqual(p.folder.text(), '/d/New')
        self.assertTrue([c for c in self.cards() if c.path == '/d/New'][0].isChecked())
        p._clear_pick()
        p.name.setText("My name")                            # typed before the scan came back
        self.scan(('Old', {}), ('New', {}))
        self.assertEqual((p.folder.text(), p.name.text()), ('', "My name"))
        # A pick made first (a dropped folder) is left alone.
        p._clear_pick()
        p.pick_import('/some/game')
        self.scan(('Old', {}), ('New', {}))
        self.assertEqual(p.folder.text(), '/some/game')
        self.assertEqual(p._kind, 'import')
        p._clear_pick()
        p.set_repacks(False)
        self.scan(('Old', {}))
        self.assertEqual(p.folder.text(), '')

    def test_skeletons_then_nothing_then_failure(self):
        p = self.page
        with patch_gui('cli_json', lambda *a, **k: None):
            p.open({})
        self.assertEqual(len(self.cards()), 3)
        self.assertTrue(all(c.objectName() == 'SkeletonCard' for c in self.cards()))
        self.scan()
        self.assertEqual(self.cards(), [])
        texts = lambda: [p.scan_list.itemAt(i).widget().text() for i in range(p.scan_list.count())]
        self.assertEqual(texts(), ["Nothing ready yet. Finished downloads show up here."])
        self.assertFalse(p.ready_head.isVisibleTo(p))
        p._scanned(None, 'timed out')
        self.assertIn("timed out", texts()[0])
        self.assertFalse(p.ready_head.isVisibleTo(p))

    def test_downloading_box_hides_when_there_are_none(self):
        p = self.page
        self.assertFalse(p.dl_box.isVisibleTo(p))
        p.set_downloads([{'hash': 'a' * 40, 'name': 'Ember Coast', 'percent': 40.0}])
        self.assertTrue(p.dl_box.isVisibleTo(p))
        p.set_downloads([{'hash': 'a' * 40, 'name': 'Ember Coast', 'installed': True}])
        self.assertFalse(p.dl_box.isVisibleTo(p))
        p.set_downloads([])
        self.assertFalse(p.dl_box.isVisibleTo(p))

    def test_repacks_off_leaves_only_add_a_game(self):
        p = self.page
        p.set_repacks(False)
        self.assertEqual(p.title.text(), "Add a game")
        self.assertFalse(p.repack_box.isVisibleTo(p) or p.found_btn.isVisibleTo(p)
                         or p.other_label.isVisibleTo(p))
        self.assertTrue(p.other.isVisibleTo(p) and p.drop_zone.isVisibleTo(p))
        self.assertIn("game folder", p.drop_zone.title.text())
        self.assertEqual(p._mode, 'game')
        p.set_mode('repack')                                # not allowed now
        self.assertEqual(p._mode, 'game')
        p._pick('/d/dropped-folder')                        # a dropped folder: a game folder
        self.assertEqual(p._kind, 'import')
        browsed = []
        p._browse_game_folder = lambda: browsed.append('game')
        p._browse = lambda: browsed.append('repack')
        p._browse_click()
        self.assertEqual(browsed, ['game'])
        p.set_repacks(True)
        self.assertTrue(p.repack_box.isVisibleTo(p))
        self.assertEqual(p.title.text(), "What are we playing next?")
        p._browse_click()
        self.assertEqual(browsed, ['game', 'repack'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(unittest.TestCase):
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
        self.win = nx.MainWindow()
        self.win.resize(1300, 850)
        self.win.show()
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        QApplication.processEvents()

    def tearDown(self):
        stop_leftovers(self.win.jobs)
        self.win.close()
        self.win.deleteLater()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def test_deals_hides_catalogue_search(self):
        """w-146: with repack features off, Deals searches the wishlist only:
        no scope chip, no catalogue call, no results view, no Newest on FitGirl."""
        w = self.win
        d = w.dealspage
        d.catalogue = {'rows': [{'slug': 'tin-harbour', 'title': 'Tin Harbour', 'date': '2026-11-01',
                                 'keys': ['tin harbour'], 'marks': []}], 'building': False}
        d.res = {'configured': True, 'summary': {'wishlist': []}, 'watch': {}}
        d._section, d._view = 'deals', 'results'
        w.config = {**w.config, 'repacks': False, 'gamedb_enabled': True}
        w._apply_repacks()
        self.assertEqual(d.view(), 'home')
        self.assertTrue(d.scope.isHidden())
        self.assertEqual(d.search.placeholderText(), "Search your wishlist")
        self.assertFalse(d.open_results('tin'))
        self.assertNotIn('newest', [k for k in d.rail._rows])
        asked = []
        with patch_gui('cli_json', lambda args, *_a, **_k: asked.append(args[0])):
            d._cat_busy = False
            d.load_catalogue()
        self.assertEqual(asked, [])

    def test_switch_off_hides_repack_parts_and_stops_their_checks(self):
        w = self.win
        w.config = {**w.config, 'repacks': False, 'gamedb_enabled': True}
        w._apply_repacks()
        self.assertFalse(w.icons[w.DOWNLOADS].isVisibleTo(w))
        self.assertFalse(w.install.repack_box.isVisibleTo(w.install))
        w.dealspage.res = {'repacks': {'10': {'slug': 'x'}}}
        self.assertEqual(w.dealspage.repacks(), {})
        asked, full = [], []
        w._store_checked = False
        with patch_gui('cli_json', lambda args, cb, *_a, **_k: (
                asked.append(args[0]), full.append(args))):
            w._check_repack_feed()
            w._torrent_polling = False
            w._poll_torrents()
        self.assertNotIn('--repack-feed', asked)
        self.assertNotIn('--repack-index', asked)
        # the torrent client is never asked: one look for store installs only
        self.assertEqual([a for a in full if a[0] == '--torrents'],
                         [['--torrents', '--all', '--json', '--no-client']])
        w._store_checked, w._torrent_polling, asked[:] = True, False, []
        with patch_gui('cli_json', lambda args, cb, *_a, **_k: asked.append(args[0])):
            w._poll_torrents()
        self.assertNotIn('--torrents', asked)
        self.assertFalse(w.repacks.enabled)
        with patch_gui('cli_json', lambda args, cb, *_a, **_k: asked.append(args[0])):
            w.repacks.scan()
        self.assertNotIn('--scan', asked)
        w.config = {**w.config, 'repacks': True}
        w._apply_repacks()
        self.assertTrue(w.icons[w.DOWNLOADS].isVisibleTo(w))
        self.assertTrue(w.dealspage.repacks())

    def test_settings_switch_hides_rows_and_saves(self):
        st = self.win.settings
        st.load()
        st.repacks.setChecked(False)
        torrent = [st.row_of[st.tor_client], *st.tor_rows]
        self.assertFalse(any(r.available for r in torrent))
        self.assertFalse(any(r.available for r in st._repack_rows))
        self.assertTrue(st.groups['installing.torrent'].isHidden())
        self.assertTrue(st.categories['installing'].adv.isHidden())   # all repack rows
        st.repacks.setChecked(True)
        self.assertTrue(all(r.available for r in st._repack_rows))
        self.assertFalse(st.categories['installing'].adv.isHidden())

    def test_setup_without_repacks_and_skip_saves_nothing(self):
        """Play the games I have: no Where games go step, [repacks] off is
        written, the folder and torrent answers are not; Skip keeps nothing."""
        w = self.win
        saved = []
        facts = {'default_base': '/g/Nexus', 'drives': [], 'needs': [], 'repacks_was': None,
                 'torrent': {'client': 'transmission', 'url': 'http://127.0.0.1:9091',
                             'configured': False, 'download_dir': '/d/dl', 'error': None}}
        with patch_gui('cli_json', lambda *a, **k: None), \
                patch_gui('save_config', saved.append), \
                mock.patch.object(w, 'set_appearance'):
            w.open_setup()
            st = w.setup
            st.set_facts(facts, '')
            self.assertIs(st.fork.currentData(), True)          # a client answers: picked
            st.fork.group.button(st.fork.findData(False)).click()
            self.assertEqual([k for k, _n in st.steps], ['play', 'look', 'services'])
            st._set_folder('/g/Games')
            u, _opts = st.answers_now()
            self.assertIs(u[('repacks', 'enabled')], False)
            self.assertFalse({('install', 'scan_dir'), ('install', 'base'),
                              ('torrent', 'client')} & set(u))
            st._skip()
        self.assertEqual(saved, [])                         # Skip keeps nothing (w-15)
        self.assertEqual(w.current(), w.HOME)

    def test_setup_preview_writes_no_prefs(self):
        w = self.win
        with mock.patch.object(type(w.prefs), 'save') as save:
            w.setup.preview.emit({'theme': 'dawn'})
        save.assert_not_called()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Prefs(unittest.TestCase):
    def test_bad_tile_value_doesnt_stop_start_up(self):
        from nexus.gui import prefs
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'library.json'
            for raw, want in (('"big"', prefs.TILE_W), ('9999', 260), ('null', prefs.TILE_W)):
                f.write_text(f'{{"tile": {raw}}}')
                with mock.patch.object(prefs.LibraryPrefs, 'PATH', f):
                    self.assertEqual(prefs.LibraryPrefs().tile, want, raw)


@unittest.skipIf(nx is None, "PyQt6 not available")
class DamagedPrefs(unittest.TestCase):
    """w-291: a damaged library.json is set aside, never saved over."""

    def setUp(self):
        from nexus.gui import prefs
        self.L = prefs.LibraryPrefs
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.f = self.dir / 'library.json'
        for name, value in (('PATH', self.f), ('rescued', None)):
            p = mock.patch.object(self.L, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _kept(self):
        return [p for p in self.dir.iterdir() if '.corrupt-' in p.name]

    def _saved(self):
        p = self.L()
        p.favorites = {'a', 'b'}
        p.add_collection('Couch')
        p.save()
        return self.f.read_bytes()

    def test_the_copy_from_the_last_start_comes_back(self):
        good = self._saved()
        self.L()                                        # a start: keeps its copy
        for bad in (good[:len(good) // 2], b'', b'[1]', b'\xff\xfe\x00'):
            with self.subTest(bad=bad[:8]):
                self.L.rescued = None
                self.f.write_bytes(bad)
                p = self.L()
                self.assertEqual((p.favorites, list(p.collections)), ({'a', 'b'}, ['Couch']))
                kept = self.L.rescued['kept']
                self.assertTrue(self.L.rescued['restored'])
                self.assertEqual(kept.read_bytes(), bad)
                again = self.L()                        # start-up reads it twice
                self.assertEqual(again.favorites, {'a', 'b'})
                again.save()
                self.assertEqual(kept.read_bytes(), bad)
                kept.unlink()

    def test_without_a_copy_the_damaged_file_is_still_kept(self):
        self.f.write_bytes(b'{"favorites": ["a"')
        p = self.L()
        self.assertEqual(p.favorites, set())
        self.assertTrue(p.setup_done)                   # not a first run: setup stays away
        self.assertFalse(self.L.rescued['restored'])
        p.save()
        self.assertEqual([k.read_bytes() for k in self._kept()], [b'{"favorites": ["a"'])
        self.assertTrue(self.L().setup_done)

    def test_a_missing_file_is_a_fresh_start(self):
        self._saved()
        self.L()
        self.f.unlink()
        self.assertEqual(self.L().favorites, set())
        self.assertIsNone(self.L.rescued)
        self.assertEqual(self._kept(), [])

    def test_a_file_that_cannot_be_moved_is_not_written_over(self):
        self.f.write_bytes(b'{oops')
        from nexus.gui import prefs
        with mock.patch.object(prefs.platform, 'replace', side_effect=PermissionError("locked")), \
                mock.patch('sys.stderr'):
            self.L()
        self.assertEqual(self.f.read_bytes(), b'{oops')
        self.assertIsNone(self.L.rescued['kept'])

    def test_odd_lists_do_not_stop_start_up(self):
        self.f.write_text('{"favorites": null, "hidden": [1, "x", ["y"]]}')
        p = self.L()
        self.assertEqual((p.favorites, p.hidden), (set(), {'x'}))


if __name__ == '__main__':
    unittest.main()


def tearDownModule():
    if nx is not None:
        check_no_leaked_windows()
