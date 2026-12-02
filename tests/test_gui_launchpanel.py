"""Manage › Launch tiles on the game page (w-183): the pure edit/ops logic,
the tile widget's states, the panel's groups, "Why these?" and pad reach."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('NEXUS_NO_GAMEPAD', '1')
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import launchtiles  # noqa: E402
from nexus.cli import launchprofile as lp  # noqa: E402

try:
    from PyQt6.QtCore import QCoreApplication, QEvent, Qt
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from nexus import gui as nx
    from nexus.gui import launchpanel as lpanel
except ImportError:
    nx = None

PC = {'amd': True, 'nvidia': False, 'intel': False, 'gen': 'rdna4', 'hdr': True,
      'wayland': True, 'niri': False, 'kde': True, 'ntsync': True, 'fsr4': True,
      'rdna3': False, 'rdna4': True, 'rt': True, 'hybrid': False,
      'tools': {'gamescope': True, 'mangohud': True, 'game-performance': True,
                'gamemoderun': False, 'lsfg': True, 'vkbasalt': False}}
FACTS = {'rt': True, 'hdr': True, 'frame_gen': True, 'upscalers': ['dlss', 'fsr'],
         'dlls': {}}
PROF = {'env': [['DXVK_FRAME_RATE', '120'], ['VKD3D_FRAME_RATE', '120'],
                ['PROTON_DLSS_UPGRADE', '1'], ['PROTON_MEDIA_FORCE_GST', '1']],
        'wrappers': ['game-performance', 'strangle', '60'], 'args': []}


def info_for(prof=PROF, changes=('DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE'), state='follow',
             facts=FACTS, pc=PC, lsfg=None):
    ch = {'unset': list(changes)} if state == 'follow' else None
    return {'profile': dict(prof), 'perf': lp.perf_state(prof), 'lsfg': lsfg,
            'proton': 'proton-cachyos-slr', 'proton_pinned': None,
            'protons': ['proton-cachyos-slr', 'GE-Proton10-1'], 'launch_via': 'nexus',
            'in_steam': True, 'launch_options': lp.format_launch_options(prof),
            'base': {'state': state, 'changes': list(changes), 'n_changes': len(changes),
                     'stale': False, 'base_launch_options': 'game-performance %command%',
                     'profile': {'env': [], 'wrappers': ['game-performance'], 'args': [],
                                 'proton': None}},
            'this_pc': pc, 'game_facts': facts,
            'tiles': launchtiles.tiles(pc, facts, {**prof, 'lsfg': lsfg}, ch, 'game')}


def by_key(cats):
    return {t['key']: t for c in cats for t in c['tiles']}


@unittest.skipIf(nx is None, "PyQt6 not available")
class PendingOps(unittest.TestCase):
    def test_switch_tiles_go_to_perf_env_tiles_to_keep_try(self):
        info = info_for()
        edits = {'framecap': False, 'mangohud': True, 'dlss': False, 'rt': True,
                 'PROTON_MEDIA_FORCE_GST': False}
        ops = lpanel.tile_ops('g', info, edits, steam=True)
        self.assertEqual(ops[0], (['--perf', 'g', 'fps=0', 'mangohud=on'],
                                  "Applying launch settings", True))
        args = ops[1][0]
        self.assertEqual(args[:2], ['--keep-try', 'g'])
        self.assertIn('VKD3D_CONFIG=dxr', [args[i + 1] for i, a in enumerate(args)
                                           if a == '--try-env'])
        unset = [args[i + 1] for i, a in enumerate(args) if a == '--try-unset']
        self.assertEqual(sorted(unset), ['PROTON_DLSS_UPGRADE', 'PROTON_MEDIA_FORCE_GST'])
        self.assertEqual(len(ops), 2)

    def test_no_edits_no_ops_and_wrapper_tile_unsets_program(self):
        info = info_for()
        self.assertEqual(lpanel.tile_ops('g', info, {}, False), [])
        ops = lpanel.tile_ops('g', info, {'strangle': False, 'ntsync': False}, False)
        self.assertEqual(ops, [(['--keep-try', 'g', '--try-env', 'PROTON_NO_NTSYNC=1',
                                 '--try-unset', 'strangle'], "Applying launch settings",
                                False)])

    def test_rt_keeps_other_vkd3d_items(self):
        prof = {**PROF, 'env': PROF['env'] + [['VKD3D_CONFIG', 'dxr,no_upload_hvv']]}
        info = info_for(prof)
        self.assertTrue(by_key(info['tiles'])['rt']['on'])
        ops = lpanel.tile_ops('g', info, {'rt': False}, False)
        self.assertEqual(ops[0][0], ['--keep-try', 'g', '--try-env',
                                     'VKD3D_CONFIG=no_upload_hvv'])

    def test_turning_on_uses_this_pcs_choices(self):
        info = info_for()
        spec = lpanel.tile_edit(by_key(info['tiles'])['upscaling'], True, info)
        self.assertEqual(spec['perf'], {'upscaler': 'upscaler=fsr4'})
        spec = lpanel.tile_edit(by_key(info['tiles'])['gamescope'], True, info)
        self.assertEqual(spec['perf'], {'gamescope': 'gamescope=1920x1080@60'})
        spec = lpanel.tile_edit(by_key(info['tiles'])['framegen'], True,
                                {**info, 'lsfg_dll': '/s/Lossless.dll'})
        self.assertEqual(spec['env'], {'LSFGVK_ENV': '1', 'LSFGVK_MULTIPLIER': '2',
                                       'LSFGVK_DLL_PATH': '/s/Lossless.dll'})
        self.assertEqual(spec['perf'], {})
        # An old conf.toml block goes once the tile changes; env mode from then on.
        old = info_for(lsfg={'multiplier': 3, 'flow_scale': 0.5})
        spec = lpanel.tile_edit(by_key(old['tiles'])['framegen'], False, old)
        self.assertEqual(spec['perf'], {'lsfg': 'lsfg=off'})
        spec = lpanel.tile_edit(by_key(old['tiles'])['framegen'], True, old)
        self.assertEqual(spec['env']['LSFGVK_MULTIPLIER'], '3')
        self.assertEqual(spec['env']['LSFGVK_FLOW_SCALE'], '0.5')
        # Gamescope starts at this display's mode when the panel knows it.
        disp = {**info, 'display': {'w': 2560, 'h': 1440, 'r': 165}}
        spec = lpanel.tile_edit(by_key(info['tiles'])['gamescope'], True, disp)
        self.assertEqual(spec['perf'], {'gamescope': 'gamescope=2560x1440@165'})
        nv = info_for(pc={**PC, 'fsr4': False})
        spec = lpanel.tile_edit(by_key(nv['tiles'])['upscaling'], True, nv)
        self.assertEqual(spec['perf'], {'upscaler': 'upscaler=optiscaler'})

    def test_hdr_off_drops_gamescope_hdr_too(self):
        prof = {'env': [['DXVK_HDR', '1']], 'wrappers': lp.gamescope_argv(
            {'w': 2560, 'h': 1440, 'r': 144, 'hdr': True}), 'args': []}
        info = info_for(prof, changes=())
        ops = lpanel.tile_ops('g', info, {'hdr': False}, False)
        self.assertEqual(ops[0][0], ['--perf', 'g', 'gamescope=2560x1440@144'])
        self.assertEqual(ops[1][0], ['--keep-try', 'g', '--try-unset', 'DXVK_HDR'])
        # Gamescope off as well: its own edit wins.
        ops = lpanel.tile_ops('g', info, {'hdr': False, 'gamescope': False}, False)
        self.assertEqual(ops[0][0], ['--perf', 'g', 'gamescope=off'])

    def test_edited_profile_matches_what_the_cli_writes(self):
        """The local preview of an edit (recomputed tiles) is the profile the
        CLI's --perf / --keep-try would save."""
        info = info_for()
        edits = {'framecap': False, 'mangohud': True, 'power': False, 'wayland': True,
                 'gamescope': True, 'no_hidraw': True, 'upscaling': True, 'dlss': False,
                 'rt': True, 'ntsync': False, 'strangle': False}
        ops = lpanel.tile_ops('g', info, edits, False)
        want = PROF
        for args, _t, _s in ops:
            if args[0] == '--perf':
                want = lp.apply_perf(want, lp.parse_perf_args(args[2:]))
            else:
                env = [args[i + 1] for i, a in enumerate(args) if a == '--try-env']
                unset = [args[i + 1] for i, a in enumerate(args) if a == '--try-unset']
                want = lp.try_profile(want, env, unset)
        got = lpanel.edited_profile(info, edits)
        self.assertEqual(dict(map(tuple, got['env'])), dict(map(tuple, want['env'])))
        self.assertEqual(sorted(lp.split_wrappers(got['wrappers'])),
                         sorted(lp.split_wrappers(want['wrappers'])))
        new = by_key(lpanel.edited_tiles(info, edits))
        for k, on in edits.items():
            self.assertEqual(new[k]['on'] if k in new else False, on, k)
        self.assertEqual(new['mangohud']['owner'], 'game')      # a pending edit is the game's

    def test_base_view_is_the_base_line_with_no_changes(self):
        """A pending Reset to base: the preview and later edits start from
        the base profile (its line in --show-launch), owned by the base."""
        info = info_for()
        view = lpanel.base_view(info)
        self.assertEqual(lp.format_launch_options(view['profile']),
                         'game-performance %command%')
        t = by_key(view['tiles'])
        self.assertFalse(t['framecap']['on'])
        self.assertEqual(t['power']['owner'], 'base')
        self.assertNotIn('strangle', t)
        ops = lpanel.tile_ops('g', view, {'framecap': True}, False)
        self.assertEqual(ops, [(['--perf', 'g', 'fps=60'], lpanel.TITLE, False)])

    def test_turned_off_variable_and_wrapper_tiles_stay(self):
        info = info_for()
        t = by_key(lpanel.edited_tiles(info, {'PROTON_MEDIA_FORCE_GST': False,
                                              'strangle': False}))
        self.assertFalse(t['PROTON_MEDIA_FORCE_GST']['on'])
        self.assertEqual(t['PROTON_MEDIA_FORCE_GST']['owner'], 'game')
        self.assertFalse(t['strangle']['on'])
        self.assertEqual(t['strangle']['state'], 'shown')       # no longer breaks the launch
        cats = {c['id']: [x['key'] for x in c['tiles']]
                for c in lpanel.edited_tiles(info, {'strangle': False})}
        self.assertIn('strangle', cats['performance'])

    def test_framegen_keeps_users_own_lsfg_vars(self):
        prof = {**PROF, 'env': PROF['env'] + [['LSFGVK_ENV', '1'], ['LSFGVK_MULTIPLIER', '2'],
                                              ['LSFGVK_FLOW_SCALE', '0.5'],
                                              ['LSFGVK_PACING_MODE', 'latency']]}
        info = info_for(prof)
        spec = lpanel.framegen_spec(info, {'multiplier': 3, 'flow': 1.0})
        self.assertEqual(spec['unset'], ['LSFGVK_FLOW_SCALE'])
        off = lpanel.framegen_spec(info, None)
        self.assertNotIn('LSFGVK_PACING_MODE', off['unset'])

    def test_partial_reset_previews_the_saved_order(self):
        """Resetting one wrapper previews the line merge_profile will save:
        the others keep their (placed) order, the base's comes back in its
        base slot."""
        base = {'env': [], 'wrappers': ['game-performance', 'mangohud'], 'args': []}
        game = {'env': [], 'wrappers': ['strangle', '60', 'game-performance', 'mangohud',
                                        '--dlsym'], 'args': []}
        ch = lp.diff_profile(base, game)
        self.assertEqual(ch['place']['strangle'], 'first')
        info = info_for(game, changes=('strangle', 'mangohud'))
        info['base']['profile'] = base
        got = lpanel.partial_base(info, ['mangohud'])['profile']['wrappers']
        left = {**ch, 'wrappers': [s for s in ch['wrappers'] if s[0] != 'mangohud'],
                'place': {n: w for n, w in ch['place'].items() if n != 'mangohud'}}
        self.assertEqual(got, lp.merge_profile(base, left)['wrappers'])
        self.assertEqual(got, ['strangle', '60', 'game-performance', 'mangohud'])

    def test_preview_agrees_on_one_cap(self):
        prof = {**PROF, 'env': PROF['env'] + [['MANGOHUD_CONFIG', 'fps,fps_limit=90']]}
        got = dict(map(tuple, lpanel.edited_profile(info_for(prof), {'framecap': False})['env']))
        want = dict(map(tuple, lp.apply_perf(prof, {'fps': 0})['env']))
        self.assertEqual(got, want)

    def test_page_specs_and_wrappers_join_the_ops(self):
        info = info_for()
        extra = [{'env': {'MANGOHUD_CONFIG': 'read_cfg,fps'}, 'perf': {'mangohud': 'mangohud=on'}},
                 {'wrap': {'nice': ['/usr/bin/nice', '-n', '5']}}]
        ops = lpanel.tile_ops('g', info, {'dlss': False}, False, extra)
        self.assertEqual(ops[0][0], ['--perf', 'g', 'mangohud=on'])
        self.assertEqual(ops[1][0], ['--keep-try', 'g', '--try-env', 'MANGOHUD_CONFIG=read_cfg,fps',
                                     '--try-unset', 'PROTON_DLSS_UPGRADE',
                                     '--try-wrapper', '/usr/bin/nice -n 5'])
        prof = lpanel.edited_profile(info, {}, extra)
        self.assertIn('/usr/bin/nice', prof['wrappers'])
        t = by_key(lpanel.edited_tiles(info, {}, extra))
        self.assertTrue(t['mangohud']['on'])
        self.assertEqual(t['mangohud']['owner'], 'game')

    def test_count(self):
        self.assertEqual(lpanel.count_edits({'a': True, 'b': False}), 2)


@unittest.skipIf(nx is None, "PyQt6 not available")
class TileText(unittest.TestCase):
    def test_value_lines_and_badges(self):
        info = info_for(lsfg=None)
        t = by_key(info['tiles'])
        self.assertEqual(lpanel.value_text(t['framecap']), "120 fps")
        self.assertEqual(lpanel.badge(t['framecap']), ("This game", 'game'))
        self.assertEqual(lpanel.badge(t['power']), ("Base", 'base'))
        self.assertEqual(lpanel.value_text(t['dlss']), "Needs NVIDIA GPU")
        self.assertEqual(lpanel.badge(t['dlss']), ("Not on this PC", 'warning'))
        self.assertEqual(lpanel.value_text(t['strangle']), "Game won't start")
        self.assertEqual(lpanel.badge(t['strangle']), ("Not installed", 'danger'))
        self.assertEqual(lpanel.value_text(t['rt']),
                         "Suggested · game has it, your GPU runs ray tracing")
        self.assertEqual(lpanel.value_text(t['hdr']), "Suggested · game has it, HDR display")
        self.assertEqual(lpanel.value_text(t['ntsync']), "On · default")
        self.assertEqual(lpanel.value_text(t['PROTON_MEDIA_FORCE_GST']),
                         "PROTON_MEDIA_FORCE_GST=1")
        self.assertEqual(lpanel.value_text({**t['gamescope'], 'on': True,
                                            'value': '2560x1440@144'}),
                         "2560×1440 at 144 Hz")


    def test_off_tile_shows_would_be_value(self):
        """An off tile says what turning it on would give ("Off · 2560×1440
        at 144 Hz"); a plain switch stays "Off"."""
        pc = {**PC, 'tools': {**PC['tools'], 'vkbasalt': True}}
        info = {**info_for(pc=pc), 'display': {'w': 2560, 'h': 1440, 'r': 144}}
        t = by_key(info['tiles'])
        want = {'gamescope': "2560×1440 at 144 Hz", 'vkbasalt': "sharpening",
                'framegen': "2×", 'power': "game-performance"}
        for key, idle in want.items():
            with self.subTest(key=key):
                tile = {**t[key], 'on': False, 'state': 'shown', 'reason': None}
                self.assertEqual(lpanel.idle_value(tile, info), idle)
                self.assertEqual(lpanel.value_text({**tile, 'idle': idle}),
                                 f"Off · {idle}" if idle else "Off")
        gm = {**info, 'this_pc': {**pc, 'tools': {**pc['tools'], 'game-performance': False,
                                                  'gamemoderun': True}}}
        self.assertEqual(lpanel.idle_value(t['power'], gm), "GameMode")
        for key in ('wayland', 'hdr', 'ntsync'):
            with self.subTest(key=key):
                tile = {**t[key], 'on': False, 'state': 'shown', 'reason': None, 'value': None}
                self.assertIsNone(lpanel.idle_value(tile, info))
                self.assertEqual(lpanel.value_text(tile), "Off")
        # The panel annotates its tiles, on the game page and the base page.
        for scope in ('game', 'base'):
            with self.subTest(scope=scope):
                p = lpanel.LaunchPanel(scope)
                self.addCleanup(p.deleteLater)
                p.set_info('g', info)
                self.assertEqual(p.tile('gamescope').value.text(), "Off · 2560×1440 at 144 Hz")
                self.assertEqual(p.tile('vkbasalt').value.text(), "Off · sharpening")
                self.assertEqual(p.tile('framecap').value.text(), "120 fps")   # on: its value


@unittest.skipIf(nx is None, "PyQt6 not available")
class Tile(unittest.TestCase):
    def test_states_set_properties(self):
        info = info_for()
        t = by_key(info['tiles'])
        w = lpanel.LaunchTile(t['rt'])
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.property('state'), 'suggested')
        self.assertFalse(w.switch.isChecked())
        self.assertTrue(w.deep_btn.isHidden())
        got = []
        w.toggled.connect(lambda k, on: got.append((k, on)))
        w.toggle()
        self.assertEqual(got, [('rt', True)])
        w.set_tile(t['dlss'])
        self.assertEqual(w.property('state'), 'not_here')
        self.assertEqual(w.badge.property('kind'), 'warning')
        self.assertFalse(w.badge.isHidden())
        w.set_tile(t['framecap'])
        self.assertFalse(w.deep_btn.isHidden())                 # its own focus stop
        self.assertTrue(w.deep_btn.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.assertFalse(w.switch.focusPolicy() & Qt.FocusPolicy.TabFocus)
        deep = []
        w.deep.connect(deep.append)
        w.deep_btn.click()
        self.assertEqual(deep, ['framecap'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Panel(unittest.TestCase):
    def setUp(self):
        self.p = lpanel.LaunchPanel()
        self.p.resize(560, 1400)
        self.p.show()
        self.addCleanup(self._gone)

    def _gone(self):
        self.p.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def test_groups_follow_tiles_json(self):
        info = info_for()
        self.p.set_info('g', info)
        QApplication.processEvents()
        self.assertEqual([g.cid for g in self.p.groups], list(launchtiles.CATEGORY_IDS))
        shown = {k for g in self.p.groups for k, w in g.widgets.items() if not w.isHidden()}
        want = {t['key'] for c in info['tiles'] for t in c['tiles'] if t['state'] != 'hidden'}
        self.assertEqual(shown, want)
        self.assertEqual(self.p.state_text.text(), "Starts from your base profile · 2 changes")
        self.assertFalse(self.p.btn_reset.isHidden())
        self.assertEqual(self.p.summary(), "Base + 2 changes")
        n = sum(t['state'] == 'suggested' for c in info['tiles'] for t in c['tiles'])
        self.assertEqual(self.p.sugg_title.text(),
                         f"{n} suggestion{'s' * (n != 1)} for this game on this PC")
        self.assertIn("ray tracing", self.p.sugg_facts.text())
        self.assertIn("RDNA 4", self.p.sugg_facts.text())

    def test_empty_group_one_line(self):
        self.p.set_info('g', info_for())
        debug = next(g for g in self.p.groups if g.cid == 'debug')
        self.assertTrue(debug.grid_host.isHidden())
        self.assertFalse(debug.fold.isHidden())
        self.assertIn("protongen", debug.fold_text.text())
        self.assertFalse(debug.fold.focusPolicy() & Qt.FocusPolicy.TabFocus)
        # A group with nothing set or suggested folds to one line, and opens.
        inp = next(g for g in self.p.groups if g.cid == 'input')
        self.assertTrue(inp.grid_host.isHidden())
        self.assertEqual(inp.fold_text.text(), "Plain controller input off")
        inp.fold.clicked.emit()
        self.assertFalse(inp.grid_host.isHidden())

    def test_group_stays_open_after_an_edit(self):
        prof = {**PROF, 'env': PROF['env'] + [['ENABLE_VKBASALT', '1']]}
        pc = {**PC, 'tools': {**PC['tools'], 'vkbasalt': True}}
        self.p.set_info('g', info_for(prof, changes=(), pc=pc))
        over = next(g for g in self.p.groups if g.cid == 'overlays')
        self.assertFalse(over.grid_host.isHidden())
        tile = self.p.tile('vkbasalt')
        tile.toggle()                     # off: nothing set or suggested here any more
        self.assertFalse(over.grid_host.isHidden())
        self.assertIs(self.p.tile('vkbasalt'), tile)

    def test_variable_tile_turned_off_keeps_its_widget(self):
        self.p.set_info('g', info_for())
        tile = self.p.tile('PROTON_MEDIA_FORCE_GST')
        tile.toggle()
        self.assertIs(self.p.tile('PROTON_MEDIA_FORCE_GST'), tile)
        self.assertFalse(tile.switch.isChecked())
        tile.toggle()
        self.assertEqual(self.p.count(), 0)

    def test_reset_previews_the_base(self):
        self.p.set_info('g', info_for())
        self.p.btn_reset.click()
        self.assertFalse(self.p.tile('framecap').switch.isChecked())
        self.assertIsNone(self.p.tile('strangle'))
        self.p.tile('framecap').toggle()
        self.assertEqual([a for a, _t, _s in self.p.ops('g', False)],
                         [['--reset-to-base', 'g'], ['--perf', 'g', 'fps=60']])

    def test_own_and_plain_offer_the_base(self):
        self.p.set_info('g', info_for(state='own', changes=()))
        self.assertIn("own launch options", self.p.state_text.text())
        self.assertTrue(self.p.btn_reset.isHidden())
        self.assertFalse(self.p.btn_follow.isHidden())
        self.assertEqual(self.p.summary(), "Own options")
        self.p.set_info('g', info_for(state='plain', changes=()))
        self.assertIn("Not managed yet", self.p.state_text.text())

    def test_pending_ops_and_discard(self):
        info = info_for()
        self.p.set_info('g', info)
        changed = []
        self.p.changed.connect(lambda: changed.append(1))
        self.p.tile('mangohud').toggle()
        self.p.tile('rt').toggle()
        self.assertEqual(len(changed), 2)
        self.assertEqual(self.p.count(), 2)
        self.assertTrue(self.p.tile('mangohud').switch.isChecked())
        self.assertEqual(self.p.tile('rt').property('state'), 'shown')   # recomputed locally
        self.p.tile('mangohud').toggle()                       # back: no longer a change
        self.assertEqual(self.p.count(), 1)
        self.p.btn_reset.click()
        ops = self.p.ops('g', steam=False)
        self.assertEqual(ops[0][0], ['--reset-to-base', 'g'])
        self.assertEqual(self.p.count(), 1)                    # reset drops the tile edits
        self.p.discard()
        self.assertEqual(self.p.ops('g', steam=False), [])
        self.assertFalse(self.p.tile('rt').switch.isChecked())

    def test_why_popover_lists_game_and_pc(self):
        from PyQt6.QtWidgets import QLabel, QWidget
        host = QWidget()
        host.resize(1280, 900)
        self.addCleanup(host.deleteLater)
        self.p.setParent(host)
        host.show()
        self.p.set_info('g', info_for())
        self.p.btn_why.click()
        pop = self.p.why
        self.assertTrue(pop.isVisible())
        texts = [lab.text() for lab in pop.card.findChildren(QLabel)]
        for want in ("Why these suggestions", "This game", "This PC", "Ray tracing",
                     "DLSS, FSR", "AMD · RDNA 4", "HDR on", "Wayland · KDE"):
            self.assertTrue(any(want.lower() in t.lower() for t in texts), want)
        pop.close_popover()
        self.assertFalse(pop.isVisible())

    def test_legacy_ntsync_is_flagged_and_removed_only_when_asked(self):
        """w-186 review 9: "Not used by Proton 11 · Remove"; the switch alone
        never strips PROTON_USE_NTSYNC."""
        prof = {**PROF, 'env': PROF['env'] + [['PROTON_USE_NTSYNC', '1']]}
        self.p.set_info('g', info_for(prof=prof))
        tile = self.p.tile('ntsync')
        self.assertEqual(lpanel.value_text(tile.tile), "Not used by Proton 11")
        self.assertFalse(tile.remove_btn.isHidden())
        self.assertIs(tile.nav_jump(Qt.Key.Key_Right), tile.remove_btn)
        tile.toggle()                                   # off: PROTON_NO_NTSYNC, the old one stays
        self.assertIn('PROTON_USE_NTSYNC', dict(self.p.current_profile()['env']))
        self.p.discard()
        self.p.tile('ntsync').remove_btn.click()
        self.assertNotIn('PROTON_USE_NTSYNC', dict(self.p.current_profile()['env']))
        self.assertTrue(self.p.tile('ntsync').remove_btn.isHidden())
        args = self.p.ops('g', False)[-1][0]
        self.assertIn('PROTON_USE_NTSYNC', [args[i + 1] for i, a in enumerate(args)
                                            if a == '--try-unset'])

    def test_pad_reaches_every_tile(self):
        """Arrow keys (the D-pad) from the first tile reach every tile and
        every "›" (TheatreLaunch)."""
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget
        from nexus.gui.input import SpatialNav
        win = QWidget()
        win.nav_scope = lambda: win
        win.default_focus = lambda: None
        win.resize(600, 2000)
        self.p.setParent(win)
        self.p.setGeometry(0, 0, 600, 2000)
        win.show()
        self.addCleanup(win.deleteLater)
        info = info_for()
        self.p.set_info('g', info)
        for g in self.p.groups:
            if g.fold.focusPolicy() & Qt.FocusPolicy.TabFocus and not g.fold.isHidden():
                g.fold.clicked.emit()
        QApplication.processEvents()
        nav = SpatialNav(win)
        _app.installEventFilter(nav)
        self.addCleanup(_app.removeEventFilter, nav)
        win.activateWindow()
        tiles = [w for g in self.p.groups for w in g.widgets.values() if w.isVisible()]
        want = set(tiles) | {w.deep_btn for w in tiles if w.deep_btn.isVisible()}
        # Every focus stop the arrows can reach from the first tile.
        seen, todo = set(), [tiles[0]]
        while todo:
            w = todo.pop()
            if w in seen:
                continue
            seen.add(w)
            for key in (Qt.Key.Key_Right, Qt.Key.Key_Left, Qt.Key.Key_Down, Qt.Key.Key_Up):
                w.setFocus()
                QTest.keyClick(w, key)
                f = _app.focusWidget()
                if f is not None and self.p.isAncestorOf(f):
                    todo.append(f)
        self.assertIs(tiles[0].nav_jump(Qt.Key.Key_Right) if tiles[0].deep_btn.isVisible()
                      else None, tiles[0].deep_btn if tiles[0].deep_btn.isVisible() else None)
        self.assertEqual(want - seen, set())



def _reach(host, start):
    """Every focus stop the arrow keys reach from `start` inside `host`."""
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
class Pages(unittest.TestCase):
    """The deep-dives (w-184) and Add (w-185)."""

    def setUp(self):
        from PyQt6.QtWidgets import QWidget
        self.win = QWidget()
        self.win.nav_scope = lambda: self.win
        self.win.default_focus = lambda: None
        self.win.resize(620, 1600)
        self.p = lpanel.LaunchPanel()
        self.p.setParent(self.win)
        self.p.setGeometry(0, 0, 620, 1600)
        self.win.show()
        self.ran = []
        self.p.run_now.connect(lambda args, title: self.ran.append(args))
        self.addCleanup(self._gone)

    def _gone(self):
        self.win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def open(self, name, info=None, **kw):
        self.p.set_info('g', info or info_for(**kw))
        self.p.open_deep(name)
        QApplication.processEvents()
        return self.p.page

    def test_push_pop_keeps_the_edit_and_b_pops_first(self):
        page = self.open('framecap')
        self.assertTrue(self.p.main.isHidden())
        page.pick(page.cb_fps, 90)
        self.assertEqual(self.p.count(), 1)
        self.assertIn('DXVK_FRAME_RATE=90', self.p.ops('g', False)[0][0])
        self.assertTrue(self.p.back())                        # B closes the page first
        self.assertFalse(self.p.main.isHidden())
        self.assertIs(_app.focusWidget(), self.p.tile('framecap').deep_btn)
        self.assertFalse(self.p.back())                       # then the page has nothing
        self.assertEqual(self.p.count(), 1)                   # the edit still waits
        self.assertEqual(self.p.tile('framecap').value.text(), "90 fps")

    def test_details_panel_back_sub(self):
        d = nx.DetailsPanel()
        self.addCleanup(d.deleteLater)
        self.assertFalse(d.back_sub())
        d.perf.set_info('g', info_for())
        d.perf.open_deep('power')
        self.assertTrue(d.back_sub())
        self.assertIsNone(d.perf.page)

    def test_gamescope_fields_and_niri(self):
        disp = {**info_for(), 'display': {'w': 3440, 'h': 1440, 'r': 175}}
        page = self.open('gamescope', disp)
        self.assertEqual(page.cb_size.currentData(), (3440, 1440))     # this display first
        self.assertEqual(page.cb_hz.currentData(), 175)
        page.ck_fsr.setChecked(True)
        page.pick(page.cb_render, (1920, 1080))
        page.ck_full.setChecked(True)
        page.ck_hdr.setChecked(True)
        self.assertEqual(self.p.specs['deep:gamescope']['perf'],
                         {'gamescope': 'gamescope=3440x1440@175,fsr,render=1920x1080,'
                                       'fullscreen,hdr'})
        self.assertFalse(page.ck_hdr.isHidden())
        self.p.pop()
        page = self.open('gamescope', info_for(pc={**PC, 'niri': True}))
        self.assertTrue(page.ck_hdr.isHidden())                       # hidden, never greyed
        self.assertNotIn('hdr', self.p.specs.get('deep:gamescope', {}).get('perf', {}).get(
            'gamescope', ''))

    def test_framecap_mangohud_limiter(self):
        page = self.open('framecap')
        page.seg_lim.set_current('mangohud', emit=True)
        spec = self.p.specs['deep:framecap']
        self.assertEqual(spec['env'], {'MANGOHUD_CONFIG': 'read_cfg,fps_limit=120'})
        self.assertEqual(spec['unset'], ['DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE'])
        self.assertEqual(spec['perf'], {'mangohud': 'mangohud=on'})

    def test_framegen_env_mode(self):
        info = {**info_for(lsfg={'multiplier': 3}), 'lsfg_dll': '/s/L.dll'}
        page = self.open('framegen', info)
        self.assertEqual(page.seg_mult.current(), '3')
        page.seg_mult.set_current('4', emit=True)
        page.pick(page.cb_flow, 0.5)
        page.ck_perf.setChecked(True)
        spec = self.p.specs['deep:framegen']
        self.assertEqual(spec['env'], {'LSFGVK_ENV': '1', 'LSFGVK_MULTIPLIER': '4',
                                       'LSFGVK_FLOW_SCALE': '0.5', 'LSFGVK_PERFORMANCE_MODE': '1',
                                       'LSFGVK_DLL_PATH': '/s/L.dll'})
        self.assertEqual(spec['perf'], {'lsfg': 'lsfg=off'})          # the old conf block goes

    def test_power_mode_choice(self):
        pc = {**PC, 'tools': {**PC['tools'], 'gamemoderun': True}}
        page = self.open('power', pc=pc)
        self.assertEqual(page.seg_mode.current(), 'game-performance')
        page.seg_mode.set_current('gamemoderun', emit=True)
        self.assertEqual(self.p.ops('g', False)[0][0], ['--perf', 'g', 'mode=gamemoderun'])
        self.p.pop()
        page = self.open('power')                                     # GameMode not installed
        self.assertTrue(page.seg_mode.item('gamemoderun').isHidden())

    def test_upscaling_fsr4_or_optiscaler_env_only(self):
        page = self.open('upscaling')
        self.assertTrue(page.opti.isHidden())
        page.seg_how.set_current('optiscaler', emit=True)
        self.assertFalse(page.opti.isHidden())
        page.seg_asks.set_current('dlss', emit=True)
        spec = self.p.specs['deep:upscaling']
        self.assertTrue(set(spec['env']) <= {'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                                             'PROTON_OPTISCALER_CONFIG'})
        self.assertIn('Spoofing.Dxgi=true', spec['env']['PROTON_OPTISCALER_CONFIG'])
        page.seg_how.set_current('fsr4', emit=True)
        self.assertEqual(self.p.specs['deep:upscaling']['perf'], {'upscaler': 'upscaler=fsr4'})

    def test_upscaling_framegen_spec(self):
        """OptiScaler's frame generation: Off / On / Auto, through
        PROTON_OPTISCALER_CONFIG only; a missing key reads as Auto."""
        prof = {**PROF, 'env': PROF['env'] + [['PROTON_USE_OPTISCALER', '1']]}
        prof['env'] = prof['env'] + [['PROTON_OPTISCALER_CONFIG', 'Sharpness.Override=true']]
        page = self.open('upscaling', info_for(prof))
        self.assertEqual(page.seg_fg.current(), 'auto')
        self.assertIn("lsfg-vk", page.fg_note.text())
        page.seg_asks.set_current('dlss', emit=True)           # FG untouched: no key
        cfg = self.p.specs['deep:upscaling']['env']['PROTON_OPTISCALER_CONFIG'].split(';')
        self.assertFalse([c for c in cfg if c.startswith('FrameGen')])
        self.assertIn('Sharpness.Override=true', cfg)
        page.seg_fg.set_current('false', emit=True)
        spec = self.p.specs['deep:upscaling']
        self.assertIn('FrameGen.Enabled=false', spec['env']['PROTON_OPTISCALER_CONFIG'].split(';'))
        self.assertTrue(set(spec['env']) <= {'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                                             'PROTON_OPTISCALER_CONFIG'})
        self.p.pop()
        cfg = [['PROTON_OPTISCALER_CONFIG', 'Upscalers.Dx12Upscaler=fsr31;FrameGen.Enabled=true']]
        page = self.open('upscaling', info_for({**prof, 'env': prof['env'] + cfg}))
        self.assertEqual(page.seg_fg.current(), 'true')
        self.assertNotIn('FrameGen', page.ed_extra.text())

    def test_existing_copy_warns(self):
        facts = {**FACTS, 'dlls': {'optiscaler': '/g/Game/dxgi.dll'}}
        prof = {**PROF, 'env': PROF['env'] + [['PROTON_USE_OPTISCALER', '1']]}
        page = self.open('upscaling', info_for(prof, facts=facts))
        self.assertEqual(page.seg_how.current(), 'optiscaler')
        self.assertFalse(page.warn.isHidden())
        self.assertIn('dxgi.dll', page.warn.findChildren(lpanel.QLabel)[0].text())
        page.btn_use_copy.click()
        self.assertIn('PROTON_USE_OPTISCALER', self.p.specs['deep:upscaling']['unset'])

    def test_mangohud_fields_and_base(self):
        prof = {**PROF, 'env': PROF['env'] + [['MANGOHUD_CONFIG', 'read_cfg,position=top-left']],
                'wrappers': PROF['wrappers'] + ['mangohud']}
        info = info_for(prof, changes=('MANGOHUD_CONFIG',))
        info['base']['profile'] = {'env': [['MANGOHUD_CONFIG', 'read_cfg,preset=1']],
                                   'wrappers': ['game-performance', 'mangohud'], 'args': []}
        page = self.open('mangohud', info)
        self.assertEqual(page.seg_from.current(), 'game')
        page.pos_btns['top-right'].click()
        page.stat_chips['gpu_stats'].setChecked(True)
        self.assertEqual(self.p.specs['deep:mangohud']['env'],
                         {'MANGOHUD_CONFIG': 'read_cfg,position=top-right,gpu_stats,'
                                             'toggle_hud=Shift_R+F12'})
        page.btn_reset.click()                     # Settings from: Base profile
        self.assertNotIn('deep:mangohud', self.p.specs)
        self.assertEqual(self.p.ops('g', False)[0][0], ['--reset-to-base', 'g', 'MANGOHUD_CONFIG'])
        self.assertEqual(page.seg_preset.current(), 'fps_only')       # the base's, previewed

    def test_add_variable_typed_and_catalog(self):
        self.p.set_info('g', info_for())
        self.p.btn_add.click()
        page = self.p.page
        self.assertIsInstance(page, lpanel.AddPage)
        page.ed_type.setText('9FPS=1')
        self.assertFalse(page.btn_typed.isEnabled())
        page.ed_type.setText('LD_PRELOAD=libhook.so')
        self.assertEqual(page.btn_typed.text(), "Add anyway")
        page.btn_typed.click()
        self.assertEqual(self.p.specs['add:LD_PRELOAD'], {'env': {'LD_PRELOAD': 'libhook.so'}})
        page.ed_search.setText('gstreamer')
        self.assertGreater(page.results.count(), 0)
        page.seg_scope.set_current('base', emit=True)
        page.ed_type.setText('DXVK_ASYNC=1')
        page.btn_typed.click()
        self.assertEqual(self.ran, [['--base-edit', '--try-env', 'DXVK_ASYNC=1']])

    def test_add_wrapper_and_runs_as(self):
        from unittest import mock
        pc = {**PC, 'tools': {**PC['tools'], 'obs-gamecapture': True}}
        self.p.set_info('g', info_for(pc=pc))
        self.p.open_add('wrapper')
        page = self.p.page
        with mock.patch('shutil.which', lambda p: '/usr/bin/' + p if p == 'nice' else None):
            page.ed_prog.setText('nice -n 5')
            self.assertEqual(page.btn_prog.text(), "Add anyway")
            page.btn_prog.click()
        self.assertEqual(self.p.specs['wrap:nice'], {'wrap': {'nice': ['/usr/bin/nice', '-n',
                                                                       '5']}})
        self.assertIn('/usr/bin/nice', page.runs_as.text().replace('\u200b', ''))
        self.assertIn("--try-wrapper", self.p.ops('g', False)[-1][0])

    def test_add_wrapper_place_it(self):
        """Place it: Nexus order by default, or outermost, after a wrapper
        already there, innermost; the slot rides along as --try-place."""
        from unittest import mock
        self.p.set_info('g', info_for())
        self.p.open_add('wrapper')
        page = self.p.page
        self.assertEqual([page.cb_place.itemData(i) for i in range(page.cb_place.count())],
                         [None, 'first', 'after:game-performance', 'after:strangle', 'last'])
        self.assertEqual(page.cb_place.itemText(2), "After game-performance")
        self.assertIsNone(page.cb_place.currentData())
        page.pick(page.cb_place, 'first')
        with mock.patch('shutil.which', lambda p: '/usr/bin/' + p if p == 'nice' else None):
            page.ed_prog.setText('nice -n 5')
            page.btn_prog.click()
        self.assertEqual(self.p.specs['wrap:nice'], {'wrap': {'nice': ['/usr/bin/nice', '-n',
                                                                       '5']},
                                                     'place': {'nice': 'first'}})
        args = self.p.ops('g', False)[-1][0]
        self.assertEqual(args[-4:], ['--try-wrapper', '/usr/bin/nice -n 5',
                                     '--try-place', 'nice=first'])
        self.assertEqual(self.p.current_profile()['wrappers'][:3], ['/usr/bin/nice', '-n', '5'])
        self.assertIn('after:nice', [page.cb_place.itemData(i)
                                     for i in range(page.cb_place.count())])
        self.assertIsNone(page.cb_place.currentData())        # back to Nexus order
        # Nexus order: no --try-place, rank slot.
        with mock.patch('shutil.which', lambda p: '/usr/bin/' + p if p == 'taskset' else None):
            page.ed_prog.setText('taskset -c 0')
            page.btn_prog.click()
        self.assertEqual(self.p.specs['wrap:taskset'],
                         {'wrap': {'taskset': ['/usr/bin/taskset', '-c', '0']}})
        self.assertEqual(self.p.ops('g', False)[-1][0].count('--try-place'), 1)   # nice's only

    def test_base_scope_refuses_optiscaler_and_asks_for_risky(self):
        import nexus.gui.launchpages as lpages
        asked = []
        real = lpages.ask
        lpages.ask = lambda w, title, text, yes, on_yes, danger=True: (asked.append(text),
                                                                       on_yes())
        self.addCleanup(setattr, lpages, 'ask', real)
        info = info_for()
        info['base']['counts'] = {'follow': 41}
        self.p.set_info('g', info)
        self.p.open_add('variable')
        page = self.p.page
        page.seg_scope.set_current('base', emit=True)
        page.ed_search.setText('optiscaler')
        keys = [w.text() for w in page.findChildren(lpanel.QLabel) if w.objectName() == 'RawLine']
        self.assertFalse([k for k in keys if k.startswith('PROTON_USE_OPTISCALER')])
        page.ed_type.setText('PROTON_USE_OPTISCALER=1')
        self.assertFalse(page.btn_typed.isEnabled())
        self.assertIn("this game", page.typed_check.text())
        page.ed_type.setText('LD_PRELOAD=x.so')
        page.btn_typed.click()
        self.assertEqual(len(asked), 1)
        self.assertIn("41", asked[0])
        self.assertEqual(self.ran, [['--base-edit', '--try-env', 'LD_PRELOAD=x.so']])

    def test_game_args_ask_and_use_the_pending_state(self):
        import nexus.gui.launchpages as lpages
        asked = []
        real = lpages.ask
        lpages.ask = lambda w, title, text, yes, on_yes, danger=True: (asked.append(text),
                                                                       on_yes())
        self.addCleanup(setattr, lpages, 'ask', real)
        self.p.set_info('g', info_for())
        self.p.tile('mangohud').toggle()                        # pending: mangohud on
        self.p.open_add('line')
        self.p.page.ed_args.setText('-skipintro')
        self.p.page.btn_args.click()
        self.assertEqual(len(asked), 1)
        self.assertIn("dropped", asked[0])
        line = self.ran[-1][2]
        self.assertTrue(line.endswith('mangohud %command% -skipintro'), line)

    def test_mangohud_reset_one_field(self):
        prof = {**PROF, 'env': PROF['env'] + [['MANGOHUD_CONFIG', 'read_cfg,position=top-right']],
                'wrappers': PROF['wrappers'] + ['mangohud']}
        info = info_for(prof, changes=('MANGOHUD_CONFIG',))
        info['base']['fields'] = {'MANGOHUD_CONFIG': ['position']}
        info['base']['profile'] = {'env': [['MANGOHUD_CONFIG', 'read_cfg,position=top-left']],
                                   'wrappers': ['game-performance', 'mangohud'], 'args': []}
        page = self.open('framecap', info)
        page.seg_lim.set_current('mangohud', emit=True)        # writes MANGOHUD_CONFIG too
        self.p.pop()
        page = self.open('mangohud', info)
        self.assertFalse(page.pos_reset.isHidden())
        page.pos_reset.click()
        self.assertNotIn('deep:framecap', self.p.specs)
        self.assertEqual(self.p.ops('g', False)[0][0],
                         ['--reset-to-base', 'g', 'MANGOHUD_CONFIG.position'])
        self.assertEqual(page.pos_text.text(), "Top left")

    def test_mangohud_reset_each_field(self):
        """Every MangoHud field has its own Reset to base, shown only when the
        game overrides that field (and it isn't reset already)."""
        game = 'position=top-right,fps,cpu_temp,gpu_temp,toggle_hud=F12,autostart_log=1'
        prof = {**PROF, 'env': PROF['env'] + [['MANGOHUD_CONFIG', game]],
                'wrappers': PROF['wrappers'] + ['mangohud']}

        def info(state='follow'):
            i = info_for(prof, changes=('MANGOHUD_CONFIG',), state=state)
            i['base']['fields'] = {'MANGOHUD_CONFIG': ['position', 'cpu_temp', 'gpu_temp',
                                                       'toggle_hud', 'autostart_log',
                                                       'read_cfg']}
            i['base']['profile'] = {'env': [['MANGOHUD_CONFIG', 'read_cfg,position=top-left,fps']],
                                    'wrappers': ['game-performance', 'mangohud'], 'args': []}
            return i
        page = self.open('mangohud', info())
        shown = {f for f, b in page.field_resets.items() if not b.isHidden()}
        self.assertEqual(shown, {'position', 'stats', 'toggle_hud', 'log', 'read_cfg'})
        self.assertIs(page.field_resets['position'], page.pos_reset)
        page.field_resets['toggle_hud'].click()
        self.assertEqual(self.p.ops('g', False)[0][0],
                         ['--reset-to-base', 'g', 'MANGOHUD_CONFIG.toggle_hud'])
        self.assertTrue(page.field_resets['toggle_hud'].isHidden())
        self.assertEqual(page.cb_key.currentData(), 'Shift_R+F12')      # the base's default
        page.field_resets['stats'].click()
        self.assertEqual(self.p.ops('g', False)[0][0],
                         ['--reset-to-base', 'g', 'MANGOHUD_CONFIG.toggle_hud',
                          'MANGOHUD_CONFIG.cpu_temp', 'MANGOHUD_CONFIG.gpu_temp'])
        self.assertFalse(page.stat_chips['cpu_temp'].isChecked())
        page.field_resets['log'].click()
        self.assertFalse(page.ck_log.isChecked())
        page.field_resets['read_cfg'].click()
        self.assertTrue(page.ck_cfg.isChecked())
        self.assertIn('MANGOHUD_CONFIG.read_cfg', self.p.ops('g', False)[0][0])
        self.p.pop()
        # A game with its own options has no base to go back to.
        page = self.open('mangohud', info('own'))
        self.assertEqual({f for f, b in page.field_resets.items() if not b.isHidden()}, set())
        self.p.pop()
        # Nor has the base profile itself.
        bpanel = lpanel.LaunchPanel('base')
        bpanel.setParent(self.win)
        bpanel.set_info('', info('own'))
        bpanel.open_deep('mangohud')
        self.assertEqual({f for f, b in bpanel.page.field_resets.items()
                          if b.isVisibleTo(bpanel.page)}, set())

    def test_launch_line_clear_and_args(self):
        import nexus.gui.launchpages as lpages
        asked = []
        real = lpages.ask
        lpages.ask = lambda w, title, text, yes, on_yes, danger=True: (asked.append(text),
                                                                       on_yes())
        self.addCleanup(setattr, lpages, 'ask', real)
        self.p.set_info('g', info_for())
        self.p.open_add('line')
        page = self.p.page
        page.ed_line.setText('A=1 mangohud %command% -dx12')
        page.btn_line.click()
        self.assertEqual(self.ran[-1], ['--set-launch', 'g', 'A=1 mangohud %command% -dx12'])
        self.assertIsNone(self.p.page)                               # back on the tiles
        self.p.open_add('line')
        self.p.page.btn_clear.click()
        self.assertEqual(self.ran[-1], ['--set-launch', 'g', ''])
        self.p.open_add('line')
        self.p.page.ed_args.setText('-skipintro')
        self.p.page._use_args()
        self.assertTrue(self.ran[-1][2].endswith('%command% -skipintro'))

    def test_pad_reaches_every_field(self):
        """D-pad from each page's first stop reaches every field on it."""
        from PyQt6.QtWidgets import QWidget
        from nexus.gui.input import SpatialNav
        nav = SpatialNav(self.win)
        _app.installEventFilter(nav)
        self.addCleanup(_app.removeEventFilter, nav)
        self.win.activateWindow()
        pc = {**PC, 'tools': {**PC['tools'], 'gamemoderun': True}}
        for name in ('gamescope', 'framecap', 'framegen', 'power', 'upscaling', 'mangohud'):
            with self.subTest(page=name):
                page = self.open(name, pc=pc)
                if name == 'upscaling':
                    page.seg_how.set_current('optiscaler', emit=True)
                QApplication.processEvents()
                want = {w for w in page.findChildren(QWidget)
                        if w.isVisible() and w.isEnabled()
                        and w.focusPolicy() & Qt.FocusPolicy.TabFocus
                        and not isinstance(w, lpanel.QLineEdit)}
                got = _reach(page, page.default_focus())
                self.assertEqual({w for w in want if w not in got}, set())
                self.p.pop()
        for tab in ('variable', 'wrapper', 'line'):
            with self.subTest(add=tab):
                self.p.set_info('g', info_for(pc=pc))
                self.p.open_add(tab)
                QApplication.processEvents()
                page = self.p.page
                want = {w for w in page.findChildren(QWidget)
                        if w.isVisible() and w.isEnabled()
                        and w.focusPolicy() & Qt.FocusPolicy.TabFocus
                        and not isinstance(w, lpanel.QLineEdit)}
                self.assertEqual(want - _reach(page, page.default_focus()), set())
                self.p.pop()


if __name__ == '__main__':
    unittest.main()
