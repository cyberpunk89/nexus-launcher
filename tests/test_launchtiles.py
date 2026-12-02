"""Launch tiles (w-182): which launch settings a game page and the base
profile show, gated by this PC and by what the game has. launchtiles is
pure; the folder scan and PCGamingWiki parsing are checked here too."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import compat, launchtiles as LT, tips  # noqa: E402

TOOLS = {'gamescope': True, 'mangohud': True, 'game-performance': True, 'gamemoderun': False,
         'lsfg': True, 'vkbasalt': False}


def pc(**kw):
    """An RDNA 4 desktop on Wayland (niri), no HDR display."""
    out = {'amd': True, 'nvidia': False, 'intel': False, 'gen': 'rdna4', 'rt': True,
           'hdr': False, 'wayland': True, 'niri': True, 'kde': False, 'ntsync': True,
           'fsr4': True, 'rdna3': False, 'rdna4': True, 'hybrid': False,
           'tools': dict(TOOLS), 'pkg': {}, 'detected': {}, 'overrides': {}}
    out.update(kw)
    return out


def game(**kw):
    return {'rt': False, 'hdr': False, 'frame_gen': False, 'upscalers': [],
            'dlls': {'dlss': None, 'fsr': None, 'xess': None, 'optiscaler': None}, **kw}


def prof(env=(), wrappers=()):
    return {'env': [list(e) for e in env], 'wrappers': list(wrappers), 'args': []}


def flat(cats):
    return {t['key']: t for c in cats for t in c['tiles']}


class Gate(unittest.TestCase):
    def test_irrelevance_port(self):
        # protongen src/lib/util.ts irrelevance(): the same reasons, the same order.
        nothing = {k: False for k in ('nvidia', 'amd', 'intel', 'wayland', 'kde', 'ntsync',
                                      'hdr', 'fsr4', 'rdna3', 'rdna4')}
        table = [
            ('nvidia', [], 'needs NVIDIA GPU'), ('amd', [], 'needs AMD GPU'),
            ('intel', [], 'needs Intel GPU'), ('NVIDIA', [], 'needs NVIDIA GPU'),
            (None, ['wayland'], 'needs Wayland session'), (None, ['kde'], 'needs KDE Plasma'),
            (None, ['ntsync'], 'needs /dev/ntsync'), (None, ['hdr'], 'needs HDR display'),
            (None, ['fsr4'], 'needs an RDNA3/RDNA4 GPU (FSR upgrades)'),
            (None, ['rdna3'], 'RDNA3-only'), (None, ['rdna4'], 'RDNA4-only'),
            ('any', ['future-tag'], None), (None, [], None),
            ('amd', ['wayland'], 'needs AMD GPU'),
        ]
        for gpu, needs, want in table:
            with self.subTest(gpu=gpu, needs=needs):
                self.assertEqual(LT.irrelevance(nothing, gpu, needs), want)
        self.assertIsNone(LT.irrelevance({**nothing, 'amd': True, 'fsr4': True, 'rdna4': True},
                                         'amd', ['fsr4', 'rdna4']))

    def test_vkbasalt_layer_name(self):
        """vkBasalt's meson installs its layer as vkBasalt.json (layer
        VK_LAYER_VKBASALT_post_processing, turned on by ENABLE_VKBASALT=1):
        looked for first; the other names are fallbacks."""
        self.assertEqual(tips.VKBASALT_LAYERS[0], 'vkBasalt.json')
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(tips, '_LAYER_DIRS', (d,)):
                self.assertFalse(tips._vulkan_layer(*tips.VKBASALT_LAYERS))
                (Path(d) / 'vkBasalt.json').write_text('{}')
                self.assertTrue(tips._vulkan_layer(*tips.VKBASALT_LAYERS))
        self.assertEqual(next(t for t in LT.TILES if t[0] == 'vkbasalt')[4], ('ENABLE_VKBASALT',))


class Catalog(unittest.TestCase):
    def test_every_addable_variable_has_a_label(self):
        """Every variable Add offers (the bundled catalog, debug ones aside)
        has a written label, never a cut help line ("Set 0") or its name."""
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(LT, 'USER_PARAMS', Path(d) / 'none.toml'):
            raw = {str(e['key']): e for e in LT.load_params()['env']}
            entries = LT.catalog(None)
        self.assertGreater(len(entries), 80)
        missing = [e['key'] for e in entries
                   if e['key'] not in LT.LABELS and not raw[e['key']].get('label')]
        self.assertEqual(missing, [])
        for e in entries:
            with self.subTest(key=e['key']):
                self.assertLessEqual(len(e['label']), 40)
                self.assertFalse(e['label'].endswith((',', ' if it gets')), e['label'])
        labels = {e['key']: e['label'] for e in entries}
        self.assertEqual(labels['DXVK_CONFIG'], "DXVK options")
        self.assertNotEqual(labels['LSFGVK_OVERRIDE_PRESENT_MODE'], "Set 0")

    def test_bundled_and_user_override(self):
        keys = [c['key'] for c in LT.catalog(None)]
        self.assertIn('PROTON_ENABLE_WAYLAND', keys)
        with tempfile.TemporaryDirectory() as d:
            user = Path(d) / 'params.toml'
            user.write_text('[[env]]\nkey = "MINE"\ncategory = "Audio"\nhelp = "Mine"\n'
                            'values = ["1"]\ndefault_value = "1"\n')
            with mock.patch.object(LT, 'USER_PARAMS', user):
                self.assertEqual([c['key'] for c in LT.catalog(None)], ['MINE'])
                c = LT.catalog(None)[0]
                self.assertEqual((c['category'], c['help'], c['values'], c['default']),
                                 ('input', 'Mine', ['1'], '1'))
            user.write_text('not = [valid')
            with mock.patch.object(LT, 'USER_PARAMS', user):
                self.assertIn('PROTON_ENABLE_WAYLAND', [c['key'] for c in LT.catalog(None)])

    def test_debug_never_listed(self):
        keys = {c['key'] for c in LT.catalog(None)}
        for k in ('PROTON_LOG', 'WINEDEBUG', 'DXVK_LOG_LEVEL', 'VKD3D_DEBUG'):
            self.assertNotIn(k, keys)
        self.assertEqual(LT.catalog(None, category='debug'), [])

    def test_category_map(self):
        by = {c['key']: c for c in LT.catalog(None)}
        self.assertEqual(by['VKD3D_CONFIG']['category'], 'raytracing')
        self.assertEqual(by['PROTON_ENABLE_WAYLAND']['category'], 'display')
        self.assertEqual(by['PROTON_FSR4_UPGRADE']['category'], 'upscaling')
        self.assertEqual(by['DXVK_FRAME_RATE']['category'], 'performance')
        self.assertEqual(by['MANGOHUD_CONFIG']['category'], 'overlays')
        self.assertEqual(by['WINEDLLOVERRIDES']['category'], 'fixes')
        self.assertEqual(by['PROTON_EAC_RUNTIME']['risks'], ['anti-cheat'])
        self.assertIn('anti-cheat', by['PROTON_DXVK_GPLASYNC']['risks'])
        self.assertEqual(by['PROTON_FSR4_UPGRADE']['tile'], 'upscaling')
        self.assertEqual({c['category'] for c in LT.catalog(None)} - set(LT.CATEGORY_IDS), set())
        # Gated by this PC: NVIDIA-only variables aren't offered on an AMD machine.
        self.assertNotIn('PROTON_DLSS_UPGRADE', {c['key'] for c in LT.catalog(pc())})
        self.assertIn('PROTON_DLSS_UPGRADE', {c['key'] for c in LT.catalog(None)})
        self.assertEqual({c['category'] for c in LT.catalog(pc(), category='display')},
                         {'display'})
        self.assertIn('PROTON_ENABLE_WAYLAND',
                      {c['key'] for c in LT.catalog(pc(), query='wayland')})


class Tiles(unittest.TestCase):
    def test_registry_covers_perf_state_keys(self):
        from nexus.cli import launchprofile
        keys = set(launchprofile.perf_state(None)) | {'lsfg'}
        self.assertEqual(keys - set(LT.PERF_TILE), set())
        tile_keys = {t[0] for t in LT.TILES}
        self.assertLessEqual(set(LT.PERF_TILE.values()), tile_keys)

    def test_categories_in_order_with_their_tiles(self):
        cats = LT.tiles(pc(), game(), prof(), None)
        self.assertEqual([c['id'] for c in cats], list(LT.CATEGORY_IDS))
        t = flat(cats)
        for key in ('hdr', 'gamescope', 'wayland', 'upscaling', 'framegen', 'dlss', 'rt',
                    'framecap', 'power', 'ntsync', 'mangohud', 'vkbasalt', 'no_hidraw'):
            self.assertIn(key, t)
        self.assertEqual(next(c for c in cats if c['id'] == 'debug')['tiles'], [])
        self.assertEqual(set(t['framecap']), {'key', 'label', 'on', 'value', 'state', 'owner',
                                              'deep', 'reason', 'keys'})

    def test_values_read_from_the_profile(self):
        p = prof([['DXVK_FRAME_RATE', '60'], ['VKD3D_FRAME_RATE', '60'],
                  ['PROTON_FSR4_UPGRADE', '1'], ['VKD3D_CONFIG', 'dxr11,dxr'],
                  ['WINEDLLOVERRIDES', 'dxgi=n,b']],
                 ['gamescope', '-W', '2560', '-H', '1440', '-r', '144', '--',
                  'game-performance', 'strangle', '60', 'mangohud'])
        t = flat(LT.tiles(pc(), game(), p, None))
        self.assertEqual((t['framecap']['on'], t['framecap']['value']), (True, '60'))
        self.assertEqual(t['upscaling']['value'], 'fsr4')
        self.assertTrue(t['rt']['on'] and t['mangohud']['on'] and t['gamescope']['on'])
        self.assertEqual(t['gamescope']['value'], '2560x1440@144')
        self.assertEqual(t['power']['value'], 'game-performance')
        self.assertEqual((t['ntsync']['on'], t['ntsync']['value']), (True, 'default'))
        # A wrapper and a variable no tile owns get tiles of their own.
        self.assertEqual(t['strangle']['value'], '60')
        self.assertEqual(t['WINEDLLOVERRIDES']['value'], 'dxgi=n,b')
        fixes = next(c for c in LT.tiles(pc(), game(), p, None) if c['id'] == 'fixes')
        self.assertIn('WINEDLLOVERRIDES', [x['key'] for x in fixes['tiles']])
        self.assertEqual(t['ntsync']['deep'], None)
        self.assertEqual(t['framecap']['deep'], 'framecap')
        off = flat(LT.tiles(pc(), game(), prof([['PROTON_NO_NTSYNC', '1']]), None))
        self.assertEqual((off['ntsync']['on'], off['ntsync']['value']), (False, None))


class States(unittest.TestCase):
    def test_categories_board_table(self):
        g = game(rt=True, hdr=True, frame_gen=True, upscalers=['fsr', 'dlss'])
        p = prof([['PROTON_DLSS_UPGRADE', '1']], ['gamemoderun'])
        t = flat(LT.tiles(pc(), g, p, None))
        # Suggested: the game has it and this PC runs it.
        for key in ('rt', 'upscaling', 'framegen', 'wayland'):
            self.assertEqual(t[key]['state'], 'suggested', key)
        self.assertEqual(t['rt']['reason'], {'game': 'Has ray tracing (PCGamingWiki)',
                                             'pc': 'Your GPU runs ray tracing'})
        # Set but not for this PC: DLSS on AMD; kept, does nothing.
        self.assertEqual(t['dlss']['state'], 'not_here')
        self.assertEqual(t['dlss']['reason']['pc'], 'needs NVIDIA GPU')
        # Breaks the launch: a wrapper that isn't installed.
        self.assertEqual(t['power']['state'], 'breaks')
        # Hidden: this PC can't run it and it isn't set (HDR without an HDR display).
        self.assertEqual(t['hdr']['state'], 'hidden')
        self.assertEqual(t['vkbasalt']['state'], 'hidden')
        # Overlays are taste: never suggested.
        self.assertEqual(t['mangohud']['state'], 'shown')
        self.assertTrue(flat(LT.tiles(pc(hdr=True), g, p, None))['hdr']['state'] == 'suggested')
        # No game facts: nothing is suggested from the game side.
        t = flat(LT.tiles(pc(), None, prof(), None))
        self.assertEqual((t['rt']['state'], t['upscaling']['state']), ('shown', 'shown'))

    def test_proton_use_ntsync_folds_into_the_ntsync_tile(self):
        """w-186 review 9: the old PROTON_USE_NTSYNC is the NTSYNC tile's,
        flagged (Proton 11 doesn't read it), never a tile of its own."""
        self.assertIn('PROTON_USE_NTSYNC', next(t for t in LT.TILES if t[0] == 'ntsync')[4])
        cats = LT.tiles(pc(), None, prof([['PROTON_USE_NTSYNC', '1']]), None, scope='base')
        t = flat(cats)
        self.assertNotIn('PROTON_USE_NTSYNC', t)
        self.assertEqual(t['ntsync']['legacy'], ['PROTON_USE_NTSYNC'])
        self.assertEqual((t['ntsync']['on'], t['ntsync']['owner']), (True, 'base'))
        self.assertNotIn('legacy', flat(LT.tiles(pc(), None, prof(), None))['ntsync'])

    def test_base_scope_suggests_on_this_pc_alone(self):
        t = flat(LT.tiles(pc(), None, prof(), None, scope='base'))
        self.assertEqual((t['upscaling']['state'], t['power']['state'], t['rt']['state']),
                         ('suggested', 'suggested', 'shown'))
        self.assertEqual(t['upscaling']['reason'], {'game': None, 'pc': 'RDNA 3/4 GPU'})
        # No FSR 4 here: the base offers no upscaler (OptiScaler is per game, w-186).
        t = flat(LT.tiles(pc(fsr4=False), None, prof(), None, scope='base'))
        self.assertEqual(t['upscaling']['state'], 'hidden')
        self.assertNotEqual(flat(LT.tiles(pc(fsr4=False), None, prof(), None))['upscaling']
                            ['state'], 'hidden')

    def test_owner_follows_the_changes(self):
        p = prof([['PROTON_FSR4_UPGRADE', '1'], ['DXVK_FRAME_RATE', '60']], ['mangohud'])
        ch = {'follow': True, 'rev': 1, 'env': [['DXVK_FRAME_RATE', '60']]}
        t = flat(LT.tiles(pc(), game(), p, ch))
        self.assertEqual((t['framecap']['owner'], t['upscaling']['owner'],
                          t['mangohud']['owner'], t['hdr']['owner']),
                         ('game', 'base', 'base', None))
        t = flat(LT.tiles(pc(), game(), p, None))                 # not following: its own
        self.assertEqual(t['upscaling']['owner'], 'game')
        t = flat(LT.tiles(pc(), None, p, None, scope='base'))
        self.assertEqual(t['framecap']['owner'], 'base')

    def test_empty_group_collapses_to_one_line(self):
        cats = {c['id']: c for c in LT.tiles(pc(tools={}), game(), prof(), None)}
        self.assertIsNone(cats['performance']['collapsed'])
        self.assertTrue(cats['fixes']['collapsed'])
        self.assertTrue(cats['debug']['collapsed'])
        self.assertTrue(cats['overlays']['collapsed'])      # nothing installed, nothing set


PCGW_TECH = """{{Video
|hdr                        = limited
|upscaling                  = true
|upscaling tech             = DLSS 4, FSR 2.1, FSR 4, XeSS 1.3, MetalFX
|framegen                   = true
|framegen tech              = DLSS FG, fsr fg
|ray tracing                = true
}}
"""


class GameFacts(unittest.TestCase):
    def test_pcgw_tech_lists(self):
        info = compat.parse_pcgw(PCGW_TECH)
        self.assertEqual(info['upscaling_tech'], ['DLSS 4', 'FSR 2.1', 'FSR 4', 'XeSS 1.3',
                                                  'MetalFX'])
        self.assertEqual(info['framegen_tech'], ['DLSS FG', 'fsr fg'])
        self.assertEqual(info['support']['Frame generation'], 'true')
        gf = LT.game_facts(info, {'dlss': None, 'fsr': None, 'xess': '/g/libxess.dll',
                                  'optiscaler': None})
        self.assertEqual((gf['rt'], gf['hdr'], gf['frame_gen']), (True, True, True))
        self.assertEqual(gf['upscalers'], ['dlss', 'fsr', 'xess', 'metalfx'])
        self.assertEqual(LT.game_facts(None, {})['upscalers'], [])
        self.assertIsNone(LT.game_facts(None, {})['rt'])
        # A cache from before the tech lists is refetched (served if offline).
        self.assertFalse(compat.pcgw_valid({'support': {}, 'apis': [], 'fixes': []}))
        self.assertTrue(compat.pcgw_valid(info))

    def test_cached_pcgw_never_fetches(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(compat, 'CACHE_DIR', Path(d)), \
                mock.patch.object(compat.net, 'get', side_effect=AssertionError('network')):
            self.assertIsNone(compat.pcgw_cached(570))
            (Path(d) / 'pcgw').mkdir()
            (Path(d) / 'pcgw' / '570.json').write_text(json.dumps({'support': {'HDR': 'true'}}))
            self.assertEqual(compat.pcgw_cached(570), {'support': {'HDR': 'true'}})

    def test_dll_scan_bounded(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'bin/x64').mkdir(parents=True)
            (root / 'bin/x64/nvngx_dlss.dll').write_bytes(b'')
            (root / 'amd_fidelityfx_dx12.dll').write_bytes(b'')
            (root / 'OptiScaler.ini').write_text('')
            deep = root / 'a/b/c/d'
            deep.mkdir(parents=True)
            (deep / 'libxess.dll').write_bytes(b'')                 # depth 4: not looked at
            got = tips.scan_game_dlls(root)
            self.assertEqual(Path(got['dlss']).name, 'nvngx_dlss.dll')
            self.assertEqual(Path(got['fsr']).name, 'amd_fidelityfx_dx12.dll')
            self.assertEqual(Path(got['optiscaler']).name, 'OptiScaler.ini')
            self.assertIsNone(got['xess'])
            for i in range(30):
                (root / f'f{i}').write_bytes(b'')
            self.assertIsNone(tips.scan_game_dlls(root, max_entries=10)['dlss'])
            self.assertEqual(tips.scan_game_dlls(root / 'missing'),
                             {'dlss': None, 'fsr': None, 'xess': None, 'optiscaler': None})


if __name__ == '__main__':
    unittest.main()
