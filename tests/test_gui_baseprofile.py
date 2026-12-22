"""Settings › Playing › Base launch profile (w-186): auto-save as debounced
CLI jobs, the eight groups with scope Base, This PC and its corrections,
new games and Apply base to all, and the Windows edition showing none of it."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('NEXUS_NO_GAMEPAD', '1')
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests.oskind import linux_only  # noqa: E402
from nexus import launchtiles  # noqa: E402
from nexus.cli import launchprofile as lp  # noqa: E402

try:
    from PyQt6.QtCore import QCoreApplication, QEvent, Qt
    from PyQt6.QtWidgets import QApplication, QWidget
    _app = QApplication.instance() or QApplication([])
    from nexus import gui as nx
    from nexus.gui import baseprofile as bp
    from nexus.gui import launchpanel as lpanel
except ImportError:
    nx = None

AMD = {'amd': True, 'nvidia': False, 'intel': False, 'gen': 'rdna4', 'hdr': True,
       'wayland': True, 'niri': True, 'kde': False, 'ntsync': True, 'fsr4': True,
       'rdna3': False, 'rdna4': True, 'rt': True, 'hybrid': False,
       'tools': {'gamescope': True, 'mangohud': True, 'game-performance': True,
                 'gamemoderun': False, 'lsfg': True, 'vkbasalt': False, 'strangle': False},
       'pkg': {'vkbasalt': 'vkbasalt', 'strangle': 'libstrangle', 'gamescope': 'gamescope'},
       'detected': {'hdr': True, 'gen': 'rdna4'}, 'overrides': {}}
NVIDIA = {**AMD, 'amd': False, 'nvidia': True, 'gen': 'rtx', 'fsr4': False, 'rdna4': False,
          'detected': {'hdr': True, 'gen': 'rtx'}}
PROF = {'env': [['PROTON_FSR4_UPGRADE', '1']], 'wrappers': ['game-performance'], 'args': [],
        'proton': None}


def data_for(pc=AMD, prof=PROF, imported=None, counts=None, new_games=True):
    merged = {k: prof[k] for k in ('env', 'wrappers', 'args')}
    return {'profile': dict(prof), 'launch_options': lp.format_launch_options(merged),
            'rev': 3, 'imported': imported, 'new_games': new_games,
            'counts': counts or {'follow': 41, 'own_changes': 6, 'not_following': 2},
            'games': {}, 'this_pc': pc,
            'tiles': launchtiles.tiles(pc, None, merged, None, 'base')}


def by_key(cats):
    return {t['key']: t for c in cats for t in c['tiles']}


@unittest.skipIf(nx is None, "PyQt6 not available")
class Pure(unittest.TestCase):
    def test_base_ops_use_the_base_flags(self):
        info = bp.panel_info(data_for())
        ops = lpanel.base_ops(info, {'mangohud': True, 'ntsync': False})
        self.assertEqual(ops, [
            (['--base-perf', 'mangohud=on'], lpanel.BASE_TITLE, False),
            (['--base-edit', '--try-env', 'PROTON_NO_NTSYNC=1'], lpanel.BASE_TITLE, False)])
        self.assertEqual(lpanel.base_ops(info, {}), [])

    def test_steam_row_model(self):
        ok = {'ok': True, 'reason': None, 'text': '', 'suggestion': None}
        on = bp.steam_row_model({'follow': True, 'state': 'on', 'eligible': ok,
                                 'line': 'A=1 %command%', 'skipped': ['wrapper:gamemoderun']})
        self.assertEqual((on['switch'], on['on'], on['line'], on['left_out']),
                         (True, True, 'A=1 %command%', ['gamemoderun']))
        pend = bp.steam_row_model({'follow': True, 'state': 'pending-on', 'eligible': ok})
        self.assertIn("Waiting for Steam to close", pend['status'])
        off = bp.steam_row_model({'follow': True, 'state': 'pending-off', 'eligible': ok})
        self.assertFalse(off['on'])
        no = bp.steam_row_model({'follow': False, 'state': 'off', 'line': 'x', 'eligible': {
            'ok': False, 'reason': 'anticheat', 'text': 'uses EasyAntiCheat: Nexus leaves it alone',
            'suggestion': 'Try GE-Proton10-1'}})
        self.assertFalse(no['switch'])
        self.assertEqual(no['reason'], "Uses EasyAntiCheat: Nexus leaves it alone")
        self.assertEqual((no['suggestion'], no['line']), ('Try GE-Proton10-1', ''))

    def test_saved_text_counts_steam(self):
        """w-240: Steam games that follow the base count in the reach."""
        self.assertIn("reaches 43 games", bp.saved_text({'follow': 41, 'steam': 2, 'reach': 43}))

    def test_saved_text(self):
        self.assertEqual(bp.saved_text({'follow': 41}),
                         "Saved · reaches 41 games at their next launch")
        self.assertEqual(bp.saved_text({'follow': 1}),
                         "Saved · reaches 1 game at its next launch")
        self.assertEqual(bp.saved_text({'follow': 0}),
                         "Saved · no game follows it yet")

    def test_override_args(self):
        self.assertEqual(bp.override_args('hdr', 'off'), ['--this-pc-set', 'hdr=off'])
        self.assertEqual(bp.override_args('hdr', None), ['--this-pc-set', 'hdr=auto'])
        self.assertEqual(bp.override_args('gpu_gen', 'rdna3'), ['--this-pc-set', 'gpu_gen=rdna3'])

    def test_follow_flag_commands(self):
        self.assertEqual(bp.new_games_args(False), ['--base-new-games', 'off'])
        self.assertEqual(bp.new_games_args(True), ['--base-new-games', 'on'])

    def test_pc_line_and_install_command(self):
        self.assertEqual(bp.pc_line(AMD), "AMD RDNA 4 · HDR display · Wayland (niri) · ntsync · "
                                          "lsfg-vk, gamescope, MangoHud, game-performance")
        with mock.patch.object(bp.shutil, 'which', return_value='/usr/bin/pacman'):
            self.assertEqual(bp.install_command('vkbasalt'), "sudo pacman -S --needed vkbasalt")
        with mock.patch.object(bp.shutil, 'which', return_value=None):
            self.assertIn("vkbasalt", bp.install_command('vkbasalt'))

    def test_base_chips(self):
        tiles = launchtiles.tiles(AMD, None, {'env': [['PROTON_FSR4_UPGRADE', '1']],
                                              'wrappers': ['game-performance', 'mangohud'],
                                              'args': []}, None, 'base')
        shown, more, every = bp.base_chips(tiles)
        self.assertEqual(shown, ["FSR 4", "Power mode"])
        self.assertEqual(more, 1)
        self.assertEqual(every, ["FSR 4", "Power mode", "MangoHud"])
        self.assertEqual(bp.base_chips([]), ([], 0, []))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Page(unittest.TestCase):
    def setUp(self):
        self.win = QWidget()
        self.win.nav_scope = lambda: self.win
        self.win.default_focus = lambda: None
        self.win.resize(1000, 1800)
        self.p = bp.BaseProfilePage(load=False)
        self.p.setParent(self.win)
        self.p.setGeometry(0, 0, 1000, 1800)
        self.win.show()
        self.sent = []
        self.p.request.connect(lambda args, title, steam, kind:
                               self.sent.append((args, steam, kind)))
        self.addCleanup(self._gone)

    def _gone(self):
        self.win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def test_autosave_debounced(self):
        self.p.set_data(data_for())
        self.assertEqual(self.p.saved.text(), "Saved · reaches 41 games at their next launch")
        self.p.panel.set_tile('mangohud', True)
        self.p.panel.set_tile('framecap', True)
        self.assertEqual(self.sent, [])                   # waits: one job for the burst
        self.assertTrue(self.p._save_timer.isActive())
        self.assertEqual(self.p.saved.text(), "Saving…")
        self.p._save_timer.stop()
        self.p._save_timer.timeout.emit()
        self.assertEqual(self.sent, [(['--base-perf', 'mangohud=on', 'fps=60'], False, 'task')])
        # The edit shows as saved at once; the CLI's answer replaces it.
        self.assertEqual(self.p.panel.count(), 0)
        self.assertTrue(by_key(self.p.panel.info['tiles'])['mangohud']['on'])
        # A second edit while the first is on its way waits for it.
        self.p.panel.set_tile('ntsync', False)
        self.p._save_timer.stop()
        self.p._save_timer.timeout.emit()
        self.assertEqual(len(self.sent), 1)
        with mock.patch.object(bp, 'cli_json') as q:
            self.p.job_done(['--base-perf', 'mangohud=on', 'fps=60'], True)
        self.assertEqual(self.sent[-1][0], ['--base-edit', '--try-env', 'PROTON_NO_NTSYNC=1'])
        self.assertFalse(q.called)                        # still one on its way
        with mock.patch.object(bp, 'cli_json') as q:
            self.p.job_done(['--base-edit', '--try-env', 'PROTON_NO_NTSYNC=1'], True)
        self.assertEqual(q.call_args[0][0], ['--base-profile', '--json'])
        self.p.set_data(data_for(counts={'follow': 3, 'own_changes': 0, 'not_following': 0}))
        self.assertEqual(self.p.saved.text(), "Saved · reaches 3 games at their next launch")

    def test_failed_save_says_so(self):
        self.p.set_data(data_for())
        self.p.panel.set_tile('mangohud', True)
        self.p.flush()
        with mock.patch.object(bp, 'cli_json'):
            self.p.job_done(self.sent[-1][0], False, "mangohud isn't installed.")
        self.assertIn("Couldn't save", self.p.saved.text())

    def test_failed_save_keeps_the_edit(self):
        """Review 1: a failed save restores the edit, so the tile keeps its new
        state (and "Couldn't save" is true); the next save sends it again."""
        self.p.set_data(data_for())
        self.p.panel.set_tile('mangohud', True)
        self.p.flush()
        sent = self.sent[-1][0]
        self.assertEqual(self.p.panel.count(), 0)
        with mock.patch.object(bp, 'cli_json'):
            self.p.job_done(sent, False, "mangohud isn't installed.")
        self.assertEqual(len(self.sent), 1)                # no retry loop
        self.assertTrue(by_key(self.p.panel._cats())['mangohud']['on'])
        self.assertTrue(self.p.panel.tile('mangohud').tile['on'])
        self.assertEqual(self.p.panel.count(), 1)
        self.p.set_data(data_for())                        # the CLI's (unchanged) answer
        self.assertTrue(self.p.panel.tile('mangohud').tile['on'])
        self.assertIn("Couldn't save", self.p.saved.text())
        self.p.flush()
        self.assertEqual(self.sent[-1][0], ['--base-perf', 'mangohud=on'])

    def test_later_success_clears_the_failure(self):
        """Review 8."""
        self.p.set_data(data_for())
        self.p.panel.set_tile('mangohud', True)
        self.p.flush()
        with mock.patch.object(bp, 'cli_json'):
            self.p.job_done(self.sent[-1][0], False, "boom")
            self.assertIn("Couldn't save", self.p.saved.text())
            self.p.flush()
            self.p.job_done(self.sent[-1][0], True)
        self.assertNotIn("Couldn't", self.p.saved.text())

    def test_owns_only_its_own_jobs(self):
        """Review 2: the window routes only what this page sent."""
        self.p.set_data(data_for())
        self.p.new_games.setChecked(False)
        self.assertTrue(self.p.owns_base_job(['--base-new-games', 'off']))
        self.assertFalse(self.p.owns_base_job(['--base-edit', '--try-env', 'X=1']))
        with mock.patch.object(bp, 'cli_json'):
            self.p.job_done(['--base-new-games', 'off'], True)
        self.assertFalse(self.p.owns_base_job(['--base-new-games', 'off']))

    def test_duplicate_job_waits_instead_of_sticking(self):
        """Review 3: on -> off -> on while the first is still queued: the
        third would be dropped by the window as a duplicate, so it waits for
        the first and goes after it; nothing stays "in flight" for ever."""
        self.p.set_data(data_for())
        self.p.new_games.setChecked(False)
        self.p.new_games.setChecked(True)
        self.p.new_games.setChecked(False)
        self.assertEqual([a for a, _s, _k in self.sent],
                         [['--base-new-games', 'off'], ['--base-new-games', 'on']])
        with mock.patch.object(bp, 'cli_json') as q:
            self.p.job_done(['--base-new-games', 'off'], True)
            self.assertEqual(self.sent[-1][0], ['--base-new-games', 'off'])
            self.p.job_done(['--base-new-games', 'on'], True)
            self.p.job_done(['--base-new-games', 'off'], True)
        self.assertEqual(self.p._owned, [])
        self.assertTrue(q.called)
        self.assertEqual(self.p.saved.text(), "Saved · reaches 41 games at their next launch")

    def test_unstick_reloads(self):
        self.p.set_data(data_for())
        self.p.panel.set_tile('mangohud', True)
        self.p.flush()
        with mock.patch.object(bp, 'cli_json') as q:
            self.p._unstick()
        self.assertEqual(self.p._inflight, [])
        self.assertEqual(q.call_args[0][0], ['--base-profile', '--json'])

    def test_apply_all_does_not_hold_saves(self):
        """Review 4: Apply all waits for Steam; autosaves don't wait for it."""
        self.p.set_data(data_for())
        self.p._send_apply_all()
        self.assertTrue(self.p.owns_base_job(['--apply-base-all']))
        self.p.panel.set_tile('mangohud', True)
        self.p.flush()
        self.assertEqual(self.sent[-1][0], ['--base-perf', 'mangohud=on'])

    def test_apply_all_counts_plain_games_only(self):
        """Review 5."""
        d = data_for(counts={'follow': 1, 'own_changes': 0, 'not_following': 3})
        d['games'] = {'a': 'plain', 'b': 'own', 'c': 'own', 'd': 'follow'}
        self.p.set_data(d)
        asked = []
        with mock.patch.object(bp, 'ask', lambda *a, **k: asked.append(a)):
            self.p.btn_apply_all.click()
        self.assertTrue(asked[0][2].startswith("1 game without options of its own"), asked)

    def test_imported_note_got_it(self):
        self.p.set_data(data_for(imported={'from': 'protongen', 'at': '2026-11-28T10:00:00',
                                           'count': 5, 'seen': False}))
        self.assertFalse(self.p.imported.isHidden())
        self.assertIn("Imported from protongen defaults on 28 Nov", self.p.imported_text.text())
        self.p.btn_got_it.click()
        self.assertEqual(self.sent[-1][0], ['--base-seen'])
        self.assertTrue(self.p.imported.isHidden())
        self.p.set_data(data_for(imported={'from': 'protongen', 'count': 5, 'seen': True}))
        self.assertTrue(self.p.imported.isHidden())

    def test_groups_scope_base(self):
        self.p.set_data(data_for())
        panel = self.p.panel
        self.assertEqual(panel.scope, 'base')
        for w in (panel.cb_proton, panel.seg_via, panel.btn_debug, panel.btn_follow,
                  panel.btn_reset, panel.state_text):
            self.assertFalse(w.isVisibleTo(self.p), w)
        tiles = by_key(panel.info['tiles'])
        self.assertNotIn('dlss', {k for k, t in tiles.items() if t['state'] != 'hidden'})
        self.assertNotIn('PROTON_USE_OPTISCALER', tiles)
        up = next(g for g in panel.groups if g.cid == 'upscaling')
        self.assertIn("OptiScaler is set per game", up.note.text())
        self.assertIn("needs NVIDIA", up.note.text())
        # Suggestions from this PC alone, one button takes them all.
        self.assertFalse(panel.sugg.isHidden())
        self.assertTrue(panel.sugg_title.text().startswith("Detected on this PC:"))
        panel.btn_use_sugg.click()
        self.assertTrue(all(v for v in panel.edits.values()) and panel.edits)
        panel.discard()
        # The deep-dive keeps the scope: no OptiScaler on the base.
        panel.open_deep('optiscaler')
        page = panel.page
        self.assertTrue(page.seg_how.item('optiscaler').isHidden())
        self.assertEqual(page.btn_back.text(), "‹ Base profile")
        panel.pop()
        panel.open_add('variable')
        self.assertTrue(panel.page.scope_row.isHidden())
        self.assertEqual(panel.page._scope(), 'base')
        panel.pop()
        # Paste a launch line: --set-base, at once.
        panel.btn_paste.click()
        panel.page.ed_line.setText('MANGOHUD=1 %command%')
        panel.page._use_line()
        self.assertEqual(self.sent[-1][0], ['--set-base', 'MANGOHUD=1 %command%'])
        self.assertFalse(panel.line_box.isHidden())            # the line, shown

    def test_place_it_on_base(self):
        """The base's Add page places a wrapper too: --base-edit with
        --try-place, at once."""
        self.p.set_data(data_for())
        panel = self.p.panel
        panel.open_add('wrapper')
        page = panel.page
        self.assertEqual([page.cb_place.itemData(i) for i in range(page.cb_place.count())],
                         [None, 'first', 'after:game-performance', 'last'])
        page.pick(page.cb_place, 'last')
        with mock.patch('shutil.which', lambda p: '/usr/bin/' + p if p == 'nice' else None):
            page.ed_prog.setText('nice -n 5')
            page.btn_prog.click()
        self.assertEqual(self.sent[-1][0], ['--base-edit', '--try-wrapper', '/usr/bin/nice -n 5',
                                            '--try-place', 'nice=last'])

    def test_nvidia_offers_dlss(self):
        self.p.set_data(data_for(pc=NVIDIA, prof={**PROF, 'env': []}))
        tiles = by_key(self.p.panel.info['tiles'])
        self.assertNotEqual(tiles['dlss']['state'], 'hidden')
        up = next(g for g in self.p.panel.groups if g.cid == 'upscaling')
        self.assertNotIn("needs NVIDIA", up.note.text())

    def test_override_sends_this_pc_set(self):
        self.p.set_data(data_for())
        self.assertEqual(self.p.ov_hdr.itemText(0), "Detected (on)")
        self.assertEqual(self.p.ov_gpu.itemText(0), "Detected (RDNA 4)")
        self.p.ov_hdr.setCurrentIndex(self.p.ov_hdr.findData('off'))
        self.p.ov_hdr.activated.emit(self.p.ov_hdr.currentIndex())
        self.assertEqual(self.sent[-1][0], ['--this-pc-set', 'hdr=off'])
        self.p.ov_gpu.setCurrentIndex(self.p.ov_gpu.findData('rdna3'))
        self.p.ov_gpu.activated.emit(self.p.ov_gpu.currentIndex())
        self.assertEqual(self.sent[-1][0], ['--this-pc-set', 'gpu_gen=rdna3'])
        self.p.ov_hdr.setCurrentIndex(0)
        self.p.ov_hdr.activated.emit(0)
        self.assertEqual(self.sent[-1][0], ['--this-pc-set', 'hdr=auto'])
        # A correction already made shows as picked.
        pc = {**AMD, 'hdr': False, 'overrides': {'hdr': False}}
        self.p.set_data(data_for(pc=pc))
        self.assertEqual(self.p.ov_hdr.currentData(), 'off')
        # Tools: installed ones ticked, missing ones copy their install command.
        self.assertIn('vkbasalt', self.p.tool_copy)
        self.assertNotIn('gamescope', self.p.tool_copy)
        with mock.patch.object(bp.shutil, 'which', return_value='/usr/bin/pacman'):
            self.p.tool_copy['strangle'].click()
        self.assertEqual(QApplication.clipboard().text(), "sudo pacman -S --needed libstrangle")

    def test_apply_all_asks_first(self):
        self.p.set_data(data_for())
        self.assertEqual([self.p.n_follow.text(), self.p.n_own.text(), self.p.n_plain.text()],
                         ['41', '6', '2'])
        self.assertEqual(self.p.counts_box.accessibleName(),
                         "41 follow · 6 own changes · 2 not following")
        asked = []
        with mock.patch.object(bp, 'ask', lambda *a, **k: asked.append(a)):
            self.p.btn_apply_all.click()
        self.assertEqual(self.sent, [])
        self.assertEqual(len(asked), 1)
        asked[0][4]()                                         # "Apply"
        self.assertEqual(self.sent[-1], (['--apply-base-all'], True, 'task'))
        self.p.new_games.setChecked(False)
        self.assertEqual(self.sent[-1], (['--base-new-games', 'off'], False, 'task'))
        self.p.set_data(data_for(new_games=True))            # loading sends nothing
        self.assertEqual(len(self.sent), 2)

    def test_settings_never_writes_the_base_to_config(self):
        """The base is the CLI's: no page edit goes near config.toml."""
        self.p.set_data(data_for())
        with mock.patch('nexus.gui.settings.save_config', create=True) as save:
            self.p.panel.set_tile('mangohud', True)
            self.p.flush()
            self.p.new_games.setChecked(False)
        self.assertFalse(save.called)

    # Linux only: the base page exists only with launch_profiles (Linux), and
    # in the Windows VM (offscreen Qt, no fonts installed) the pad's geometry
    # walk misses "Apply base to all games" once another module's app theme
    # and a SettingsPage came first (2026-12-22, w-275's stacked footer).
    @linux_only
    def test_pad_reaches_page_controls(self):
        from nexus.gui.input import SpatialNav
        from PyQt6.QtWidgets import QLineEdit
        self.p.set_data(data_for(imported={'from': 'protongen', 'count': 5, 'seen': False}))
        self.p.ov.set_open(True, remember=False)
        QApplication.processEvents()
        nav = SpatialNav(self.win)
        _app.installEventFilter(nav)
        self.addCleanup(_app.removeEventFilter, nav)
        self.win.activateWindow()
        want = {w for w in self.p.findChildren(QWidget)
                if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus
                and not isinstance(w, QLineEdit)}
        got = _reach(self.p, self.p.default_focus())
        self.assertEqual({w for w in want if w not in got}, set())


GAMES = [
    {'appid': '10', 'name': 'Counter-Strike', 'follow': False, 'state': 'off', 'own': True,
     'eligible': {'ok': True, 'reason': None, 'text': '', 'suggestion': None}},
    {'appid': '20', 'name': 'Plain Game', 'follow': False, 'state': 'off', 'own': False,
     'eligible': {'ok': True, 'reason': None, 'text': '', 'suggestion': None}},
    {'appid': '30', 'name': 'Follower', 'follow': True, 'state': 'on', 'own': True,
     'eligible': {'ok': True, 'reason': None, 'text': '', 'suggestion': None}},
    {'appid': '40', 'name': 'Native One', 'follow': False, 'state': 'off', 'own': False,
     'eligible': {'ok': False, 'reason': 'native', 'text': 'is native', 'suggestion': None}},
]


@unittest.skipIf(nx is None, "PyQt6 not available")
class SteamCard(unittest.TestCase):
    """w-242: Settings counts the Steam games that follow and chooses them."""
    setUp = Page.setUp
    _gone = Page._gone

    def test_counts_steam_followers(self):
        self.p.set_data(data_for(counts={'follow': 4, 'steam': 2, 'reach': 6,
                                         'own_changes': 0, 'not_following': 1}))
        self.assertEqual(self.p.steam_line.text(), "Steam games: 2 follow")
        self.p.set_data(data_for())
        self.assertEqual(self.p.steam_line.text(), "Steam games: none follow yet")

    def test_choose_opens_page_in_place(self):
        asked = []
        with mock.patch.object(bp, 'cli_json', lambda args, cb, *a, **k: asked.append(args)):
            self.p.btn_choose.click()
        self.assertEqual(asked, [['--steam-base-status', 'all', '--json']])
        self.assertTrue(self.p.main.isHidden())
        self.assertFalse(self.p.chooser.isHidden())
        self.p.chooser.set_games(GAMES)
        # Ticked: followers and games with no options of their own; Native is not offered.
        ticks = self.p.chooser.ticks
        self.assertEqual(set(ticks.boxes), {'10', '20', '30'})
        self.assertEqual(set(ticks.ticked()), {'20', '30'})
        self.assertIn("Your Steam options win", ticks.boxes['10'].text())
        self.assertTrue(self.p.back_sub())                    # B closes the page first
        self.assertFalse(self.p.main.isHidden())
        self.assertTrue(self.p.chooser.isHidden())
        self.assertFalse(self.p.back_sub())

    def test_save_sends_one_on_and_one_off(self):
        self.p.chooser.set_games(GAMES)
        ticks = self.p.chooser.ticks
        self.assertTrue(self.p.chooser.btn_save.isEnabled())    # Plain Game is ticked to join
        self.assertEqual(self.p.chooser.btn_save.text(), "Save · 1 change")
        ticks.boxes['10'].setChecked(True)
        ticks.boxes['20'].setChecked(False)
        ticks.boxes['30'].setChecked(False)
        with mock.patch.object(bp, 'steam_running', lambda: True):
            self.p.chooser.btn_save.click()
        self.assertEqual([(a, st) for a, st, _k in self.sent], [
            (['--steam-base', '10', 'on'], False),
            (['--steam-base', '30', 'off'], False),
            (['--steam-base-flush'], True)])                    # behind the Steam gate
        self.assertTrue(self.p.chooser.isHidden())
        self.assertFalse(self.p.owns_base_job(['--steam-base-flush']))   # it may wait all session

    def test_pending_off_is_not_ticked_again(self):
        off = dict(GAMES[1], appid='60', name='Going Off', follow=True, state='pending-off')
        self.p.chooser.set_games([off])
        self.assertEqual(self.p.chooser.ticks.ticked(), [])
        self.assertFalse(self.p.chooser.btn_save.isEnabled())
        self.assertEqual(self.p.chooser.btn_save.text(), "Save")

    def test_save_with_steam_closed_has_no_flush(self):
        self.p.chooser.set_games(GAMES)
        self.p.chooser.ticks.boxes['10'].setChecked(True)
        with mock.patch.object(bp, 'steam_running', lambda: False):
            self.p.chooser.btn_save.click()
        self.assertEqual([a for a, _s, _k in self.sent], [['--steam-base', '10,20', 'on']])

    @linux_only
    def test_pad_reaches_choose_and_rows(self):
        from nexus.gui.input import SpatialNav
        self.p.set_data(data_for())
        QApplication.processEvents()
        nav = SpatialNav(self.win)
        _app.installEventFilter(nav)
        self.addCleanup(_app.removeEventFilter, nav)
        self.win.activateWindow()
        self.assertIn(self.p.btn_choose, _reach(self.p, self.p.default_focus()))
        self.p.open_chooser()
        self.p.chooser.set_games(GAMES)
        QApplication.processEvents()
        got = _reach(self.p, self.p.default_focus())
        self.assertEqual(self.p.default_focus(), self.p.chooser.btn_back)
        for b in list(self.p.chooser.ticks.boxes.values()) + [self.p.chooser.btn_save,
                                                               self.p.chooser.btn_cancel]:
            if b.isEnabled():
                self.assertIn(b, got, b.text())


def _reach(host, start):
    from PyQt6.QtTest import QTest
    seen, todo = set(), [start]
    while todo:
        w = todo.pop()
        if w in seen:
            continue
        seen.add(w)
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Left, Qt.Key.Key_Down, Qt.Key.Key_Up):
            w.setFocus()
            QTest.keyClick(w, key)
            f = _app.focusWidget()
            if f is not None and host.isAncestorOf(f):
                todo.append(f)
    return seen


@unittest.skipIf(nx is None, "PyQt6 not available")
class InSettings(unittest.TestCase):
    def build(self):
        from nexus.gui.settings import SettingsPage
        st = SettingsPage()
        st.resize(1280, 1160)
        self.addCleanup(st.deleteLater)
        return st

    def test_row_opens_the_page_and_back(self):
        from nexus import features
        with mock.patch.object(features, 'FEATURES', features.ALL), \
                mock.patch.object(bp, 'cli_json'):
            st = self.build()
            st.show()
            self.assertTrue(st.rows['playing.base_profile'].available)
            self.assertTrue(st.open_at('playing', 'base_profile'))
            self.assertEqual(st.current_category(), 'base')
            self.assertFalse(st.base_page.isHidden())
            self.assertTrue(st.nav_btns['playing'].isChecked())
            self.assertTrue(st.categories['playing'].isHidden())
            self.assertTrue(st.open_at('base'))
            st.base_page.crumb.click()
            self.assertEqual(st.current_category(), 'playing')
            self.assertTrue(st.base_page.isHidden())

    def test_hidden_without_launch_profiles(self):
        """The Windows edition (features.has('launch_profiles') off) shows
        none of it: no row, no page, no link."""
        from nexus import features
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            st = self.build()
        self.assertFalse(st.rows['playing.base_profile'].available)
        self.assertIsNone(st.base_page)
        self.assertFalse(st.open_at('base'))
        self.assertFalse(st.open_at('playing', 'base_profile'))
        from nexus.gui import palette
        keys = {e.key for e in palette.setting_entries(st, lambda *a: None)}
        self.assertNotIn('set:playing.base_profile', keys)


if __name__ == '__main__':
    unittest.main()
