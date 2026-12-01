"""Tests for nexus/tips.py recipe filtering and launch-string building."""

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import tips  # noqa: E402

RECIPES = [
    {'name': 'Any GPU', 'kind': 'profile', 'gpu': 'any', 'env': [['A', '1']], 'wrappers': []},
    {'name': 'NVIDIA only', 'kind': 'profile', 'gpu': 'nvidia', 'env': [['N', '1']]},
    {'name': 'RDNA4', 'kind': 'profile', 'gpu': 'amd', 'needs': ['rdna4'],
     'env': [['PROTON_FSR4_UPGRADE', '1']], 'wrappers': [['gamemoderun', '']]},
    {'name': 'Crash fix', 'kind': 'fix', 'gpu': 'any', 'protondb_tiers': ['bronze'],
     'env': [['X', 'y z']]},
    {'name': 'HDR', 'kind': 'profile', 'gpu': 'any', 'needs': ['hdr'], 'env': [['H', '1']]},
    {'name': 'Scope', 'kind': 'profile', 'gpu': 'any',
     'wrappers': [['gamescope', '-W 2560 -H 1440']]},
]
HW = {'gpus': [], 'vendors': ['amd'], 'hybrid': False,
      'features': {'wayland': True, 'kde': False, 'ntsync': True, 'rdna3': False,
                   'rdna4': True, 'fsr4': True}}


class Recipes(unittest.TestCase):
    def names(self, tier=None):
        with mock.patch.object(tips, 'load_recipes', return_value=(RECIPES, 'test')):
            return [r['name'] for r in tips.recipes_for(HW, tier)]

    def test_filters_by_gpu_features_and_tier(self):
        self.assertEqual(self.names(), ['Any GPU', 'RDNA4', 'HDR', 'Scope'])
        self.assertIn('Crash fix', self.names('bronze'))
        self.assertNotIn('Crash fix', self.names('platinum'))

    def test_unknown_needs_are_flagged_not_dropped(self):
        with mock.patch.object(tips, 'load_recipes', return_value=(RECIPES, 'test')):
            hdr = next(r for r in tips.recipes_for(HW) if r['name'] == 'HDR')
        self.assertEqual(hdr['needs_unverified'], ['hdr'])

    def test_launch_string(self):
        self.assertEqual(tips.recipe_launch_string(RECIPES[2]),
                         'PROTON_FSR4_UPGRADE=1 gamemoderun %command%')
        self.assertEqual(tips.recipe_launch_string(RECIPES[3]), "X='y z' %command%")
        self.assertEqual(tips.recipe_launch_string(RECIPES[5]),
                         'gamescope -W 2560 -H 1440 -- %command%')

    def test_bundled_catalog_parses(self):
        import tomllib
        data = tomllib.loads(tips.BUNDLED_RECIPES.read_text())
        self.assertGreater(len(data['recipe']), 5)

    def test_system_checks_shape(self):
        for c in tips.system_checks(HW):
            self.assertEqual(c['group'], 'Performance')
            self.assertIn(c['status'], ('ok', 'warn', 'fail', 'info'))


def _hw(vendor='amd', name='Navi 32 [Radeon RX 7800 XT]', gen='rdna3', **feat):
    gpu = {'vendor': vendor, 'name': name, 'gen': gen, 'slot': '0000:03:00.0',
           'boot_vga': True, 'integrated': False}
    features = {'wayland': True, 'kde': False, 'ntsync': True, 'rdna3': gen == 'rdna3',
                'rdna4': gen == 'rdna4', 'fsr4': gen in ('rdna3', 'rdna4'), **feat}
    return {'gpus': [gpu], 'vendors': [vendor], 'features': features, 'hybrid': False}


class ThisPc(unittest.TestCase):
    """w-182: what this PC can run, detection plus the user's corrections
    (base store `pc`), for gating launch tiles."""

    def pc(self, hw, overrides=None, which=lambda name: None, hdr_state=False):
        with mock.patch.object(tips.shutil, 'which', side_effect=which), \
                mock.patch.object(tips, '_protongen_hdr', return_value=hdr_state), \
                mock.patch.object(tips, '_run', return_value=None), \
                mock.patch.dict('os.environ', {'NIRI_SOCKET': '/run/niri.sock'}):
            return tips.this_pc(overrides, hw=hw)

    def test_overrides_beat_detection(self):
        pc = self.pc(_hw())
        self.assertEqual((pc['amd'], pc['nvidia'], pc['gen'], pc['rdna3'], pc['hdr'], pc['niri']),
                         (True, False, 'rdna3', True, False, True))
        self.assertEqual(pc['overrides'], {})
        pc = self.pc(_hw(), {'hdr': True, 'gpu_gen': 'rdna4', 'ntsync': None})
        self.assertEqual((pc['hdr'], pc['gen'], pc['rdna4'], pc['rdna3'], pc['fsr4'],
                          pc['ntsync']), (True, 'rdna4', True, False, True, True))
        self.assertEqual((pc['detected']['hdr'], pc['detected']['gen']), (False, 'rdna3'))
        self.assertEqual(pc['overrides'], {'hdr': True, 'gpu_gen': 'rdna4'})
        # protongen's own HDR switch counts as detection.
        self.assertTrue(self.pc(_hw(), hdr_state=True)['hdr'])

    def test_rt_by_gen(self):
        cases = [(_hw(gen='rdna2'), True), (_hw(gen='rdna1'), False), (_hw(gen='rdna4'), True),
                 (_hw('nvidia', 'GeForce RTX 4070', None), True),
                 (_hw('nvidia', 'GeForce GTX 1060', None), False),
                 (_hw('intel', 'Arc A770', None), True), (_hw('amd', 'Unknown', None), False)]
        for hw, rt in cases:
            with self.subTest(gpu=hw['gpus'][0]['name'], gen=hw['gpus'][0]['gen']):
                self.assertEqual(self.pc(hw)['rt'], rt)
        self.assertEqual(self.pc(_hw('nvidia', 'GeForce RTX 4070', None))['gen'], 'rtx')

    def test_tools_and_install_hints(self):
        have = {'gamescope', 'mangohud'}
        pc = self.pc(_hw(), which=lambda n: f'/usr/bin/{n}' if n in have else None)
        self.assertTrue(pc['tools']['gamescope'] and pc['tools']['mangohud'])
        self.assertFalse(pc['tools']['game-performance'])
        self.assertIn('lsfg', pc['tools'])
        self.assertIn('vkbasalt', pc['tools'])
        self.assertEqual(pc['pkg']['game-performance'], 'cachyos-settings')


if __name__ == '__main__':
    unittest.main()
