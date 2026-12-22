"""The Nexus-owned base launch profile (w-181): merging a game's own changes
over the base, diffing a profile back into changes, the base store, the
one-time protongen import and migration, following and rebuilding. All
against the sandbox home; protongen's state.toml is only ever read."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests.patching import patch_cli  # noqa: E402
from nexus import cli  # noqa: E402
from nexus.cli import launchprofile as LP  # noqa: E402

BASE = {'proton': 'GE-Proton10-1',
        'env': [['PROTON_FSR4_UPGRADE', '1'], ['MANGOHUD_CONFIG', 'fps,position=top-left']],
        'wrappers': ['game-performance', 'mangohud'], 'args': []}


class Merge(unittest.TestCase):
    def test_empty_changes_is_base(self):
        m = LP.merge_profile(BASE, {})
        self.assertEqual((m['env'], m['wrappers'], m['args'], m['proton']),
                         (BASE['env'], BASE['wrappers'], [], 'GE-Proton10-1'))
        self.assertEqual(LP.merge_profile(None, None)['env'], [])
        self.assertIn('env', LP.merge_profile({}, {}))

    def test_env_set_unset_wrapper_args(self):
        ch = {'follow': True, 'rev': 3, 'env': [['PROTON_LOG', '1'], ['PROTON_FSR4_UPGRADE', '0']],
              'unset': ['MANGOHUD_CONFIG', 'game-performance'],
              'wrappers': [['gamescope', '-W', '1920', '-H', '1080', '--']],
              'args': ['-dx11']}
        m = LP.merge_profile(BASE, ch)
        self.assertEqual(dict(m['env']), {'PROTON_FSR4_UPGRADE': '0', 'PROTON_LOG': '1'})
        self.assertEqual(m['wrappers'], ['gamescope', '-W', '1920', '-H', '1080', '--',
                                         'mangohud'])
        self.assertEqual(m['args'], ['-dx11'])
        self.assertEqual(BASE['wrappers'], ['game-performance', 'mangohud'])   # untouched

    def test_mangohud_fields_override_and_drop(self):
        ch = {'fields': {'MANGOHUD_CONFIG': {'position': 'top-right', 'fps': None,
                                             'gpu_stats': True, 'fps_limit': '60'}}}
        m = LP.merge_profile(BASE, ch)
        self.assertEqual(dict(m['env'])['MANGOHUD_CONFIG'],
                         'position=top-right,gpu_stats,fps_limit=60')
        # A field on a variable the base doesn't set creates it; dropping
        # every item drops the variable.
        m = LP.merge_profile({}, {'fields': {'VKD3D_CONFIG': {'dxr': True}}})
        self.assertEqual(m['env'], [['VKD3D_CONFIG', 'dxr']])
        m = LP.merge_profile(BASE, {'fields': {'MANGOHUD_CONFIG': {'fps': None,
                                                                   'position': None}}})
        self.assertNotIn('MANGOHUD_CONFIG', dict(m['env']))


class Diff(unittest.TestCase):
    def test_roundtrip(self):
        from tests.test_performance import PG_PROFILE
        profiles = [
            PG_PROFILE, BASE, {'env': [], 'wrappers': [], 'args': []},
            LP.apply_perf(BASE, {'fps': 60, 'mode': 'gamemoderun', 'upscaler': 'optiscaler',
                                 'gamescope': {'w': 2560, 'h': 1440, 'fsr': True}}),
            LP.try_profile(BASE, env=['A=1'], unset=['mangohud']),
            {**BASE, 'args': ['-windowed'], 'env': list(reversed(BASE['env']))},
        ]
        for base in (BASE, PG_PROFILE, {}):
            for prof in profiles:
                with self.subTest(base=base, prof=prof):
                    d = LP.diff_profile(base, prof)
                    self.assertIsNotNone(d)
                    m = LP.merge_profile(base, d)
                    self.assertEqual(dict(m['env']), dict(prof['env']))
                    self.assertEqual((m['wrappers'], m['args']),
                                     (prof['wrappers'], prof['args']))
        self.assertEqual(LP.diff_profile(BASE, LP.merge_profile(BASE, {})), {})
        self.assertEqual(LP.count_changes({}), 0)

    def test_placed_wrapper_is_a_change(self):
        """A game's own wrapper placed where rank order wouldn't put it is a
        change (`place`), so the game keeps following; rank order needs none."""
        for where, want in (('first', ['strangle', '60', 'game-performance', 'mangohud']),
                            ('last', ['game-performance', 'mangohud', 'strangle', '60'])):
            with self.subTest(where=where):
                prof = LP.try_profile(BASE, wrappers=['strangle 60'], place=[f'strangle={where}'])
                self.assertEqual(prof['wrappers'], want)
                d = LP.diff_profile(BASE, prof)
                self.assertIsNotNone(d)
                self.assertIn('strangle', d['place'])
                self.assertEqual(LP.merge_profile(BASE, d)['wrappers'], want)
                self.assertEqual(LP.changed_keys(d), ['strangle'])
        ranked = LP.try_profile(BASE, wrappers=['strangle 60'])
        self.assertEqual(ranked['wrappers'], ['game-performance', 'strangle', '60', 'mangohud'])
        self.assertNotIn('place', LP.diff_profile(BASE, ranked))
        # A later perf edit keeps the placed order instead of re-sorting it.
        prof = LP.try_profile(BASE, wrappers=['strangle 60'], place={'strangle': 'first'})
        self.assertEqual(LP.apply_perf(prof, {'gamescope': {'w': 1920, 'h': 1080}})['wrappers'],
                         ['gamescope', '-W', '1920', '-H', '1080', '--', 'strangle', '60',
                          'game-performance', 'mangohud'])

    def test_placement_anchor_placed_later(self):
        """A placement whose anchor is itself placed (or comes later in the
        list) still lands; merge(diff(line)) == line."""
        ch = {'wrappers': [['pw-jack'], ['strangle', '60']],
              'place': {'pw-jack': 'after:strangle', 'strangle': 'first'}}
        want = ['strangle', '60', 'pw-jack', 'game-performance', 'mangohud']
        self.assertEqual(LP.merge_profile(BASE, ch)['wrappers'], want)
        for line in (want, ['game-performance', 'strangle', '60', 'mangohud', 'pw-jack'],
                     ['pw-jack', 'strangle', '60', 'game-performance', 'mangohud'],
                     ['strangle', '60', 'game-performance', 'pw-jack', 'mangohud']):
            with self.subTest(line=line):
                prof = {**BASE, 'wrappers': line}
                d = LP.diff_profile(BASE, prof)
                self.assertIsNotNone(d)
                self.assertEqual(LP.merge_profile(BASE, d)['wrappers'], line)
        self.assertEqual(LP.count_changes(ch), 4)                 # a slot counts

    def test_unranked_wrappers_returns_none(self):
        # Hand-ordered: mangohud outside game-performance can't be expressed
        # as changes (merging keeps protongen's outer-to-inner order).
        prof = {**BASE, 'wrappers': ['mangohud', 'game-performance']}
        self.assertIsNone(LP.diff_profile(BASE, prof))
        # A variable the launcher owns can't be a change either.
        self.assertIsNone(LP.diff_profile(BASE, {**BASE, 'env': [['WINEPREFIX', '/x']]}))

    def test_changed_keys_and_count(self):
        ch = {'follow': True, 'rev': 1, 'env': [['A', '1']], 'unset': ['mangohud'],
              'wrappers': [['gamescope', '-f', '--']], 'args': ['-x'],
              'fields': {'MANGOHUD_CONFIG': {'position': 'top-right', 'fps': None}}}
        self.assertEqual(LP.changed_keys(ch), ['A', 'mangohud', 'gamescope', 'args',
                                               'MANGOHUD_CONFIG'])
        self.assertEqual(LP.count_changes(ch), 6)


STATE = ('[global_profile]\numu = false\nruntime = "custom-internal"\n'
         'env = [["PROTON_FSR4_UPGRADE", "1"]]\n'
         'wrappers = [["mangohud", ""], ["game-performance", ""]]\n'
         'extra_env = ""\numu_exe = ""\ngame_args = ""\n')
PG_DEFAULT = {'env': [['PROTON_FSR4_UPGRADE', '1']], 'wrappers': ['game-performance', 'mangohud'],
              'args': []}


def _proton(name):
    """A fake installed-Proton lookup: two builds, one by its compat-tool name."""
    names = {'GE-Proton10-1': 'GE-Proton10-1', 'proton-custom': 'proton-custom',
             'custom-internal': 'proton-custom'}
    return Path('/protons') / names[name] / 'proton' if name in names else None


class BaseCase(unittest.TestCase):
    """A registry and a base store of their own in a temp dir; protongen's
    state.toml there too (read-only); Proton lookups faked."""

    def setUp(self):
        from nexus.cli import launchbase
        self.LB = launchbase
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.data = d / 'data'
        self.data.mkdir()
        self.state = d / 'protongen/state.toml'
        for p in (patch_cli('DATA_DIR', self.data),
                  patch_cli('REGISTRY_PATH', self.data / 'games.json'),
                  patch_cli('PROTONGEN_STATE', self.state),
                  patch_cli('proton_by_name', side_effect=_proton),
                  mock.patch('nexus.features.FEATURES', __import__('nexus').features.ALL)):
            p.start()
            self.addCleanup(p.stop)
        self.applied = []

    def protongen(self, text=STATE):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(text)

    def games(self, games: dict):
        (self.data / 'games.json').write_text(json.dumps({'version': 1, 'games': {
            s: {'slug': s, 'display_name': s, **e} for s, e in games.items()}}))

    def reg(self):
        return json.loads((self.data / 'games.json').read_text())['games']

    def launchers(self, entry):
        """What the launchers get from an entry: the line, the Proton, and
        whether Steam/Heroic options are Nexus's."""
        prof = entry.get('launch')
        return (cli.format_launch_options(prof), (prof or {}).get('proton'),
                cli.profile_owns_options(prof))


class Store(BaseCase):
    def test_missing_file_is_empty_base(self):
        b = self.LB.load_base()
        self.assertEqual((b['rev'], b['new_games'], b['imported']), (0, True, None))
        self.assertEqual(b['profile'], {'env': [], 'wrappers': [], 'args': [], 'proton': None})
        self.assertFalse((self.data / 'launch_base.json').exists())

    def test_save_bumps_rev(self):
        self.games({})
        self.LB.ensure_base()
        rev = self.LB.save_base({'env': [['A', '1']], 'wrappers': [], 'args': []})
        self.assertEqual(rev, 2)
        b = json.loads((self.data / 'launch_base.json').read_text())
        self.assertEqual((b['version'], b['rev'], b['profile']['env']), (1, 2, [['A', '1']]))
        self.assertEqual(self.LB.save_base(None, new_games=False), 2)    # meta only
        self.assertFalse(self.LB.load_base()['new_games'])


class Import(BaseCase):
    def test_imports_global_profile_once_with_note(self):
        self.protongen()
        self.games({'a': {'launch': {**PG_DEFAULT, 'proton': 'x',
                                     'source': 'protongen default profile'}}})
        b = self.LB.ensure_base()
        self.assertEqual(b['profile'], {**PG_DEFAULT, 'proton': 'proton-custom'})
        self.assertEqual((b['imported']['from'], b['imported']['count'], b['imported']['seen']),
                         ('protongen', 1, False))
        # Once: a later protongen default isn't imported again.
        self.protongen(STATE.replace('PROTON_FSR4_UPGRADE', 'OTHER'))
        self.assertEqual(self.LB.ensure_base()['profile']['env'], [['PROTON_FSR4_UPGRADE', '1']])
        # An unknown Proton isn't kept.
        (self.data / 'launch_base.json').unlink()
        self.protongen(STATE.replace('custom-internal', 'Nope-1'))
        self.assertIsNone(self.LB.ensure_base()['profile']['proton'])

    def test_no_protongen_default_is_an_empty_base(self):
        self.games({})
        b = self.LB.ensure_base()
        self.assertEqual((b['rev'], b['imported'], b['profile']['env']), (1, None, []))

    def test_state_toml_bytes_unchanged(self):
        self.protongen()
        os.utime(self.state, (1_000_000_000, 1_000_000_000))
        before = (self.state.read_bytes(), self.state.stat().st_mtime_ns)
        self.games({'a': {}})
        self.LB.ensure_base()
        self.LB.follow('a', True)
        self.LB.save_base({'env': [['B', '2']], 'wrappers': [], 'args': []})
        self.assertEqual((self.state.read_bytes(), self.state.stat().st_mtime_ns), before)


class Migrate(BaseCase):
    def test_every_game_launches_identically(self):
        self.protongen()
        games = {
            'none': {},
            'pin-only': {'launch': {'proton': 'GE-Proton10-1'}},
            'pg-default': {'launch': {**PG_DEFAULT, 'proton': 'GE-Proton10-1',
                                      'source': 'protongen default profile'}},
            'pg-default-edited': {'launch': {**PG_DEFAULT, 'args': ['-x'],
                                             'source': 'protongen default profile'}},
            'tuned': {'launch': {'proton': None, 'env': [['A', '1']],
                                 'wrappers': ['mangohud', 'game-performance'], 'args': [],
                                 'source': 'manual'}},
            'cleared': {'launch': {'proton': None, 'env': [], 'wrappers': [], 'args': [],
                                   'source': 'manual'}},
            'steam-owned': {'steam_appid': 123, 'launch': {'proton': 'proton-custom'}},
        }
        self.games(games)
        before = {s: self.launchers(e) for s, e in self.reg().items()}
        self.LB.ensure_base()
        after = self.reg()
        self.assertEqual({s: self.launchers(e) for s, e in after.items()}, before)
        self.assertEqual({s: self.LB.game_state(e) for s, e in after.items()},
                         {'none': 'plain', 'pin-only': 'plain', 'pg-default': 'follow',
                          'pg-default-edited': 'own', 'tuned': 'own', 'cleared': 'own',
                          'steam-owned': 'plain'})
        self.assertEqual(self.LB.counts(), {'follow': 1, 'own_changes': 0, 'not_following': 6, 'steam': 0, 'reach': 1})


class Follow(BaseCase):
    def setUp(self):
        super().setUp()
        self.protongen()
        self.games({'a': {'launcher': '/games/a/launch.sh'},
                    'b': {'launch': {'proton': None, 'env': [['MINE', '1']],
                                     'wrappers': [], 'args': [], 'source': 'manual'}}})
        self.LB.ensure_base()
        self.LB.follow('a', True)

    def test_follow_takes_the_base_and_its_proton(self):
        a = self.reg()['a']
        self.assertEqual(a['launch_base']['follow'], True)
        self.assertEqual((a['launch']['env'], a['launch']['wrappers'], a['launch']['proton']),
                         (PG_DEFAULT['env'], PG_DEFAULT['wrappers'], 'proton-custom'))
        # Following keeps a tuned game's own profile as its changes.
        self.LB.follow('b', True)
        b = self.reg()['b']
        self.assertEqual(b['launch_base']['env'], [['MINE', '1']])
        self.assertEqual(b['launch_base']['unset'], ['PROTON_FSR4_UPGRADE', 'game-performance',
                                                     'mangohud'])
        self.assertEqual(cli.format_launch_options(b['launch']), 'MINE=1 %command%')
        self.LB.follow('b', False)
        self.assertNotIn('launch_base', self.reg()['b'])
        self.assertEqual(cli.format_launch_options(self.reg()['b']['launch']), 'MINE=1 %command%')

    def test_save_profile_writes_changes(self):
        with patch_cli('cmd_apply'):
            cli.cmd_perf('a', ['fps=60'], {})
        a = self.reg()['a']
        self.assertEqual(a['launch_base']['env'], [['DXVK_FRAME_RATE', '60'],
                                                   ['VKD3D_FRAME_RATE', '60']])
        self.assertEqual(dict(a['launch']['env'])['PROTON_FSR4_UPGRADE'], '1')
        self.assertEqual(a['launch']['proton'], 'proton-custom')

    def test_unexpressible_unfollows_keeping_profile(self):
        with patch_cli('cmd_apply'):
            cli.cmd_set_launch('a', 'mangohud game-performance %command%', {})
        a = self.reg()['a']
        self.assertNotIn('launch_base', a)
        self.assertEqual(a['launch']['wrappers'], ['mangohud', 'game-performance'])

    def test_keep_try_lands_in_changes(self):
        with patch_cli('cmd_apply'):
            cli.cmd_keep_try('a', {}, try_env=['PROTON_LOG=1'], try_unset=['mangohud'])
        a = self.reg()['a']
        self.assertEqual((a['launch_base']['env'], a['launch_base']['unset']),
                         ([['PROTON_LOG', '1']], ['mangohud']))
        self.assertEqual(self.LB.counts(), {'follow': 1, 'own_changes': 1, 'not_following': 1, 'steam': 0, 'reach': 1})

    def test_keep_try_place_keeps_following(self):
        """--try-place puts a new wrapper where the user chose; the game
        keeps following (the slot is a change), and Reset to base takes the
        wrapper and its slot away."""
        from nexus.cli import entry
        self.assertIn('try_place', entry.GATED['launch_profiles'])
        with patch_cli('cmd_apply'):
            cli.cmd_keep_try('a', {}, try_wrapper=['strangle 60'], try_place=['strangle=first'])
        a = self.reg()['a']
        self.assertEqual(a['launch']['wrappers'], ['strangle', '60', 'game-performance',
                                                   'mangohud'])
        self.assertEqual(a['launch_base']['place'], {'strangle': 'first'})
        # Another edit keeps the slot.
        with patch_cli('cmd_apply'):
            cli.cmd_perf('a', ['wayland=on'], {})
        self.assertEqual(self.reg()['a']['launch']['wrappers'][:2], ['strangle', '60'])
        self.LB.reset_to_base('a', ['strangle'])
        lb = self.reg()['a']['launch_base']
        self.assertNotIn('place', lb)
        self.assertEqual(self.reg()['a']['launch']['wrappers'], ['game-performance', 'mangohud'])
        with patch_cli('cmd_apply'), self.assertRaises(SystemExit):
            cli.cmd_keep_try('a', {}, try_wrapper=['strangle'], try_place=['strangle=middle'])
        # The base profile takes a slot too.
        self.LB.cmd_base_edit(try_wrapper=['strangle 60'], try_place=['strangle=last'])
        self.assertEqual(self.LB.load_base()['profile']['wrappers'],
                         ['game-performance', 'mangohud', 'strangle', '60'])

    def test_fields_survive_another_edit(self):
        with self.LB.registry_lock():
            reg = cli.load_registry()
            reg['games']['a']['launch_base']['fields'] = {'MANGOHUD_CONFIG': {'fps': True}}
            reg['games']['a']['launch'] = self.LB.materialize(reg['games']['a'],
                                                              self.LB.load_base())
            cli.save_registry(reg)
        with patch_cli('cmd_apply'):
            cli.cmd_perf('a', ['wayland=on'], {})
        lb = self.reg()['a']['launch_base']
        self.assertEqual(lb['fields'], {'MANGOHUD_CONFIG': {'fps': True}})
        self.assertEqual(lb['env'], [['PROTON_ENABLE_WAYLAND', '1']])

    def test_base_edit_rebuilds_following_only(self):
        rev = self.LB.save_base({'env': [['NEW', '1']], 'wrappers': ['gamemoderun'], 'args': [],
                                 'proton': None})
        reg = self.reg()
        self.assertEqual(cli.format_launch_options(reg['a']['launch']),
                         'NEW=1 gamemoderun %command%')
        self.assertEqual(reg['a']['launch']['proton'], 'proton-custom')     # pin kept
        self.assertEqual(cli.format_launch_options(reg['b']['launch']), 'MINE=1 %command%')
        self.assertLess(reg['a']['launch_base']['rev'], rev)                # launchers stale

    def test_reset_to_base_keys(self):
        with patch_cli('cmd_apply'):
            cli.cmd_keep_try('a', {}, try_env=['PROTON_LOG=1', 'X=2'], try_unset=['mangohud'])
        self.LB.reset_to_base('a', ['mangohud', 'X'])
        lb = self.reg()['a']['launch_base']
        self.assertEqual((lb.get('env'), lb.get('unset')), ([['PROTON_LOG', '1']], None))
        self.LB.reset_to_base('a')
        self.assertEqual(self.LB.count_changes(self.reg()['a']['launch_base']), 0)
        with self.assertRaises(ValueError):
            self.LB.reset_to_base('a', ['NOT_CHANGED'])

    def test_reset_one_field_to_base(self):
        """VAR.field resets one item of a compound variable (MangoHud's
        position), keeping the game's other fields."""
        with self.LB.registry_lock():
            reg = cli.load_registry()
            reg['games']['a']['launch_base']['fields'] = {
                'MANGOHUD_CONFIG': {'position': 'top-right', 'vram': True}}
            reg['games']['a']['launch'] = self.LB.materialize(reg['games']['a'],
                                                              self.LB.load_base())
            cli.save_registry(reg)
        self.LB.reset_to_base('a', ['MANGOHUD_CONFIG.position'])
        self.assertEqual(self.reg()['a']['launch_base']['fields'],
                         {'MANGOHUD_CONFIG': {'vram': True}})
        self.LB.reset_to_base('a', ['MANGOHUD_CONFIG.vram'])
        self.assertNotIn('fields', self.reg()['a']['launch_base'])
        with self.assertRaises(ValueError):
            self.LB.reset_to_base('a', ['MANGOHUD_CONFIG.fps'])

    def test_launch_regens_stale_launch_sh(self):
        rev = self.LB.save_base({'env': [['NEW', '1']], 'wrappers': [], 'args': []})
        with patch_cli('regen_launch_sh') as regen, \
                patch_cli('resolve_game_proton', return_value=None):
            self.assertTrue(self.LB.ensure_launchers_current('a', {}))
            self.assertFalse(self.LB.ensure_launchers_current('a', {}))   # once
            self.assertFalse(self.LB.ensure_launchers_current('b', {}))   # not following
        self.assertEqual(regen.call_count, 1)
        self.assertEqual(regen.call_args[0][0]['launch']['env'], [['NEW', '1']])
        lb = self.reg()['a']['launch_base']
        self.assertEqual((lb['sh_rev'], lb['rev']), (rev, rev))     # not in Steam/Heroic: current


class ApplyAll(BaseCase):
    """w-186 review 6: "Apply base to all" keeps the options a game set
    itself, in Nexus or in Steam / Heroic."""

    def test_plain_games_with_launcher_options_are_kept(self):
        self.games({'mine': {'launch': {'env': [['A', '1']], 'wrappers': [], 'args': []}},
                    'steamy': {}, 'heroicy': {}, 'bare': {}})
        own = {'steamy': ['Steam'], 'heroicy': ['Heroic']}
        with patch_cli('cmd_apply'), \
                mock.patch.object(self.LB, 'launcher_options',
                                  side_effect=lambda slug, e, cache=None: own.get(slug, [])):
            res = self.LB.apply_base_all({})
        self.assertEqual(res['followed'], ['bare'])
        self.assertEqual(res['kept_plain'], ['heroicy', 'mine', 'steamy'])
        reg = self.reg()
        self.assertNotIn('launch_base', reg['steamy'])
        self.assertNotIn('launch_base', reg['heroicy'])

    def test_launcher_options_read_steam_and_heroic(self):
        self.games({})
        d = Path(self.tmp.name)
        gc = d / 'heroic' / 'GamesConfig'
        gc.mkdir(parents=True)
        name = self.LB._heroic_app_name('g')
        (gc / f'{name}.json').write_text(json.dumps({name: {
            'enviromentOptions': [{'key': 'X', 'value': '1'}], 'wrapperOptions': [],
            'launcherArgs': '', 'useGameMode': True}}))
        shortcuts = {'shortcuts': {'0': {'AppName': 'g', 'LaunchOptions': 'MANGOHUD=1 %command%'},
                                   '1': {'AppName': 'Other', 'LaunchOptions': 'Z=1 %command%'}}}
        with mock.patch.object(self.LB, 'find_heroic_config', return_value=d / 'heroic'), \
                mock.patch.object(self.LB, 'find_steam_userdata', return_value=d), \
                mock.patch.object(self.LB, 'load_shortcuts', return_value=shortcuts):
            self.assertEqual(self.LB.launcher_options('g', {'slug': 'g'}), ['Steam', 'Heroic'])
            self.assertEqual(self.LB.launcher_options('h', {'slug': 'h'}), [])
        plain = {'shortcuts': {'0': {'AppName': 'g', 'LaunchOptions': '%command%'}}}
        (gc / f'{name}.json').write_text(json.dumps({name: {
            'enviromentOptions': [], 'wrapperOptions': [], 'launcherArgs': '',
            'useGameMode': True, 'showMangohud': False}}))
        with mock.patch.object(self.LB, 'find_heroic_config', return_value=d / 'heroic'), \
                mock.patch.object(self.LB, 'find_steam_userdata', return_value=d), \
                mock.patch.object(self.LB, 'load_shortcuts', return_value=plain):
            self.assertEqual(self.LB.launcher_options('g', {'slug': 'g'}), [])


class Registry(BaseCase):
    def test_reregister_keeps_launch_base(self):
        self.games({'a': {'launch_base': {'follow': True, 'rev': 1}}})
        cli.register_game(slug='a', display_name='A', exe=None, compatdata=None,
                          wine_prefix=None, launcher=None, source='install', install_base=None,
                          steam_appid=None, has_desktop=False, artwork_dir=None)
        self.assertEqual(self.reg()['a']['launch_base'], {'follow': True, 'rev': 1})



class Install(BaseCase):
    """Review fix: an install follows the base only for a new game and a base
    that sets something; an update of a Steam/Heroic-tuned game is left as is."""

    def test_update_of_a_steam_owned_game_never_follows_an_empty_base(self):
        self.games({'g': {'steam_appid': 123, 'heroic_app_name': 'x'}})
        prev = self.reg()['g']
        self.assertIsNone(self.LB.base_for_install(prev))          # an update: never
        self.assertIsNone(self.LB.base_for_install({}))            # empty base: never
        self.assertFalse(self.LB.offer_base_on_install())          # no file, no protongen

    def test_new_game_follows_a_base_that_sets_something(self):
        self.games({})
        self.LB.save_base({'env': [['A', '1']], 'wrappers': [], 'args': []})
        self.assertEqual(self.LB.base_for_install({})['profile']['env'], [['A', '1']])
        self.assertTrue(self.LB.offer_base_on_install())
        self.LB.save_base(None, new_games=False)
        self.assertFalse(self.LB.offer_base_on_install())

    def test_protongen_default_offers_before_the_file_exists(self):
        self.protongen()
        self.assertTrue(self.LB.offer_base_on_install())
        self.assertFalse((self.data / 'launch_base.json').exists())


class AppliedRev(BaseCase):
    def test_mark_applied_records_the_rev_the_launchers_were_built_from(self):
        self.games({'a': {}})
        self.LB.follow('a', True)
        rev = self.LB.load_base()['rev']
        self.LB.save_base({'env': [['NEW', '1']], 'wrappers': [], 'args': []})  # meanwhile
        self.LB.mark_applied('a', rev=rev)
        self.assertEqual(self.reg()['a']['launch_base']['rev'], rev)
        self.assertTrue(self.LB.stale(self.reg()['a']))


if __name__ == '__main__':
    unittest.main()
