"""Shared launch-edit helpers (w-184, w-185): MangoHud and OptiScaler fields,
the one frame limiter, lsfg-vk's environment mode, the Add checks, and the
CLI's use of them (fields in a following game's changes)."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import launchedit as le, launchtiles  # noqa: E402
from nexus.cli import launchprofile as lp  # noqa: E402


class MangoFields(unittest.TestCase):
    def test_fields_to_config(self):
        f = le.mangohud_fields('read_cfg,position=top-right,fps,frame_timing,cpu_stats,'
                               'gpu_stats,vram,fsr,toggle_hud=Shift_R+F12,no_small_font')
        self.assertEqual(f['preset'], 'custom')
        self.assertEqual(f['position'], 'top-right')
        self.assertEqual(f['stats'], ['fps', 'frame_timing', 'cpu_stats', 'gpu_stats', 'vram',
                                      'fsr'])
        self.assertEqual(f['extra'], [('no_small_font', True)])
        self.assertEqual(le.mangohud_value(f),
                         'read_cfg,position=top-right,fps,frame_timing,cpu_stats,gpu_stats,'
                         'vram,fsr,toggle_hud=Shift_R+F12,no_small_font')
        # read_cfg always first; a preset replaces the stats; the log and limit kept.
        f.update(read_cfg=True, preset='fps_only', log=True, fps_limit='120')
        self.assertEqual(le.mangohud_value(f), 'read_cfg,preset=1,position=top-right,'
                         'toggle_hud=Shift_R+F12,autostart_log=1,fps_limit=120,no_small_font')
        self.assertEqual(le.mangohud_fields(le.mangohud_value(f))['preset'], 'fps_only')

    def test_reset_field_to_base(self):
        """A following game's MangoHud change is stored per field: a later
        base edit to another field still reaches it, and dropping the field
        (Reset to base) gives the base's value back."""
        base = {'env': [['MANGOHUD_CONFIG', 'read_cfg,position=top-left,fps']],
                'wrappers': ['mangohud'], 'args': []}
        game = {'env': [['MANGOHUD_CONFIG', 'read_cfg,position=top-right,fps']],
                'wrappers': ['mangohud'], 'args': []}
        ch = lp.diff_profile(base, game)
        self.assertEqual(ch, {'fields': {'MANGOHUD_CONFIG': {'position': 'top-right'}}})
        base2 = {**base, 'env': [['MANGOHUD_CONFIG', 'read_cfg,position=top-left,fps,vram']]}
        self.assertEqual(lp.merge_profile(base2, ch)['env'],
                         [['MANGOHUD_CONFIG', 'read_cfg,position=top-right,fps,vram']])
        self.assertEqual(lp.changed_keys(ch), ['MANGOHUD_CONFIG'])
        self.assertEqual(lp.merge_profile(base2, {})['env'], base2['env'])
        # Order that fields can't say: the whole value instead.
        odd = {**game, 'env': [['MANGOHUD_CONFIG', 'fps,read_cfg,position=top-left']]}
        self.assertEqual(lp.diff_profile(base, odd),
                         {'env': [['MANGOHUD_CONFIG', 'fps,read_cfg,position=top-left']]})

    def test_preset_labels_match_mangohud(self):
        """MangoHud 0.8.5's MangoHud.conf.example: preset 1 FPS only, 2
        horizontal (one line), 3 extended, 4 high detailed. Ids stay."""
        self.assertEqual([(k, t, n) for k, t, n in le.MANGO_PRESETS],
                         [('fps_only', "FPS only", '1'), ('compact', "One line", '2'),
                          ('detailed', "Extended", '3'), ('full', "Detailed", '4'),
                          ('custom', "Custom", None)])

    def test_field_items_cover_every_page_field(self):
        """Each MangoHud page field names the MANGOHUD_CONFIG items it owns
        (its Reset to base drops those); the frame limit is Frame cap's."""
        f = le.mangohud_fields('read_cfg')
        page = set(f) - {'extra', 'fps_limit'}
        self.assertEqual(set(le.MANGO_FIELD_ITEMS), page)
        owned = [i for items in le.MANGO_FIELD_ITEMS.values() for i in items]
        self.assertEqual(len(owned), len(set(owned)))                  # one owner each
        self.assertEqual(set(owned), le._MANGO_KNOWN - {'fps_limit'})
        self.assertEqual(le.MANGO_FIELD_ITEMS['log'], ('autostart_log',))
        self.assertIn('gpu_temp', le.MANGO_FIELD_ITEMS['stats'])
        # Only the items the game overrides, and not ones already waiting.
        mine = ['position', 'fps', 'gpu_temp', 'toggle_hud']
        self.assertEqual(le.mango_reset_keys('stats', mine, []),
                         ['MANGOHUD_CONFIG.fps', 'MANGOHUD_CONFIG.gpu_temp'])
        self.assertEqual(le.mango_reset_keys('stats', mine, ['MANGOHUD_CONFIG.fps']),
                         ['MANGOHUD_CONFIG.gpu_temp'])
        self.assertEqual(le.mango_reset_keys('preset', mine, []), [])
        self.assertEqual(le.mango_reset_keys('toggle_hud', mine, []),
                         ['MANGOHUD_CONFIG.toggle_hud'])


class Limiter(unittest.TestCase):
    def test_framecap_limiter_dxvk_or_mangohud(self):
        self.assertEqual(le.frame_limit({'DXVK_FRAME_RATE': '120'}),
                         {'fps': 120, 'limiter': 'game'})
        self.assertEqual(le.frame_limit({'MANGOHUD_CONFIG': 'fps,fps_limit=90'}),
                         {'fps': 90, 'limiter': 'mangohud'})
        put, drop = le.frame_limit_env({'DXVK_FRAME_RATE': '120', 'VKD3D_FRAME_RATE': '120',
                                        'MANGOHUD_CONFIG': 'fps'}, 90, 'mangohud')
        self.assertEqual(put, {'MANGOHUD_CONFIG': 'fps,fps_limit=90'})
        self.assertEqual(drop, ['DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE'])
        put, drop = le.frame_limit_env({'MANGOHUD_CONFIG': 'fps_limit=90'}, 60, 'game')
        self.assertEqual(put, {'DXVK_FRAME_RATE': '60', 'VKD3D_FRAME_RATE': '60'})
        self.assertEqual(drop, ['MANGOHUD_CONFIG'])
        # perf_state reads both; --perf fps= keeps the limiter in use.
        prof = {'env': [['MANGOHUD_CONFIG', 'fps,fps_limit=90']], 'wrappers': ['mangohud'],
                'args': []}
        self.assertEqual(lp.perf_state(prof)['fps'], 90)
        self.assertEqual(lp.apply_perf(prof, {'fps': 60})['env'],
                         [['MANGOHUD_CONFIG', 'fps,fps_limit=60']])
        self.assertEqual(lp.apply_perf(prof, {'fps': 0})['env'], [['MANGOHUD_CONFIG', 'fps']])
        tile = {t['key']: t for c in launchtiles.tiles({}, None, prof, None)
                for t in c['tiles']}['framecap']
        self.assertEqual((tile['on'], tile['value']), (True, '90'))


class LimiterFixes(unittest.TestCase):
    def test_mangohud_limiter_reads_the_conf_first(self):
        put, _drop = le.frame_limit_env({}, 60, 'mangohud')
        self.assertEqual(put, {'MANGOHUD_CONFIG': 'read_cfg,fps_limit=60'})

    def test_one_cap_when_both_are_set(self):
        """Both caps set: --perf fps= follows the limiter frame_limit reports
        (the game layer) and drops MangoHud's, never two caps."""
        prof = {'env': [['DXVK_FRAME_RATE', '120'], ['VKD3D_FRAME_RATE', '120'],
                        ['MANGOHUD_CONFIG', 'fps,fps_limit=90']], 'wrappers': [], 'args': []}
        self.assertEqual(le.frame_limit(dict(map(tuple, prof['env'])))['limiter'], 'game')
        env = dict(map(tuple, lp.apply_perf(prof, {'fps': 60})['env']))
        self.assertEqual(env, {'DXVK_FRAME_RATE': '60', 'VKD3D_FRAME_RATE': '60',
                               'MANGOHUD_CONFIG': 'fps'})
        env = dict(map(tuple, lp.apply_perf(prof, {'fps': 0})['env']))
        self.assertEqual(env, {'MANGOHUD_CONFIG': 'fps'})


class MangoRoundTrip(unittest.TestCase):
    def test_value_fields_value_is_lossless(self):
        for value in ('preset=2,fps,gpu_stats', 'gpu_temp', 'preset=7,position=top-left',
                      'read_cfg,preset=1,cpu_temp,gpu_temp', 'fps,frame_timing,no_display',
                      'read_cfg,position=top-right,fps,toggle_hud=Shift_R+F12,autostart_log=1',
                      'fps_limit=60+30,fps'):
            with self.subTest(value=value):
                self.assertEqual(sorted(le.items(le.mangohud_value(le.mangohud_fields(value)))),
                                 sorted(le.items(value)))


@unittest.skipIf(os.name == 'nt', "wrappers are POSIX paths: launch profiles are Linux only")
class WrapperPath(unittest.TestCase):
    def test_absolute_program_must_exist(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            prog = Path(d) / 'tool'
            prog.write_text('#!/bin/sh\n')
            self.assertEqual(le.check_wrapper(f'{prog} -n 5', {}, {})['kind'], 'missing')
            prog.chmod(0o755)
            got = le.check_wrapper(f'{prog} -n 5', {}, {})
            self.assertEqual((got['kind'], got['argv']), ('other', [str(prog), '-n', '5']))
            os.environ['HOME_FOR_TEST'] = d
            got = le.check_wrapper(f'{d}/../{Path(d).name}/tool', {}, {})
            self.assertEqual(got['argv'][0], str(prog))            # normalised
        self.assertEqual(le.check_wrapper('/usr/bin/nonexist -n 5', {}, {})['kind'], 'missing')


class Opti(unittest.TestCase):
    def test_env_only(self):
        f = {'asks': 'dlss', 'use': 'fsr4', 'key': '', 'name': 'dxgi.dll',
             'extra': 'Sharpness.OverrideSharpness=true'}
        env = le.optiscaler_env(f)
        self.assertEqual(set(env), {'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_CONFIG'})
        self.assertEqual(env['PROTON_OPTISCALER_CONFIG'],
                         'Upscalers.Dx12Upscaler=fsr31;FSR.Fsr4Update=true;Spoofing.Dxgi=true;'
                         'Sharpness.OverrideSharpness=true')
        self.assertEqual(le.optiscaler_fields(env), {**f, 'fg': 'auto'})    # no key: Auto
        env = le.optiscaler_env({**f, 'name': 'd3d12.dll', 'use': 'xess', 'asks': 'fsr'})
        self.assertEqual(env['PROTON_OPTISCALER_NAME'], 'd3d12.dll')
        self.assertTrue(set(env) <= {'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                                     'PROTON_OPTISCALER_CONFIG'})

    def test_framegen_round_trip(self):
        """OptiScaler's own frame generation: one Off/On/Auto, written as
        [FrameGen] Enabled through PROTON_OPTISCALER_CONFIG; other FrameGen
        lines the user typed stay."""
        self.assertEqual([k for k, _t in le.OPTI_FG], ['false', 'true', 'auto'])
        extra = 'FrameGen.FGInput=fsrfg;Sharpness.OverrideSharpness=true'
        for fg in ('false', 'true', 'auto'):
            with self.subTest(fg=fg):
                f = {'asks': 'fsr', 'use': 'fsr31', 'key': '', 'name': 'dxgi.dll',
                     'extra': extra, 'fg': fg}
                env = le.optiscaler_env(f)
                cfg = env['PROTON_OPTISCALER_CONFIG'].split(';')
                # Auto is OptiScaler's own default: no key written.
                self.assertEqual(f'FrameGen.Enabled={fg}' in cfg, fg != 'auto')
                self.assertEqual(any(c.startswith('FrameGen.Enabled') for c in cfg),
                                 fg != 'auto')
                self.assertEqual(cfg[-2:], extra.split(';'))           # typed lines last
                self.assertEqual(le.optiscaler_fields(env), f)
        self.assertEqual(le.optiscaler_fields({'PROTON_USE_OPTISCALER': '1'})['fg'], 'auto')
        # A typed FrameGen.Enabled is the field's, not an extra line.
        got = le.optiscaler_fields({'PROTON_OPTISCALER_CONFIG': 'FrameGen.Enabled=true;A.b=1'})
        self.assertEqual((got['fg'], got['extra']), ('true', 'A.b=1'))


class Place(unittest.TestCase):
    """Where a new wrapper goes among the ones already there (w-190 Place it)."""
    SEGS = [['gamescope', '-W', '1920', '--'], ['game-performance'], ['mangohud']]

    def names(self, segs):
        return [s[0] for s in segs]

    def test_rank_default_matches_sort(self):
        for seg in (['strangle', '60'], ['prime-run'], ['gamemoderun'], ['/usr/bin/nice', '-n'],
                    ['obs-gamecapture']):
            with self.subTest(seg=seg):
                want = sorted(self.SEGS + [seg], key=lambda s: le.WRAPPER_RANK.get(
                    os.path.basename(s[0]), le.DEFAULT_WRAPPER_RANK))
                self.assertEqual(le.place_wrapper(self.SEGS, seg), want)
        self.assertEqual(le.place_wrapper([], ['mangohud']), [['mangohud']])
        self.assertEqual(self.names(self.SEGS), ['gamescope', 'game-performance', 'mangohud'])

    def test_first_after_last(self):
        nice = ['/usr/bin/nice', '-n', '5']
        self.assertEqual(self.names(le.place_wrapper(self.SEGS, nice, 'first')),
                         ['/usr/bin/nice', 'gamescope', 'game-performance', 'mangohud'])
        self.assertEqual(self.names(le.place_wrapper(self.SEGS, nice, 'last')),
                         ['gamescope', 'game-performance', 'mangohud', '/usr/bin/nice'])
        self.assertEqual(self.names(le.place_wrapper(self.SEGS, nice, 'after:gamescope')),
                         ['gamescope', '/usr/bin/nice', 'game-performance', 'mangohud'])
        # Existing wrappers keep their order, even an order of their own.
        odd = [['mangohud'], ['game-performance']]
        self.assertEqual(self.names(le.place_wrapper(odd, ['strangle'])),
                         ['mangohud', 'game-performance', 'strangle'])
        # Placed again: it moves.
        moved = le.place_wrapper(le.place_wrapper(self.SEGS, nice, 'first'), nice, 'last')
        self.assertEqual(self.names(moved)[-1], '/usr/bin/nice')
        self.assertEqual(len(moved), 4)

    def test_replace_keeps_slot(self):
        segs = le.place_wrapper(self.SEGS, ['/usr/bin/nice'], 'first')
        got = le.place_wrapper(segs, ['nice', '-n', '9'])
        self.assertEqual(got[0], ['nice', '-n', '9'])
        self.assertEqual(len(got), 4)
        got = le.place_wrapper(self.SEGS, ['mangohud', '--dlsym'])
        self.assertEqual(got[-1], ['mangohud', '--dlsym'])

    def test_missing_anchor_falls_back_to_rank(self):
        self.assertEqual(le.place_wrapper(self.SEGS, ['strangle'], 'after:pw-jack'),
                         le.place_wrapper(self.SEGS, ['strangle']))
        self.assertEqual(le.place_wrapper(self.SEGS, ['strangle'], 'sideways'),
                         le.place_wrapper(self.SEGS, ['strangle']))


class Lsfg(unittest.TestCase):
    def test_env_mode(self):
        self.assertEqual(le.lsfg_env(3, 0.75, True, '/s/Lossless.dll'),
                         {'LSFGVK_ENV': '1', 'LSFGVK_MULTIPLIER': '3', 'LSFGVK_FLOW_SCALE': '0.75',
                          'LSFGVK_PERFORMANCE_MODE': '1', 'LSFGVK_DLL_PATH': '/s/Lossless.dll'})
        self.assertEqual(le.lsfg_env(2), {'LSFGVK_ENV': '1', 'LSFGVK_MULTIPLIER': '2'})
        self.assertEqual(le.lsfg_fields(le.lsfg_env(4, 0.5)),
                         {'multiplier': 4, 'flow': 0.5, 'performance': False})
        self.assertEqual(le.lsfg_fields({}, {'multiplier': 3, 'flow_scale': 0.8}),
                         {'multiplier': 3, 'flow': 0.8, 'performance': False})

    def test_dll_from_conf(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / 'conf.toml'
            conf.write_text('version = 2\n[global]\ndll = "/games/Lossless.dll"\n')
            with mock.patch.object(lp, 'LSFG_CONF', conf):
                self.assertEqual(lp.lsfg_dll(), '/games/Lossless.dll')
            conf.write_text('version = 2\n')
            with mock.patch.object(lp, 'LSFG_CONF', conf):
                self.assertIsNone(lp.lsfg_dll())


class Check(unittest.TestCase):
    KNOWN = {'DXVK_HDR': {'label': "HDR output", 'tile': 'hdr', 'tile_label': "HDR"},
             'PROTON_DXVK_GPLASYNC': {'label': "Shader stutter fix", 'tile': None}}

    def test_board_table(self):
        for text, kind, words in (
                ('LD_PRELOAD=libhook.so', 'risky', "Add it only if you trust it"),
                ('DXVK_HDR=1', 'known', "Lands on the HDR tile"),
                ('WINEPREFIX=/x', 'refused', "Nexus sets this itself"),
                ('PROTONPATH=/x', 'refused', "Proton list"),
                ('9FPS=1', 'refused', "not starting with a digit"),
                ('protongen:v1:abc', 'refused', "Launch line"),
                ('PROTON_DXVK_GPLASYNC=1', 'ok', "Shader stutter fix"),
                ('MY_VAR=2', 'ok', "added as typed"),
                ('NOEQUALS', 'refused', "NAME=value")):
            with self.subTest(text=text):
                got = le.check_entry(text, self.KNOWN)
                self.assertEqual(got['kind'], kind)
                self.assertIn(words, got['reason'])
        self.assertEqual(le.check_entry('LD_PRELOAD=', self.KNOWN)['value'], '')

    @unittest.skipIf(os.name == 'nt', "wrappers are POSIX paths: launch profiles are Linux only")
    def test_wrapper_states(self):
        pc = {'tools': {'gamemoderun': True, 'obs-gamecapture': True, 'pw-jack': False}}
        prof = {'wrappers': ['game-performance', 'mangohud']}
        which = {'nice': '/usr/bin/nice'}.get
        for text, kind in (('gamescope -W 1', 'own_tile'), ('mangohud', 'own_tile'),
                           ('game-performance', 'in_use'), ('gamemoderun', 'known'),
                           ('obs-gamecapture', 'known'), ('pw-jack', 'missing'),
                           ('nice -n 5', 'other'), ('nope', 'missing'), ('', 'refused')):
            with self.subTest(text=text):
                self.assertEqual(le.check_wrapper(text, pc, prof, which)['kind'], kind)
        got = le.check_wrapper('nice -n 5', pc, prof, which)
        self.assertEqual(got['argv'], ['/usr/bin/nice', '-n', '5'])
        self.assertEqual(got['rank'], le.DEFAULT_WRAPPER_RANK)
        self.assertIn("Don't stack", le.check_wrapper('gamemoderun', pc, prof, which)['reason'])
        # The CLI keeps an absolute program as its own wrapper.
        p = lp.try_profile(prof, wrappers=['/usr/bin/nice -n 5'])
        self.assertIn(['/usr/bin/nice', '-n', '5'], lp.split_wrappers(p['wrappers']))


class Labels(unittest.TestCase):
    def test_catalog_vars_get_readable_labels(self):
        self.assertEqual(launchtiles.label_for('PROTON_MEDIA_FORCE_GST'), "Force GStreamer video")
        known = {e['key']: e for e in launchtiles.catalog(None)}
        for key, e in known.items():
            with self.subTest(key=key):
                self.assertNotEqual(e['label'], key)
                self.assertLessEqual(len(e['label']), 40)
        tiles = {t['key']: t for c in launchtiles.tiles(
            {}, None, {'env': [['PROTON_MEDIA_FORCE_GST', '1']]}, None) for t in c['tiles']}
        self.assertEqual(tiles['PROTON_MEDIA_FORCE_GST']['label'], "Force GStreamer video")
        self.assertEqual(launchtiles.label_for('MY_OWN_THING'), 'MY_OWN_THING')


if __name__ == '__main__':
    unittest.main()
