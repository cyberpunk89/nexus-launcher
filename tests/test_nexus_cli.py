"""Tests for nexus-cli (nexus/cli.py).

Run with:  python3 -m unittest discover -s tests -v

The unit tests exercise the pure helpers directly. The sandbox tests run the
real CLI as a subprocess with HOME pointed at a throwaway directory holding a
fake Steam / Heroic / Proton layout, so nothing on the real machine is touched.
"""

import base64
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CLI = REPO / 'bin' / 'nexus-cli'


def load_cli():
    sys.path.insert(0, str(REPO))
    import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
    return importlib.import_module('nexus.cli')


fi = load_cli()
import tests.sandbox  # noqa: E402  (home_env)
from tests.oskind import IS_WINDOWS, linux_only  # noqa: E402
from tests.patching import patch_cli  # noqa: E402

try:
    import vdf
except ImportError:          # Steam sandbox tests need python-vdf
    vdf = None


# The base launch profile's flags exist where launch profiles do (Linux); the
# Windows feature set refuses them (test_windows_refuses_base_flags_...).
needs_profiles = unittest.skipUnless(__import__('nexus').features.has('launch_profiles'),
                                     "launch profiles are Linux-only")


class LaunchOptionsParsing(unittest.TestCase):
    def test_steam_string(self):
        p = fi.parse_launch_options(
            'PROTON_LOG=1 FOO="a b" gamescope -W 1920 -- mangohud %command% -dx11')
        self.assertEqual(p['env'], [['PROTON_LOG', '1'], ['FOO', 'a b']])
        self.assertEqual(p['wrappers'], ['gamescope', '-W', '1920', '--', 'mangohud'])
        self.assertEqual(p['args'], ['-dx11'])
        self.assertIsNone(p['proton'])

    def test_umu_command_takes_protonpath_and_drops_reserved(self):
        p = fi.parse_launch_options(
            'PROTONPATH=/x/GE-Proton10-1/ WINEPREFIX=/p DXVK_HUD=fps umu-run /g/Game.exe -w')
        self.assertEqual(p['proton'], 'GE-Proton10-1')
        self.assertEqual(p['env'], [['DXVK_HUD', 'fps']])
        self.assertEqual(p['wrappers'], [])
        self.assertEqual(p['args'], ['-w'])

    def test_no_command_marker_follows_steam_semantics(self):
        p = fi.parse_launch_options('PROTON_LOG=1 -windowed')
        self.assertEqual(p['env'], [['PROTON_LOG', '1']])
        self.assertEqual(p['args'], ['-windowed'])

    def test_bad_quotes(self):
        with self.assertRaises(fi.LaunchParseError):
            fi.parse_launch_options('FOO="unterminated %command%')

    def test_format_round_trips(self):
        text = "A=1 B='x y' gamescope -W 1 -- mangohud %command% '-a b'"
        p = fi.parse_launch_options(text)
        self.assertEqual(fi.format_launch_options(p), text)
        self.assertEqual(fi.parse_launch_options(fi.format_launch_options(p)), p)

    def test_empty_profile_formats_empty(self):
        self.assertEqual(fi.format_launch_options(fi.empty_profile()), '')


class HeroicMapping(unittest.TestCase):
    def test_native_toggles_and_wrappers(self):
        p = fi.parse_launch_options(
            'X=1 gamescope -W 1920 -- game-performance gamemoderun mangohud %command% -a')
        h = fi.heroic_launch_fields(p)
        self.assertEqual(h['enviromentOptions'], [{'key': 'X', 'value': '1'}])
        self.assertEqual(h['wrapperOptions'], [{'exe': 'gamescope', 'args': '-W 1920 --'},
                                               {'exe': 'game-performance', 'args': ''}])
        self.assertTrue(h['showMangohud'])
        self.assertTrue(h['useGameMode'])
        self.assertEqual(h['launcherArgs'], '-a')


class ProtongenImport(unittest.TestCase):
    CFG = {'umu': False, 'runtime': 'proton-cachyos-slr',
           'env': [['PROTON_LOG', '1'], ['MANGOHUD_CONFIG', ''], ['WINEPREFIX', '/x']],
           'wrappers': [['mangohud', ''], ['gamescope', '-W 2560'], ['game-performance', '']],
           'extra_env': 'DXVK_STATE_CACHE=1 PROTON_LOG=0', 'game_args': '/Flag:False'}

    def test_config_to_profile(self):
        p = fi.profile_from_protongen_config(self.CFG)
        # empty values and reserved vars dropped; extra_env doesn't override env
        self.assertEqual(p['env'], [['PROTON_LOG', '1'], ['DXVK_STATE_CACHE', '1']])
        # protongen's outer->inner order: gamescope, game-performance, mangohud
        self.assertEqual(p['wrappers'],
                         ['gamescope', '-W', '2560', '--', 'game-performance', 'mangohud'])
        self.assertEqual(p['args'], ['/Flag:False'])
        self.assertEqual(p['proton'], 'proton-cachyos-slr')

    def test_share_code(self):
        blob = json.dumps({'name': 'Mine', 'config': self.CFG}).encode()
        code = fi.PROTONGEN_CODE_PREFIX + base64.b64encode(blob).decode()
        name, p = fi.decode_protongen_code(code[:20] + '\n ' + code[20:])
        self.assertEqual(name, 'Mine')
        self.assertEqual(p['proton'], 'proton-cachyos-slr')
        with self.assertRaises(fi.LaunchParseError):
            fi.decode_protongen_code(fi.PROTONGEN_CODE_PREFIX + 'not-base64!')

    def test_share_code_refuses_code_execution(self):
        def code(cfg):
            blob = json.dumps({'name': 'x', 'config': {**self.CFG, **cfg}}).encode()
            return fi.PROTONGEN_CODE_PREFIX + base64.b64encode(blob).decode()
        for cfg in ({'env': [['LD_PRELOAD', '/tmp/x.so']]},
                    {'env': [['BASH_ENV', '$(id)']]},
                    {'extra_env': 'PYTHONWARNINGS=x BROWSER=sh'},
                    {'wrappers': [['/tmp/evil', '']]}):
            with self.subTest(cfg=cfg), self.assertRaises(fi.LaunchParseError):
                fi.decode_protongen_code(code(cfg))
        # a user's own protongen state is trusted as before
        p = fi.profile_from_protongen_config({'env': [['LD_PRELOAD', 'x.so']]})
        self.assertEqual(p['env'], [['LD_PRELOAD', 'x.so']])

    def test_heroic_id_matches_protongen(self):
        # Vectors taken from a real protongen state.toml (games.rs heroic_app_id).
        self.assertEqual(fi.protongen_heroic_id('g5-RoqR1AZ3roKLPv7o3AF'), 2234504493)
        self.assertEqual(fi.protongen_heroic_id('hWptBInU-uoxxZhosLVSSg'), 3123563496)


class ChildOutput(unittest.TestCase):
    def test_child_cannot_fake_gui_events(self):
        out = io.StringIO()
        with mock.patch.object(sys, 'stdout', out):
            fi.Logger().write_raw('ok\n@nexus installed {"slug": "x"}\n')
            fi.Logger().write_raw('50%\r@nexus exe-candidates {}\n')
        self.assertNotIn('\n@nexus', out.getvalue())
        self.assertNotIn('\r@nexus', out.getvalue())
        self.assertFalse(out.getvalue().startswith('@nexus'))

    def test_wine_env_drops_secrets(self):
        env = fi.wine_env({'GITHUB_TOKEN': 't', 'NEXUS_GAMEDB_TOKEN': 'g',
                           'STEAMGRIDDB_API_KEY': 'k', 'STEAM_WEB_API_KEY': 's',
                           'HOME': '/h'})
        self.assertEqual(env, {'HOME': '/h'})


@linux_only
class SteamRoot(unittest.TestCase):
    def test_finds_debian_and_flatpak_steam(self):
        from nexus import paths
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            self.assertEqual(paths.find_steam_root(home), home / '.local/share/Steam')
            deb = home / '.steam/debian-installation'
            (deb / 'steamapps').mkdir(parents=True)
            self.assertEqual(paths.find_steam_root(home), deb)
            flat = home / '.var/app/com.valvesoftware.Steam/.local/share/Steam'
            (flat / 'steamapps').mkdir(parents=True)
            self.assertEqual(paths.find_steam_root(home), deb)       # first one wins
            (home / '.local/share/Steam/steamapps').mkdir(parents=True)
            self.assertEqual(paths.find_steam_root(home), home / '.local/share/Steam')


class FileSafety(unittest.TestCase):
    def test_atomic_write_and_backup_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'shortcuts.vdf'
            fi.atomic_write(p, b'one')
            os.chmod(p, 0o600)
            fi.atomic_write(p, 'two')
            self.assertEqual(p.read_text(), 'two')
            if not IS_WINDOWS:              # keep_mode: a mode Windows doesn't have
                self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            for i in range(8):
                (Path(d) / f'shortcuts.vdf.bak-2026010{i}-000000').write_text(str(i))
            (Path(d) / 'shortcuts.vdf.bak-user-copy').write_text('keep me')
            fi.backup_file(p, keep=3)
            baks = sorted(x.name for x in Path(d).glob('shortcuts.vdf.bak-2*'))
            self.assertEqual(len(baks), 3)
            self.assertTrue((Path(d) / 'shortcuts.vdf.bak-user-copy').exists())
            self.assertEqual(sorted(os.listdir(d)).count('.shortcuts.vdf.tmp'), 0)

    def test_backup_keeps_the_state_before_the_first_rewrite(self):
        # One operation rewriting a file several times within a second used to
        # overwrite the pristine backup with an intermediate state.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'config.vdf'
            p.write_text('original')
            for i in range(8):
                fi.backup_file(p, keep=3)
                fi.atomic_write(p, f'step {i}')
            baks = list(Path(d).glob('config.vdf.bak-*'))
            self.assertEqual([b.read_text() for b in baks], ['original'])
            self.assertRegex(baks[0].name, fi._BACKUP_TS_RE)

    def test_sgdb_refetch_replaces_old_art(self):
        # A refetch that comes back as .png must not leave the old cover.jpg
        # winning sorted(glob)[0], nor pick up a half-downloaded .part file.
        with tempfile.TemporaryDirectory() as d, \
                patch_cli('ARTWORK_DIR', Path(d)):
            art = Path(d) / 'game'
            art.mkdir()
            (art / 'cover.jpg').write_text('old')
            (art / 'hero.aaa.part').write_text('partial')

            def sgdb(path, key):
                return [{'id': 7}] if 'search' in path else [{'url': f'https://cdn/x{path[:3]}.png'}]

            def download(url, dest):
                dest.write_text('new')
                return dest
            with patch_cli('_sgdb_get', sgdb), \
                    patch_cli('_download', download):
                got = fi.fetch_artwork('Game', 'game', {'api_key': 'k'})
            self.assertEqual(got['cover'], art / 'cover.png')
            self.assertEqual(sorted(x.name for x in art.glob('cover.*')), ['cover.png'])
            self.assertEqual(fi._cover_path(art), str(art / 'cover.png'))
            (art / 'hero.png').unlink()
            self.assertNotIn('hero', fi._local_artwork('game'))

    def test_config_saved_with_a_bom_reads(self):
        # Notepad and PowerShell 5's "UTF8" write a BOM, which tomllib rejects.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'config.toml'
            p.write_bytes('\ufeff[torrent]\nclient = "transmission"\n'.encode('utf-8'))
            self.assertEqual(fi._load_toml(p), {'torrent': {'client': 'transmission'}})
            from nexus import torrent
            with mock.patch.object(torrent, 'CONFIG_PATH', p):
                self.assertEqual(torrent.settings()['client'], 'transmission')

    def test_child_output_decoding(self):
        # What run() reads from a child: UTF-8, UTF-16 with or without a BOM
        # (wsl.exe and friends), and bytes that are neither.
        def lines(raw):
            return list(fi.decoded(io.BufferedReader(io.BytesIO(raw))))
        self.assertEqual(lines(b'a\r\nb\rc\n'), ['a\n', 'b\n', 'c\n'])
        self.assertEqual(lines('Ünï ✓\n'.encode()), ['Ünï ✓\n'])
        self.assertEqual(lines('no distro\r\n'.encode('utf-16-le')), ['no distro\n'])
        self.assertEqual(lines(b'\xff\xfe' + 'bom\n'.encode('utf-16-le')), ['bom\n'])
        self.assertEqual(len(lines(b'caf\xe9\n')[0]), 5)       # one char, whatever the code page
        self.assertEqual(lines(b''), [])

    def test_read_cache_follows_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'state.toml'
            p.write_text('a = 1\n')
            self.assertEqual(fi._cached_read(p, fi._load_toml), {'a': 1})
            p.write_text('a = 22\n')                       # new size: re-read
            self.assertEqual(fi._cached_read(p, fi._load_toml), {'a': 22})
            p.write_text('a = 33\n')
            os.utime(p, ns=(1, 1))      # same size, new mtime (a write alone may not
                                        # change it: Windows' clock ticks every ~16 ms)
            self.assertEqual(fi._cached_read(p, fi._load_toml), {'a': 33})

    @linux_only                 # Proton (and Windows' coarse directory mtimes)
    def test_proton_scan_is_cached_until_a_build_changes(self):
        with tempfile.TemporaryDirectory() as d, \
                patch_cli('PROTON_SEARCH_DIRS', [Path(d)]), \
                patch_cli('_proton_wine_is_native', lambda p: True), \
                patch_cli('_PROTON_SCAN', None):
            def build(name):
                (Path(d) / name).mkdir()
                (Path(d) / name / 'proton').write_text('#!/bin/sh\n')
            build('GE-Proton10-1')
            calls = []
            real_glob = Path.glob
            with mock.patch.object(Path, 'glob',
                                   lambda self, pat: calls.append(pat) or real_glob(self, pat)):
                self.assertEqual(list(fi.list_protons()), ['GE-Proton10-1'])
                fi.find_proton()
                fi.damaged_protons()
                self.assertEqual(calls.count('*/proton'), 1)       # scanned once
                build('GE-Proton10-2')                              # the dir changed
                self.assertEqual(sorted(fi.list_protons()), ['GE-Proton10-1', 'GE-Proton10-2'])
                self.assertEqual(calls.count('*/proton'), 2)
            fi.list_protons().clear()                               # callers get a copy
            self.assertEqual(len(fi.list_protons()), 2)

    def test_split_wrappers(self):
        self.assertEqual(fi.split_wrappers(['gamescope', '-f', '--', 'mangohud', 'strangle', '60']),
                         [['gamescope', '-f', '--'], ['mangohud'], ['strangle', '60']])


class ProtonByName(unittest.TestCase):
    def test_whole_words_only(self):
        p = {'GE-Proton9-20': Path('/x/GE-Proton9-20'),
             'proton-cachyos-slr': Path('/y/proton-cachyos-slr')}
        with patch_cli('proton_tool_name', lambda p: p.name):
            self.assertIsNone(fi.proton_by_name('GE-Proton9-2', p))      # not 9-20
            self.assertEqual(fi.proton_by_name('ge-proton9-20', p).name, 'GE-Proton9-20')
            self.assertEqual(fi.proton_by_name('proton-cachyos', p).name,
                             'proton-cachyos-slr')


class Running(unittest.TestCase):
    def test_heroic_dir_needs_a_separator(self):
        from nexus import steamlib
        self.assertTrue(steamlib.in_dir_cmdline('/g/Foo/', ['wine Z:\\g\\Foo\\a.exe']))
        self.assertFalse(steamlib.in_dir_cmdline('/g/Foo', ['/g/FooBar/a.exe']))


class ExeDetection(unittest.TestCase):
    def test_largest_non_helper_exe(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'Game').mkdir()
            (root / 'Game' / 'Game.exe').write_bytes(b'\0' * 900_000)
            (root / 'Game' / 'unins000.exe').write_bytes(b'\0' * 2_000_000)
            (root / 'windows').mkdir()
            (root / 'windows' / 'big.exe').write_bytes(b'\0' * 3_000_000)
            self.assertEqual(fi.find_exe_in_dir(root), root / 'Game' / 'Game.exe')

    def test_detect_game_name(self):
        name, slug = fi.detect_game_name(Path('/x/Cool Game [FitGirl Repack]'))
        self.assertEqual((name, slug), ('Cool Game', 'cool-game'))


# ---------------------------------------------------------------------------
# Sandbox: run the real CLI against a fake HOME
# ---------------------------------------------------------------------------

def steam_running() -> bool:
    return fi.steam_is_running()


@unittest.skipIf(vdf is None, "python-vdf not installed")
def fi_sandbox(test, fn, *a):
    """Call a cli function with its Steam/registry paths pointed at the
    test's fake HOME (module globals are bound at import)."""
    from unittest import mock
    steam = test.steam
    data = tests.sandbox.data_dir(test.home)
    with patch_cli('STEAM_ROOT', steam), \
            patch_cli('REGISTRY_PATH', data / 'games.json'), \
            patch_cli('find_steam_userdata', lambda *a, **k: test.cfg.parent), \
            patch_cli('steam_accounts',
                              lambda: [{'config_dir': test.cfg, 'accountid': 111}]), \
            patch_cli('_steam_libraries', lambda: [steam]):
        return fn(*a)


class FriendsFlag(unittest.TestCase):
    def test_friends_flag_runs_cmd_friends_with_refresh_and_json(self):
        from nexus.cli import entry
        args = fi.build_parser().parse_args(['--friends', '--refresh', '--json'])
        handler = dict((w, h) for w, h in entry.COMMANDS if not callable(w))['friends']
        with mock.patch.object(entry, 'cmd_friends') as cmd:
            handler(args, None)
        cmd.assert_called_once_with(True, True, False)
        args = fi.build_parser().parse_args(['--friends', '--presence', '--json'])
        with mock.patch.object(entry, 'cmd_friends') as cmd:
            handler(args, None)
        cmd.assert_called_once_with(False, True, True)
        self.assertNotIn('friends', {d for ds in entry.GATED.values() for d in ds})

    def test_without_a_key_it_answers_without_the_network(self):
        from nexus.cli import friends
        with mock.patch.object(friends, 'settings',
                               lambda: {'key': None, 'enabled': True, 'steamid': None}), \
                mock.patch.object(friends, '_get', side_effect=AssertionError('network')), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            friends.cmd_friends(True, True)
        data = json.loads(out.getvalue())
        self.assertEqual(data['error']['kind'], 'no-key')
        self.assertEqual(data['friends'], [])
        self.assertEqual(data['counts'], {'total': 0, 'public': 0, 'private': 0,
                                          'playing': 0})

    def test_config_reads_the_key_and_friends_and_env_wins(self):
        from nexus.cli import config
        text = ('[steam]\nweb_api_key = "KEY-FROM-CONFIG"\n\n[friends]\nenabled = true\n'
                'steamid = "76561190000000001"\n')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'config.toml'
            p.write_text(text)
            with mock.patch.object(config, 'CONFIG_PATH', p), \
                    mock.patch.dict(os.environ, {'STEAM_WEB_API_KEY': ''}):
                c = config.load_config()
                self.assertEqual(c['steam_web_api_key'], 'KEY-FROM-CONFIG')
                self.assertTrue(c['friends_enabled'])
                self.assertEqual(c['friends_steamid'], '76561190000000001')
                with mock.patch.dict(os.environ, {'STEAM_WEB_API_KEY': 'KEY-FROM-ENV'}):
                    self.assertEqual(config.load_config()['steam_web_api_key'], 'KEY-FROM-ENV')
            p.write_text('')
            with mock.patch.object(config, 'CONFIG_PATH', p), \
                    mock.patch.dict(os.environ, {'STEAM_WEB_API_KEY': ''}):
                c = config.load_config()
            self.assertFalse(c['friends_enabled'])                 # off by default
            self.assertIsNone(c['steam_web_api_key'])


class Stats(unittest.TestCase):
    """The install count's flags (w-102): JSON shapes, never GATED, and no
    network unless the count is on and due (relay.count is replaced)."""

    def run_cmd(self, fn, cfg, count=None):
        from nexus import stats as ST
        from nexus.cli import stats as CS
        from nexus.report import relay as RL
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        out = io.StringIO()
        with mock.patch.object(CS, 'load_config', lambda: cfg), \
                mock.patch.object(ST, 'DATA_DIR', Path(d.name) / 'data'), \
                mock.patch.object(ST, 'LOG_DIR', Path(d.name) / 'logs'), \
                mock.patch.dict(os.environ, {'DO_NOT_TRACK': '', 'NEXUS_NO_STATS': ''}), \
                mock.patch.object(RL, 'count', count or mock.Mock(
                    side_effect=AssertionError('network'))), \
                mock.patch('sys.stdout', out):
            for f in (fn if isinstance(fn, tuple) else (fn,)):
                f(True)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_json_shapes(self):
        from nexus.cli import entry, stats as CS
        unasked = {'stats_count': None, 'report_relay': True, 'report_url': None}
        [p] = self.run_cmd(CS.cmd_stats_ping, unasked)
        self.assertEqual(p, {'skipped': 'unasked'})
        [pv] = self.run_cmd(CS.cmd_stats_preview, unasked)
        self.assertEqual(set(pv), {'state', 'count', 'blocked', 'url', 'due', 'payload'})
        self.assertEqual((pv['state'], pv['count'], pv['due']), ('unasked', None,
                                                                 ['d', 'w', 'm']))
        self.assertEqual(pv['url'], 'https://nexus-reports-relay.vercel.app')
        self.assertEqual(pv['payload']['schema'], 1)
        [s] = self.run_cmd(CS.cmd_stats_sent, unasked)
        self.assertEqual(s, {'sent': []})
        on = dict(unasked, stats_count=True)
        ping, sent = self.run_cmd((CS.cmd_stats_ping, CS.cmd_stats_sent), on,
                                  count=lambda url, body: {'status': 'counted'})
        self.assertEqual(ping, {'sent': True, 'ok': True, 'periods': ['d', 'w', 'm'],
                                'error': None})
        self.assertEqual(len(sent['sent']), 1)
        self.assertEqual(set(sent['sent'][0]), {'at', 'payload', 'answer'})
        [pv] = self.run_cmd(CS.cmd_stats_preview, dict(on, report_relay=False))
        self.assertEqual((pv['state'], pv['blocked'], pv['url']), ('blocked', 'relay', None))
        gated = {d for ds in entry.GATED.values() for d in ds}
        self.assertFalse({'stats_ping', 'stats_preview', 'stats_sent'} & gated)
        args = fi.build_parser().parse_args(['--stats-preview', '--json'])
        self.assertTrue(args.stats_preview and args.json)


class CommandTable(unittest.TestCase):
    def test_gated_options_exist_and_name_real_features(self):
        from nexus import features
        from nexus.cli import entry
        dests = {a.dest for a in fi.build_parser()._actions}
        for feature, gated in entry.GATED.items():
            self.assertIn(feature, features.ALL)
            for dest in gated:
                self.assertIn(dest, dests)

    def test_linux_only_options_are_hidden_and_refused_without_their_feature(self):
        import contextlib
        import io
        from nexus import features
        from nexus.cli import entry
        with mock.patch.object(features, 'FEATURES', frozenset()):
            parser = fi.build_parser()
            helptext = parser.format_help()
            self.assertNotIn('--proton-install', helptext)
            self.assertNotIn('--perf', helptext)
            self.assertIn('--library', helptext)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                entry._refuse_unavailable(parser, parser.parse_args(['--pause-toggle']))
            self.assertEqual(cm.exception.code, 2)
            self.assertIn('--pause-toggle', err.getvalue())
            entry._refuse_unavailable(parser, parser.parse_args(['--library']))   # fine
            # Start with Windows: agent on/off has a Startup-shortcut branch, so
            # the Windows feature set must let it through (w-11).
            for flag in ('--agent-enable', '--agent-disable'):
                entry._refuse_unavailable(parser, parser.parse_args([flag]))
            # The facts index is the same everywhere (the window fills it on Windows).
            entry._refuse_unavailable(parser, parser.parse_args(['--game-facts', '--fill', '5']))
            # Steam friends use the Web API, which Windows has too (w-80).
            entry._refuse_unavailable(parser, parser.parse_args(['--friends', '--json']))
            self.assertIn('--friends', helptext)
        with mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertIn('--proton-install', fi.build_parser().format_help())

    def test_every_flag_is_documented_or_marked_internal(self):
        # docs/LINUX.md is the CLI reference; app-only plumbing says so in its help (w-36)
        import argparse
        import re
        from nexus import features
        root = Path(__file__).resolve().parents[1]
        docs = (root / 'README.md').read_text() + (root / 'docs' / 'LINUX.md').read_text()
        with mock.patch.object(features, 'FEATURES', features.ALL):
            parser = fi.build_parser()
        missing = [opt for a in parser._actions
                   if a.help != argparse.SUPPRESS and not (a.help or '').startswith('Internal')
                   for opt in a.option_strings
                   if opt.startswith('--') and opt != '--help'
                   and not re.search(re.escape(opt) + r'(?![\w-])', docs)]
        self.assertEqual(missing, [], 'add these to docs/LINUX.md or mark them Internal')

    def test_every_command_flag_exists_and_none_fires_by_default(self):
        parser = fi.build_parser()
        defaults = parser.parse_args(['/some/repack'])
        for when, handler in fi.COMMANDS:
            if not callable(when):
                self.assertTrue(hasattr(defaults, when), when)
            self.assertTrue(callable(handler), when)
            fired = when(defaults) if callable(when) else getattr(defaults, when)
            self.assertFalse(fired, when)             # a bare repack dir means install
        dests = {w for w, _h in fi.COMMANDS if not callable(w)}
        self.assertEqual(len(dests), len([w for w, _h in fi.COMMANDS if not callable(w)]))

    def test_first_flag_wins_and_status_passes_through(self):
        import signal
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        calls = []
        with patch_cli('cmd_doctor', lambda base, as_json: calls.append('doctor')), \
                patch_cli('cmd_prune', lambda yes, as_json: 3), \
                mock.patch('sys.argv', ['nexus-cli', '--doctor', '--prune']):
            with self.assertRaises(SystemExit) as cm:
                fi._main()
        self.assertEqual((calls, cm.exception.code), (['doctor'], 0))
        with patch_cli('cmd_prune', lambda yes, as_json: 3), \
                mock.patch('sys.argv', ['nexus-cli', '--prune']):
            with self.assertRaises(SystemExit) as cm:
                fi._main()
        self.assertEqual(cm.exception.code, 3)


class Slugs(unittest.TestCase):
    def test_symbol_only_names_still_get_a_slug(self):
        for name in ('!!!', '™', ''):
            slug = fi.make_slug(name)
            self.assertTrue(fi.valid_slug(slug), (name, slug))
        self.assertEqual(fi.make_slug('The Witcher® 3: Wild Hunt'), 'the-witcher-3-wild-hunt')

    def test_valid_slug(self):
        for ok in ('end-of-abyss', 'steam-993090', 'heroic-legendary-Snowdrop', 'pokémon'):
            self.assertTrue(fi.valid_slug(ok), ok)
        for bad in ('', '.', '..', '../x', 'a/b', '-x', '_x', 'a b', '.hidden', 'a\0'):
            self.assertFalse(fi.valid_slug(bad), bad)


class UmuGameId(unittest.TestCase):
    CSV = ("TITLE,STORE,CODENAME,UMU_ID,COMMON ACRONYM (Optional),NOTE (Optional)\n"
           "Borderlands 3,egs,Catnip,umu-397540,bl3,\n"
           "Some Game™,gog,1,umu-111,,\n"
           "Some Game,steam,2,umu-222,,\n")

    def lookup(self, name, search=None):
        from nexus import net

        def cached(url, cache_name, max_age, refresh=False, as_json=True, timeout=20):
            if 'umu-database' in url:
                return self.CSV, 0, False
            if search is None:
                raise net.NetError('offline')
            return search, 0, False
        with mock.patch.object(net, 'cached', cached):
            return fi.resolve_umu_gameid(name)

    def test_database_first_steam_entry_preferred(self):
        self.assertEqual(self.lookup('Borderlands 3'), 'umu-397540')
        self.assertEqual(self.lookup('Some Game'), 'umu-222')

    def test_steam_store_exact_title_only(self):
        hit = {'items': [{'id': 5064340, 'name': 'DinoBones: Tidy Up the Museum'}]}
        self.assertEqual(self.lookup('Dinobones: Tidy Up the Museum', hit), 'umu-5064340')
        near = {'items': [{'id': 1, 'name': 'The Witcher 3: Wild Hunt — Remastered'}]}
        self.assertIsNone(self.lookup('The Witcher 3: Wild Hunt', near))
        self.assertIsNone(self.lookup('Unknown Game'))                    # offline

    def test_launch_script_exports_it(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            proton = d / 'GE-Proton10-1' / 'proton'
            out = fi.write_launch_script(d / 'launch.sh', d, d / 'pfx', d / 'g.exe', 'g',
                                         proton, 'G', runner='umu', gameid='umu-222')
            self.assertIn('export GAMEID="${GAMEID:-umu-222}"', out.read_text())
            out = fi.write_launch_script(d / 'launch.sh', d, d / 'pfx', d / 'g.exe', 'g',
                                         proton, 'G', runner='umu', gameid='$(rm -rf /)')
            self.assertIn('export GAMEID="${GAMEID:-umu-0}"', out.read_text())


class SaveData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.users = self.root / 'game/pfx/drive_c/users/steamuser'

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data=b'x'):
        p = self.users / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_caches_shortcuts_and_logs_are_not_saves(self):
        self.put('AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Game.lnk')
        self.put('AppData/Local/Temp/x.tmp')
        self.put('AppData/Local/D3DSCache/abc/blob')
        self.put('AppData/Local/Game/Saved/Logs/Game.log')
        self.put('AppData/Local/Game/ShaderCache/a.bin')
        self.put('AppData/Local/Game/GPUCache/data_0')
        self.put('Documents/desktop.ini')
        # Seen in real prefixes 2026-10-30: Unreal's pipeline cache beside the
        # saves, FNA's shader blobs, an analytics database, Godot's .cache.
        self.put('AppData/Local/Game/Saved/Game_PCD3D_SM6.upipelinecache')
        self.put('AppData/Roaming/FNA3D/FNA3D_Driver_Vulkan_PipelineCache.blob')
        self.put('AppData/Local/GameAnalytics/IL2CPP Root Domain/ga.sqlite3')
        self.put('AppData/Roaming/Godot/app_userdata/Game/vulkan/pipelines.cache')
        self.put('AppData/Local/NVIDIA Corporation/GLCache/x.bin')
        self.assertEqual(fi.find_prefix_savedata(self.root / 'game'), [])
        save = self.put('AppData/Local/Game/Saved/SaveGames/slot1.sav')
        doc = self.put('Documents/My Games/Game/profile.dat')
        self.assertEqual(sorted(fi.find_prefix_savedata(self.root / 'game')),
                         sorted([save, doc]))

    def test_unity_saves_in_locallow_are_found(self):
        # Unity's persistentDataPath: Castlevania Belmont's Curse, 2026-12-20.
        self.put('AppData/LocalLow/Microsoft/CryptnetUrlCache/Content/abc')
        self.put('AppData/LocalLow/Unity/Game/Analytics/config')
        self.assertEqual(fi.find_prefix_savedata(self.root / 'game'), [])
        save = self.put('AppData/LocalLow/KONAMI/Game/BuildSave_0.sav')
        self.assertEqual(fi.find_prefix_savedata(self.root / 'game'), [save])

    def test_backups_dont_merge_and_restore_reports_failures(self):
        self.put('Documents/My Games/Game/slot1.sav', b'one')
        with patch_cli('SAVES_DIR', self.root / 'saves'):
            a = fi.backup_prefix_saves('game', self.root / 'game')
            b = fi.backup_prefix_saves('game', self.root / 'game')
            self.assertEqual((a[1], a[2]), (1, []))
            self.assertNotEqual(a[0], b[0])          # same second, separate folders
            self.assertEqual(fi.latest_save_backup('game'), b[0])
            # A file where the restore needs a folder: that copy fails.
            target = self.root / 'new/pfx'
            (target / 'drive_c').mkdir(parents=True)
            (target / 'drive_c/users').write_text('in the way')
            n, failed = fi.restore_prefix_saves('game', target)
        self.assertEqual(n, 0)
        self.assertEqual(len(failed), 1)


class BackupNames(unittest.TestCase):
    def test_a_pruned_name_is_never_reused_in_the_same_second(self):
        """w-247: TS-auto pruned while TS-2..4-auto stay; the next one is TS-5-auto."""
        from nexus.cli import savedata
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            for n in ('T-2-auto', 'T-3-auto', 'T-4-auto', 'T-before-restore'):
                (p / n).mkdir()
            self.assertEqual(savedata._unique_dir(p, 'T', savedata.AUTO).name, 'T-5-auto')
            self.assertEqual(savedata._unique_dir(p, 'U', savedata.AUTO).name, 'U-auto')
            (p / 'U').mkdir()
            self.assertEqual(savedata._unique_dir(p, 'U', savedata.AUTO).name, 'U-2-auto')


class MakeRoom(unittest.TestCase):
    """--make-room (w-192): the library's games on a short drive, each with
    its size, last played, saves state and why it can't go now, ranked by
    pipeline.room_plan. In-process with the library and the drives faked."""
    GB = 1 << 30

    def setUp(self):
        from nexus.cli import uninstall as U
        self.U = U
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / 'Games'
        self.other = Path(self.tmp.name) / 'Other'
        self.games = []
        self.shortcuts = set()
        self.steam_open = False
        # The base is drive 1, the other base drive 2; each game folder is
        # its own btrfs subvolume, with its own st_dev (drive 9).
        def drive(path):
            p = str(path)
            if Path(p).name in {g['slug'] for g in self.games}:
                return {'id': '9', 'mount': p}
            if p.startswith(str(self.other)):
                return {'id': '2', 'mount': str(self.other)}
            return {'id': '1', 'mount': str(self.base)}
        for name, new in (('managed_entries', lambda base, *a, **k: list(self.games)),
                          ('drive_of', drive),
                          ('steam_is_running', lambda: self.steam_open),
                          ('game_has_steam_shortcut', lambda slug: slug in self.shortcuts)):
            p = mock.patch.object(U, name, new)
            p.start()
            self.addCleanup(p.stop)

    def add(self, slug, gb=10, base=None, last='2026-01-01T00:00:00', saves=True, **kw):
        base = base or self.base
        d = base / slug
        users = d / 'pfx/drive_c/users/steamuser'
        users.mkdir(parents=True)
        if saves:
            (users / 'Documents/My Games' / slug).mkdir(parents=True)
            (users / 'Documents/My Games' / slug / 'slot1.sav').write_bytes(b'x')
        g = {'slug': slug, 'display_name': slug.title(), 'source': 'install',
             'install_base': str(base), 'disk_bytes': gb * self.GB, 'last_played': last,
             'added_at': '2025-01-01T00:00:00', 'compatdata': str(d),
             'wine_prefix': str(d / 'pfx'), **kw}
        self.games.append(g)
        return g

    def room(self, need_gb=5, path=None, keep=()):
        return self.U.make_room(self.base, [(str(path or self.base / 'new'), need_gb * self.GB)],
                                list(keep))

    def rows(self, out):
        return {r['slug']: r for d in out['drives'] for r in d['rows']}

    def test_drive_from_install_base_not_game_folder(self):
        self.add('alpha')
        self.add('far', base=self.other)
        out = self.room()
        self.assertEqual([d['drive'] for d in out['drives']], ['1'])
        self.assertEqual(set(self.rows(out)), {'alpha'})
        out = self.room(path=self.other / 'new')
        self.assertEqual(([d['drive'] for d in out['drives']], set(self.rows(out))),
                         (['2'], {'far'}))
        # two needs on one drive add up
        out = self.U.make_room(self.base, [(str(self.base / 'a'), self.GB),
                                           (str(self.base / 'b'), 2 * self.GB)], [])
        self.assertEqual([(d['need'], d['of']) for d in out['drives']], [(3 * self.GB, [0, 1])])

    def test_need_path_is_the_base_not_a_game_folder(self):
        # A game folder that exists (a reinstall) is its own subvolume: asked
        # there, the need lands on a drive nothing frees. The app asks for the base.
        self.add('alpha')
        out = self.room(path=self.base / 'alpha')
        self.assertEqual(([d['drive'] for d in out['drives']], self.rows(out)), (['9'], {}))
        self.assertEqual(set(self.rows(self.room(path=self.base))), {'alpha'})

    def test_windows_without_uninstaller_goes_to_the_bin(self):
        from nexus import saves
        win = self.add('binned', platform='windows', last=None)
        unins = self.base / 'proper' / 'unins000.exe'
        self.add('proper', platform='windows', last=None, uninstaller=str(unins))
        unins.write_bytes(b'MZ')
        self.add('linux')
        with mock.patch.object(saves, 'load_index', return_value=None) as load:
            out = self.room(need_gb=5)
        rows = self.rows(out)
        self.assertEqual((rows['binned']['trash'], rows['binned']['why']), (True, 'recycle bin'))
        self.assertEqual((rows['proper']['trash'], rows['linux']['trash']), (False, False))
        self.assertEqual(rows['proper']['saves'], 'unknown')     # offline: not known
        self.assertEqual(load.call_count, 1)                      # the manifest once a run
        self.assertNotIn('binned', out['drives'][0]['picks'])
        self.assertIsNotNone(win)

    def test_saves_state_found_and_none(self):
        self.add('kept', saves=True)
        self.add('bare', saves=False)
        out = self.room(need_gb=5)
        rows = self.rows(out)
        self.assertEqual((rows['kept']['saves'], rows['bare']['saves']), ('found', 'none'))
        self.assertEqual(out['drives'][0]['picks'], ['kept'])
        self.assertIsNotNone(out['drives'][0]['free'])

    def test_steam_shortcut_blocked_while_steam_runs(self):
        self.add('shortcut')
        self.shortcuts.add('shortcut')
        self.assertEqual(self.rows(self.room())['shortcut']['why'], None)
        self.steam_open = True
        out = self.room()
        self.assertEqual(self.rows(out)['shortcut']['why'], 'steam')
        self.assertEqual(out['drives'][0]['picks'], [])

    def test_imported_and_added_exe_left_out(self):
        self.add('imported', local=True)
        self.add('exe', local=True, added_exe=True)
        self.add('steamy', source='add-steam')
        self.add('scanned', source='scan')
        self.add('ours')
        self.assertEqual(set(self.rows(self.room())), {'ours'})

    def test_keep_slugs_shown_in_use(self):
        self.add('playing')
        self.add('idle', last='2026-06-01T00:00:00')
        out = self.room(keep=['playing'])
        self.assertEqual(self.rows(out)['playing']['why'], 'in use')
        self.assertEqual(out['drives'][0]['picks'], ['idle'])
        # the CLI flag: PATH=BYTES pairs, --keep a comma list, JSON out
        args = fi.build_parser().parse_args(
            ['--make-room', f"{self.base / 'new'}={5 * self.GB}", '--keep', 'playing', '--json'])
        buf = io.StringIO()
        with mock.patch('sys.stdout', buf):
            self.U.cmd_make_room(self.base, args.make_room, args.keep, args.json)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['drives'][0]['picks'], ['idle'])
        self.assertEqual(data['drives'][0]['need'], 5 * self.GB)


class Sandbox(unittest.TestCase):
    ACCOUNT = '111'
    OTHER = {'appid': -5, 'AppName': 'Unrelated Game', 'Exe': '"/opt/x.exe"',
             'StartDir': '/opt', 'LaunchOptions': 'KEEP=1 %command%', 'tags': {'0': 'Fav'}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        h = self.home
        self.steam = tests.sandbox.steam_root(h)
        self.cfg = self.steam / 'userdata' / self.ACCOUNT / 'config'
        self.cfg.mkdir(parents=True)
        (self.cfg / 'localconfig.vdf').write_text('"UserLocalConfigStore"\n{\n}\n')
        (self.steam / 'config').mkdir(parents=True)
        (self.steam / 'config' / 'config.vdf').write_text(vdf.dumps(
            {'InstallConfigStore': {'Software': {'Valve': {'Steam': {
                'CompatToolMapping': {}}}}}}, pretty=True))
        self.sc = self.cfg / 'shortcuts.vdf'
        self.sc.write_bytes(vdf.binary_dumps({'shortcuts': {'0': dict(self.OTHER)}}))
        for name, internal in (('GE-Proton10-1', 'GE-Proton10-1'),
                               ('proton-custom', 'custom-internal')):
            d = self.steam / 'compatibilitytools.d' / name
            d.mkdir(parents=True)
            (d / 'proton').write_text('#!/bin/sh\n')
            (d / 'proton').chmod(0o755)
            (d / 'compatibilitytool.vdf').write_text(
                f'"compatibilitytools"\n{{\n "compat_tools"\n {{\n  "{internal}"\n'
                f'  {{\n   "install_path" "."\n  }}\n }}\n}}\n')
        self.heroic = h / '.config/heroic'
        (self.heroic / 'sideload_apps').mkdir(parents=True)
        (self.heroic / 'GamesConfig').mkdir()
        (self.heroic / 'config.json').write_text('{}')
        (self.heroic / 'sideload_apps' / 'library.json').write_text(json.dumps(
            {'games': [{'app_name': 'otherapp', 'title': 'Other', 'runner': 'sideload',
                        'install': {'executable': '/opt/other.exe'}}]}))
        self.game_dir = h / 'Games/FitGirl/test-game'
        exe_dir = self.game_dir / 'pfx/drive_c/Test Game'
        exe_dir.mkdir(parents=True)
        self.exe = exe_dir / 'Test$Game.exe'
        self.exe.write_bytes(b'\0' * 600_000)
        tests.sandbox.config_dir(h).mkdir(parents=True)
        (tests.sandbox.config_dir(h) / 'config.toml').write_text(
            '[integrations]\nsteam = true\ndesktop = false\nheroic = true\n'
            '[runner]\nbackend = "proton"\n')
        data = tests.sandbox.data_dir(h)
        data.mkdir(parents=True)
        (data / 'games.json').write_text(json.dumps({'version': 1, 'games': {'test-game': {
            'slug': 'test-game', 'display_name': 'Test Game', 'exe': str(self.exe),
            'compatdata': str(self.game_dir), 'wine_prefix': str(self.game_dir / 'pfx'),
            'launcher': str(self.game_dir / 'launch.sh'), 'source': 'install',
            'install_base': str(h / 'Games/FitGirl'), 'steam_appid': None,
            'has_desktop': False, 'artwork_dir': None, 'heroic_app_name': None}}}))

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, check=True):
        env = {**os.environ, **tests.sandbox.home_env(self.home), 'STEAMGRIDDB_API_KEY': ''}
        if '--check-integrity' in args:         # hashes a Wine prefix: Linux only (needs 'proton')
            env['NEXUS_FEATURES'] = f"{env.get('NEXUS_FEATURES', '')},proton"
        r = subprocess.run([sys.executable, str(CLI), *args], env=env, text=True,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        if check and r.returncode != 0:
            self.fail(f"{args} exited {r.returncode}\n{r.stdout}\n{r.stderr}")
        return r

    def shortcuts(self):
        with open(self.sc, 'rb') as f:
            return list(vdf.binary_load(f)['shortcuts'].values())

    def registry(self):
        return json.loads((tests.sandbox.data_dir(self.home) / 'games.json')
                          .read_text())['games']['test-game']

    def test_history_json_counts_sessions_per_game(self):
        """w-91: --history --json carries by_game, Your save's sessions."""
        lines = [{'slug': 'test-game', 'source': 'nexus', 'name': 'Test Game',
                  'start': f'2026-10-{d:02}T20:00:00', 'end': f'2026-10-{d:02}T21:00:00',
                  'minutes': 60.0} for d in (1, 2, 3)]
        lines.append(dict(lines[0], slug='steam-5', name='Five'))
        (tests.sandbox.data_dir(self.home) / 'sessions.jsonl').write_text(
            ''.join(json.dumps(x) + '\n' for x in lines))
        out = json.loads(self.cli('--history', '--json').stdout)
        self.assertEqual(out['by_game'], {'steam-5': {'sessions': 1},
                                          'test-game': {'sessions': 3}})

    def test_insights_json_from_temp_sessions(self):
        """w-138: --insights --json reads sessions.jsonl, the Library cache and
        the facts index, with no network; a missing cache is not an error."""
        today = datetime.now().date()
        lines = [{'slug': 'test-game', 'source': 'nexus', 'name': 'Test Game',
                  'start': f'{today - timedelta(days=d)}T20:00:00', 'end': '', 'minutes': 60.0}
                 for d in (0, 1, 2)]
        data = tests.sandbox.data_dir(self.home)
        (data / 'sessions.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in lines))
        out = json.loads(self.cli('--insights', '--json').stdout)
        self.assertEqual((out['v'], out['today'], out['streak']['now']), (1, str(today), 3))
        self.assertEqual(out['backlog']['never'], 0)
        self.assertEqual(out['space'], [])
        cache = tests.sandbox.cache_dir(self.home)
        cache.mkdir(parents=True, exist_ok=True)
        (cache / 'library.json').write_text(json.dumps({'args': [], 'data': {'games': [
            {'slug': 'big', 'display_name': 'Big', 'disk_bytes': 5000, 'installed': True}]}}))
        out = json.loads(self.cli('--insights', '--json').stdout)
        self.assertEqual(out['space'], [{'slug': 'big', 'bytes': 5000, 'idle_days': None}])
        self.assertEqual(out['backlog']['never'], 1)
        self.assertIn('3 days', self.cli('--insights').stdout)

    def test_corrupt_shortcuts_is_never_overwritten(self):
        if steam_running():
            self.skipTest("Steam is running")
        self.sc.write_bytes(b'\x00garbage\x08\x08')
        r = self.cli('--steam', 'test-game', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.sc.read_bytes(), b'\x00garbage\x08\x08')

    def test_truncated_shortcuts_still_gives_valid_json(self):
        # python-vdf raises SyntaxError on a file Steam is halfway through
        # rewriting; every --json command must still print JSON.
        self.sc.write_bytes(vdf.binary_dumps({'shortcuts': {'0': dict(self.OTHER)}})[:-7])
        for args in (['--list', '--json'], ['--library', '--json'], ['--running', '--json']):
            r = self.cli(*args)
            json.loads(r.stdout)                    # raises if it isn't JSON

    def test_unreadable_shortcuts_orphan_nothing(self):
        cd = self.steam / 'steamapps' / 'compatdata' / str(0x9000_0001)
        cd.mkdir(parents=True)
        base = self.home / 'Games/FitGirl'
        self.assertEqual([o['appid'] for o in fi_sandbox(self, fi.find_orphan_compatdata, base)],
                         [0x9000_0001])
        self.sc.write_bytes(b'\x00garbage\x08\x08')
        self.assertEqual(fi_sandbox(self, fi.find_orphan_compatdata, base), [])

    def test_json_guard_reports_internal_errors(self):
        r = self.cli('--library', '--json', check=False)
        self.assertEqual(r.returncode, 0)
        # An exception anywhere ends in one JSON error object, not a traceback.
        env = {**os.environ, **tests.sandbox.home_env(self.home)}
        code = ("import sys; sys.argv=['nexus-cli','--list','--json'];"
                "import nexus.cli.entry as c; c._main=lambda: 1/0; c.main()")
        r = subprocess.run([sys.executable, '-c', code], env=env, text=True,
                           capture_output=True, cwd=str(REPO), timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)['error']['kind'], 'internal')
        self.assertIn("ZeroDivisionError", r.stderr.splitlines()[-1])

    def test_malformed_heroic_entries_are_skipped_not_fatal(self):
        # Valid JSON with nulls where Heroic usually has objects must not crash
        # --heroic / --remove-heroic, and the odd entries are left as they were.
        lib = self.heroic / 'sideload_apps' / 'library.json'
        lib.write_text(json.dumps({'games': [None, 'junk', {'app_name': 'x', 'install': None},
                                             {'app_name': 'otherapp',
                                              'install': {'executable': '/opt/other.exe'}}]}))
        self.cli('--heroic', 'test-game')
        games = json.loads(lib.read_text())['games']
        self.assertEqual(games[:3], [None, 'junk', {'app_name': 'x', 'install': None}])
        self.assertEqual(len(games), 5)
        app = self.registry()['heroic_app_name']
        (self.heroic / 'GamesConfig' / f'{app}.json').write_text('[]')
        self.cli('--heroic', 'test-game')               # a non-object GamesConfig too
        self.cli('--remove-heroic', 'test-game')
        self.assertEqual(len(json.loads(lib.read_text())['games']), 4)

    @linux_only
    def test_launch_profile_everywhere_and_preserved_fields(self):
        if steam_running():
            self.skipTest("Steam is running")
        self.cli('--steam', 'test-game')
        self.cli('--heroic', 'test-game')
        ours = [e for e in self.shortcuts() if e['AppName'] == 'Test Game']
        self.assertEqual(len(ours), 1)
        appid = ours[0]['appid'] & 0xFFFFFFFF
        self.assertEqual(self.registry()['steam_appid'], appid)

        # The user edits the shortcut inside Steam...
        data = {'shortcuts': {str(i): e for i, e in enumerate(self.shortcuts())}}
        for e in data['shortcuts'].values():
            if e['AppName'] == 'Test Game':
                e['AppName'] = 'Renamed In Steam'
                e['tags'] = {'0': 'RPG'}
                e['LaunchOptions'] = 'USER=1 %command%'
        self.sc.write_bytes(vdf.binary_dumps(data))
        # ...then re-adds it: matched by appid, user fields kept.
        self.cli('--steam', 'test-game')
        ours = [e for e in self.shortcuts() if (e['appid'] & 0xFFFFFFFF) == appid]
        self.assertEqual(len(ours), 1)
        self.assertEqual(ours[0]['tags'], {'0': 'RPG'})
        self.assertEqual(ours[0]['LaunchOptions'], 'USER=1 %command%')
        other = [e for e in self.shortcuts() if e['AppName'] == 'Unrelated Game'][0]
        self.assertEqual(other['LaunchOptions'], 'KEEP=1 %command%')

        # Set a launch profile: it lands in all three launchers.
        opts = 'PROTON_LOG=1 gamemoderun mangohud %command% -dx11'
        self.cli('--set-launch', 'test-game', opts)
        ours = [e for e in self.shortcuts() if (e['appid'] & 0xFFFFFFFF) == appid][0]
        self.assertEqual(ours['LaunchOptions'], opts)
        sh = (self.game_dir / 'launch.sh').read_text()
        self.assertIn("export PROTON_LOG=1", sh)
        self.assertIn("exec gamemoderun mangohud", sh)
        self.assertIn("'" + str(self.exe) + "'", sh)          # $ in the path stays literal
        app = self.registry()['heroic_app_name']
        gc = json.loads((self.heroic / 'GamesConfig' / f'{app}.json').read_text())[app]
        self.assertEqual(gc['enviromentOptions'], [{'key': 'PROTON_LOG', 'value': '1'}])
        self.assertTrue(gc['showMangohud'] and gc['useGameMode'])
        self.assertEqual(gc['launcherArgs'], '-dx11')
        self.assertTrue(gc['enableFsync'])                     # untouched default kept
        lib = json.loads((self.heroic / 'sideload_apps/library.json').read_text())
        self.assertIn('otherapp', [g['app_name'] for g in lib['games']])

        # Pin a Proton whose compat-tool name differs from its directory.
        self.cli('--proton', 'test-game', 'proton-custom')
        cfgvdf = vdf.loads((self.steam / 'config/config.vdf').read_text())
        mapping = cfgvdf['InstallConfigStore']['Software']['Valve']['Steam']['CompatToolMapping']
        self.assertEqual(mapping[str(appid)]['name'], 'custom-internal')
        gc = json.loads((self.heroic / 'GamesConfig' / f'{app}.json').read_text())[app]
        self.assertTrue(gc['wineVersion']['bin'].endswith('proton-custom/proton'))
        self.assertIn('proton-custom', (self.game_dir / 'launch.sh').read_text())

        # Clearing the options clears them everywhere but keeps the Proton pin.
        self.cli('--set-launch', 'test-game', '')
        ours = [e for e in self.shortcuts() if (e['appid'] & 0xFFFFFFFF) == appid][0]
        self.assertEqual(ours['LaunchOptions'], '')
        self.assertEqual(self.registry()['launch']['proton'], 'proton-custom')

        info = json.loads(self.cli('--show-launch', 'test-game', '--json').stdout)
        self.assertEqual(info['proton'], 'proton-custom')

        # Backups are capped.
        for _ in range(8):
            self.cli('--set-launch', 'test-game', f'N={_} %command%')
        self.assertLessEqual(len(list(self.cfg.glob('shortcuts.vdf.bak-*'))), fi.BACKUP_KEEP)

    @linux_only
    def test_from_protongen_reads_state_read_only(self):
        if steam_running():
            self.skipTest("Steam is running")
        self.cli('--heroic', 'test-game')
        app = self.registry()['heroic_app_name']
        state = self.home / '.config/protongen/state.toml'
        state.parent.mkdir(parents=True)
        state.write_text(
            f'[game_memory.{fi.protongen_heroic_id(app)}]\n'
            'umu = false\nruntime = "GE-Proton10-1"\n'
            'env = [["PROTON_FSR4_UPGRADE", "1"]]\nwrappers = [["mangohud", ""]]\n'
            'extra_env = ""\ngame_args = ""\n')
        before = state.read_bytes()
        r = self.cli('--from-protongen', 'test-game')
        self.assertIn('Heroic entry', r.stdout)
        self.assertEqual(self.registry()['launch']['env'], [['PROTON_FSR4_UPGRADE', '1']])
        self.assertEqual(state.read_bytes(), before)

    @linux_only
    @needs_profiles
    def test_protongen_default_alias(self):
        """w-181: --protongen-default is the old name of following the base
        profile, which protongen's default profile seeds once."""
        r = self.cli('--protongen-default', 'test-game', check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('no default profile', r.stderr)
        self.cli('--heroic', 'test-game')
        state = self.home / '.config/protongen/state.toml'
        state.parent.mkdir(parents=True)
        # The runtime is named by its compat-tool name; Nexus stores the folder.
        state.write_text(
            '[global_profile]\numu = false\nruntime = "custom-internal"\n'
            'env = [["PROTON_FSR4_UPGRADE", "1"]]\n'
            'wrappers = [["mangohud", ""], ["game-performance", ""]]\n'
            'extra_env = ""\numu_exe = ""\ngame_args = ""\n')
        before = state.read_bytes()
        info = json.loads(self.cli('--show-launch', 'test-game', '--json').stdout)
        self.assertFalse(info['protongen_default']['applied'])
        self.assertEqual(info['base']['state'], 'plain')

        self.cli('--protongen-default', 'test-game')
        launch = self.registry()['launch']
        self.assertEqual(launch['env'], [['PROTON_FSR4_UPGRADE', '1']])
        self.assertEqual(launch['wrappers'], ['game-performance', 'mangohud'])
        self.assertEqual(launch['proton'], 'proton-custom')
        self.assertTrue(self.registry()['launch_base']['follow'])
        self.assertIn('proton-custom', (self.game_dir / 'launch.sh').read_text())
        app = self.registry()['heroic_app_name']
        gc = json.loads((self.heroic / 'GamesConfig' / f'{app}.json').read_text())[app]
        self.assertTrue(gc['showMangohud'])
        info = json.loads(self.cli('--show-launch', 'test-game', '--json').stdout)
        self.assertTrue(info['protongen_default']['applied'])
        self.assertEqual((info['base']['state'], info['base']['stale']), ('follow', False))
        self.assertEqual(state.read_bytes(), before)

        # 'all' never overwrites a game that has options of its own.
        self.cli('--follow-base', 'test-game', 'off')
        self.cli('--set-launch', 'test-game', 'MINE=1 %command%')
        self.cli('--protongen-default', 'all')
        self.assertEqual(self.registry()['launch']['env'], [['MINE', '1']])
        self.assertNotIn('launch_base', self.registry())

    def test_uninstall_keeps_going_only_when_safe(self):
        self.cli('--uninstall', 'test-game', '--yes')
        self.assertFalse(self.game_dir.exists())
        self.assertIn('Unrelated Game', [e['AppName'] for e in self.shortcuts()])

    @linux_only                     # a Wine process found by its WINEPREFIX
    def test_uninstall_refuses_a_running_game(self):
        game = subprocess.Popen(['sleep', '30'], env={**os.environ,
                                                      'WINEPREFIX': str(self.game_dir / 'pfx')})
        try:
            r = self.cli('--uninstall', 'test-game', '--yes', check=False)
        finally:
            game.kill()
            game.wait()
        self.assertEqual(r.returncode, 2, (r.stdout, r.stderr))
        self.assertIn('is running', r.stderr)
        self.assertTrue(self.game_dir.is_dir())
        self.assertIn('test-game', json.loads(
            (tests.sandbox.data_dir(self.home) / 'games.json').read_text())['games'])

    def _leftovers(self):
        snaps = self.home / 'Games/FitGirl/.nexus-snapshots/test-game'
        for name in ('20261020-100000-update', '20261027-090000-manual'):
            (snaps / name / 'pfx').mkdir(parents=True)
            (snaps / name / 'pfx/slot1.sav').write_bytes(b'level 7')
        self.cli('--check-integrity', 'test-game')
        baseline = tests.sandbox.data_dir(self.home) / 'integrity/test-game.json'
        self.assertTrue(baseline.is_file())
        return snaps, baseline

    def test_uninstall_keeps_snapshots_unless_asked_and_drops_the_baseline(self):
        snaps, baseline = self._leftovers()
        r = self.cli('--uninstall', 'test-game', '--yes')
        self.assertIn('2 snapshot(s)', r.stdout)
        self.assertIn('--remove-snapshots', r.stdout)
        self.assertFalse(self.game_dir.exists())
        self.assertFalse(baseline.exists())
        self.assertEqual(len(list(snaps.iterdir())), 2)       # they hold saves: kept

    def test_uninstall_removes_snapshots_when_asked(self):
        snaps, baseline = self._leftovers()
        self.cli('--uninstall', 'test-game', '--yes', '--remove-snapshots')
        self.assertFalse(self.game_dir.exists())
        self.assertFalse(baseline.exists())
        self.assertFalse(snaps.exists())
        self.assertTrue(snaps.parent.is_dir())                 # other games' snapshots live there

    @linux_only                     # a read-only folder that its owner can't empty
    def test_failed_uninstall_keeps_snapshots_and_baseline(self):
        snaps, baseline = self._leftovers()
        stuck = self.game_dir / 'pfx/drive_c/Test Game'
        stuck.chmod(0o500)
        try:
            r = self.cli('--uninstall', 'test-game', '--yes', '--remove-snapshots',
                         check=False)
        finally:
            stuck.chmod(0o700)
        self.assertEqual(r.returncode, 1, (r.stdout, r.stderr))
        self.assertTrue(baseline.exists())
        self.assertEqual(len(list(snaps.iterdir())), 2)

    def test_uninstall_refuses_anything_but_a_slug(self):
        base = self.home / 'Games/FitGirl'
        for bad in ('..', '.', 'test-game/..', '../FitGirl'):
            r = self.cli('--uninstall', bad, '--yes', check=False)
            self.assertEqual(r.returncode, 2, (bad, r.stdout, r.stderr))
        self.assertTrue(self.game_dir.is_dir())
        self.assertTrue((tests.sandbox.data_dir(self.home) / 'games.json').exists())
        self.assertTrue(base.is_dir())

    def test_check_integrity_baseline_change_and_rebaseline(self):
        r = self.cli('--check-integrity', 'test-game')
        self.assertIn('Baseline saved (1 files)', r.stdout)
        self.assertIn('all 1 file(s) match', self.cli('--check-integrity', 'test-game').stdout)
        self.exe.write_bytes(b'\1' * 600_000)                   # same size, other bytes
        r = self.cli('--check-integrity', 'test-game', check=False)
        self.assertEqual(r.returncode, 1, (r.stdout, r.stderr))
        self.assertIn('CHANGED since the baseline', r.stdout)
        self.assertIn('Test$Game.exe', r.stdout)
        self.assertIn('Rebaselining', self.cli('--check-integrity', 'test-game',
                                               '--rebaseline').stdout)
        self.assertIn('all 1 file(s) match', self.cli('--check-integrity', 'test-game').stdout)
        self.exe.unlink()
        r = self.cli('--check-integrity', 'test-game', check=False)
        self.assertEqual(r.returncode, 0)                        # nothing left to check
        self.assertIn('No installed game files', r.stdout)

    @linux_only                     # saves inside a Wine prefix
    def test_save_backup_on_uninstall_then_restore_saves(self):
        games_json = tests.sandbox.data_dir(self.home) / 'games.json'
        registered = games_json.read_text()
        save = self.game_dir / 'pfx/drive_c/users/steamuser/Documents/My Games/Test/slot1.sav'
        save.parent.mkdir(parents=True)
        save.write_bytes(b'level 7')
        self.cli('--uninstall', 'test-game', '--yes', '--save-backup')
        self.assertFalse(self.game_dir.exists())
        self.assertNotIn('test-game', json.loads(games_json.read_text())['games'])
        # Reinstalled: the same entry, an empty prefix.
        games_json.write_text(registered)
        (self.game_dir / 'pfx/drive_c').mkdir(parents=True)
        r = self.cli('--restore-saves', 'test-game')
        self.assertIn('Restored 1 save file(s)', r.stdout)
        self.assertEqual(save.read_bytes(), b'level 7')

    @linux_only                     # saves inside a Wine prefix
    def test_auto_backup_after_a_session_only_when_saves_changed(self):
        """w-247: --backup-saves SLUG --auto (the tracker runs it after a
        session) backs up only changed saves, as <ts>-auto, keeps the newest
        AUTO_KEEP automatic ones and never touches a manual backup."""
        from nexus.cli import savedata
        saves = tests.sandbox.data_dir(self.home) / 'saves' / 'test-game'
        save = self.game_dir / 'pfx/drive_c/users/steamuser/Documents/My Games/Test/slot1.sav'
        save.parent.mkdir(parents=True)
        save.write_bytes(b'level 1')
        self.cli('--backup-saves', 'test-game')                     # a manual one
        manual = [d.name for d in saves.iterdir() if d.is_dir()]
        r = self.cli('--backup-saves', 'test-game', '--auto')
        self.assertIn('unchanged', r.stdout)                         # same as the manual one
        autos = lambda: [d.name for d in sorted((d for d in saves.iterdir()
                                                  if d.name.endswith('-auto')),
                                                 key=savedata.backup_order)]
        self.assertEqual(autos(), [])
        for n in range(2, 7):
            save.write_bytes(b'level %d' % n)
            os.utime(save, (1_700_000_000 + n, 1_700_000_000 + n))
            self.cli('--backup-saves', 'test-game', '--auto')
            self.cli('--backup-saves', 'test-game', '--auto')         # nothing new
        self.assertEqual(len(autos()), savedata.AUTO_KEEP)
        newest = saves / autos()[-1]
        self.assertEqual(next(newest.rglob('slot1.sav')).read_bytes(), b'level 6')
        self.assertTrue(all((saves / m).is_dir() for m in manual))
        r = self.cli('--restore-saves', 'test-game')                  # the newest, an auto one
        self.assertIn(autos()[-1], r.stdout)

    @linux_only
    def test_auto_backup_switched_off_or_no_saves_is_quiet(self):
        cfg = tests.sandbox.config_dir(self.home) / 'config.toml'
        cfg.write_text(cfg.read_text() + '[saves]\nauto_backup = false\n')
        save = self.game_dir / 'pfx/drive_c/users/steamuser/Documents/My Games/Test/slot1.sav'
        save.parent.mkdir(parents=True)
        save.write_bytes(b'x')
        r = self.cli('--backup-saves', 'test-game', '--auto')
        self.assertIn('off', r.stdout)
        self.assertFalse((tests.sandbox.data_dir(self.home) / 'saves').exists())
        cfg.write_text(cfg.read_text().replace('auto_backup = false', 'auto_backup = true'))
        save.unlink()
        r = self.cli('--backup-saves', 'test-game', '--auto')         # exit 0: not a failure
        self.assertIn('No save files', r.stdout)

    def test_restore_saves_without_a_backup_says_so(self):
        r = self.cli('--restore-saves', 'test-game', check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('No save backup found', r.stdout)

    @linux_only                     # Windows: test_install_win covers its native shortcuts
    def test_steam_shortcut_add_then_remove(self):
        if steam_running():
            self.skipTest("Steam is running")
        self.cli('--steam', 'test-game')
        self.assertEqual(sorted(e['AppName'] for e in self.shortcuts()),
                         ['Test Game', 'Unrelated Game'])
        self.assertTrue(self.registry()['steam_appid'])
        self.cli('--remove-steam', 'test-game')
        self.assertEqual([e['AppName'] for e in self.shortcuts()], ['Unrelated Game'])
        other = self.shortcuts()[0]
        self.assertEqual(other['LaunchOptions'], 'KEEP=1 %command%')

    @linux_only                     # a Proton prefix and a launch script
    def test_add_steam_registers_a_game_installed_elsewhere(self):
        if steam_running():
            self.skipTest("Steam is running")
        exe = self.home / 'Elsewhere/Other/pfx/drive_c/Other/Other.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'\0' * 600_000)
        self.cli('--add-steam', str(exe.parents[3]), '--name', 'Other Game')
        self.assertIn('Other Game', [e['AppName'] for e in self.shortcuts()])
        games = json.loads((tests.sandbox.data_dir(self.home) / 'games.json').read_text())
        entry = games['games']['other-game']
        self.assertEqual(entry['exe'], str(exe))
        self.assertTrue(entry['steam_appid'])
        self.assertTrue(exe.exists())                            # nothing was moved
        r = self.cli('--add-steam', str(self.home / 'Nowhere'), check=False)
        self.assertEqual(r.returncode, 1)
        self.cli('--remove-steam', 'other-game')
        self.assertNotIn('Other Game', [e['AppName'] for e in self.shortcuts()])

    def test_prune_lists_then_removes_games_deleted_by_hand(self):
        import shutil
        shutil.rmtree(self.game_dir)
        data = json.loads(self.cli('--prune', '--json').stdout)
        self.assertEqual([s['slug'] for s in data['stale']], ['test-game'])
        self.assertEqual(data['removed'], [])
        self.assertIn('test-game', json.loads(
            (tests.sandbox.data_dir(self.home) / 'games.json').read_text())['games'])
        data = json.loads(self.cli('--prune', '--yes', '--json').stdout)
        self.assertEqual(data['removed'], ['test-game'])
        self.assertNotIn('test-game', json.loads(
            (tests.sandbox.data_dir(self.home) / 'games.json').read_text())['games'])

    def test_prune_keeps_games_on_an_unmounted_drive(self):
        import shutil
        shutil.rmtree(self.home / 'Games')                   # the whole base is gone
        data = json.loads(self.cli('--prune', '--yes', '--json').stdout)
        self.assertEqual(data['removed'], [])
        self.assertEqual(data['skipped'][0]['slug'], 'test-game')

    def test_uninstall_leaves_a_symlinked_game_folder_alone(self):
        elsewhere = self.home / 'elsewhere'
        self.game_dir.rename(elsewhere)
        self.game_dir.symlink_to(elsewhere)
        self.cli('--uninstall', 'test-game', '--yes')
        self.assertTrue((elsewhere / 'pfx/drive_c/Test Game').is_dir())

    def test_doctor_json_is_structured(self):
        data = json.loads(self.cli('--doctor', '--json').stdout)
        groups = {c['group'] for c in data['checks']}
        self.assertIn('Requirements', groups)
        for c in data['checks']:
            self.assertIn(c['status'], ('ok', 'warn', 'fail', 'info'))
            for a in c['actions']:
                self.assertIsInstance(a['args'], list)

    def test_launch_reports_immediate_crash_and_tracks(self):
        if IS_WINDOWS:          # no launch.sh: the exe runs itself (a .cmd stands in)
            exe = self.game_dir / 'game.cmd'
            exe.write_text('@echo boom\r\n@exit /b 3\r\n')
            reg = tests.sandbox.data_dir(self.home) / 'games.json'
            data = json.loads(reg.read_text(encoding='utf-8'))
            data['games']['test-game'].update(exe=str(exe), launcher=None, compatdata=None,
                                              wine_prefix=None, platform='windows',
                                              install_dir=str(self.game_dir))
            reg.write_text(json.dumps(data), encoding='utf-8')
        else:
            launcher = self.game_dir / 'launch.sh'
            launcher.write_text('#!/bin/bash\necho boom\nexit 3\n')
        r = self.cli('--launch', 'test-game', check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('exited immediately with code 3', r.stderr)
        self.assertIn('boom', r.stderr)
        self.assertIsNotNone(self.registry().get('last_played'))
        self.assertFalse(self.registry().get('playtime_seconds'))   # a crash isn't play time

    def test_non_ascii_title_survives_a_console_that_cant_print_it(self):
        # PYTHONIOENCODING=ascii stands in for a Windows console code page.
        reg = tests.sandbox.data_dir(self.home) / 'games.json'
        data = json.loads(reg.read_text(encoding='utf-8'))
        data['games']['test-game']['display_name'] = 'Pokémon Légendes ✓'
        reg.write_text(json.dumps(data), encoding='utf-8')
        env = {**os.environ, **tests.sandbox.home_env(self.home), 'STEAMGRIDDB_API_KEY': '',
               'PYTHONIOENCODING': 'ascii', 'PYTHONUTF8': '0'}
        for args in (['--list'], ['--list', '--json']):
            r = subprocess.run([sys.executable, str(CLI), *args], env=env, capture_output=True,
                               encoding='utf-8', stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('Pokémon Légendes ✓', r.stdout if args == ['--list'] else
                          json.loads(r.stdout)['games'][0]['display_name'])

    def test_list_json_has_disk_and_play_stats(self):
        data = json.loads(self.cli('--list', '--json').stdout)
        self.assertGreater(data['disk']['total'], 0)
        g = data['games'][0]
        self.assertIn('playtime_minutes', g)
        self.assertIn('last_played', g)

    @linux_only
    def test_legacy_dirs_are_migrated_once(self):
        new_data = tests.sandbox.data_dir(self.home)
        old_data = self.home / '.local/share/fitgirl-install'
        new_cfg = tests.sandbox.config_dir(self.home)
        old_cfg = self.home / '.config/fitgirl-install'
        new_data.rename(old_data)
        new_cfg.rename(old_cfg)
        self.cli('--list', '--json')
        for old, new in ((old_data, new_data), (old_cfg, new_cfg)):
            self.assertTrue(new.is_dir() and not new.is_symlink())
            self.assertTrue(old.is_symlink())
            self.assertEqual(old.resolve(), new.resolve())
        self.assertEqual(self.registry()['slug'], 'test-game')
        self.cli('--list', '--json')                  # idempotent
        self.assertTrue(old_data.is_symlink())

    def test_open_url_only_accepts_launcher_schemes(self):
        for bad in ('file:///etc/passwd', 'https://example.com', 'steam://x; rm -rf ~',
                    'steam://rungameid/440//-console', 'steam://exit', 'heroic://launch/../x',
                    'com.epicgames.launcher://apps/a%3Ab%3Ac?action=uninstall',
                    'com.epicgames.launcher://apps/a%3Ab%3A../c?action=launch&silent=true',
                    'com.epicgames.launcher://apps/a%3Ab%3Ac?action=install&x=1',
                    'com.epicgames.launcher://store/p/x', 'https://evil.example/game/x',
                    'goggalaxy://openGameView/x'):
            r = self.cli('--open-url', bad, check=False)
            self.assertEqual(r.returncode, 2, bad)

    def test_library_json_merges_sources(self):
        data = json.loads(self.cli('--library', '--json').stdout)
        self.assertEqual([g['source'] for g in data['games']], ['nexus'])
        self.assertTrue(data['disks'])

    def test_library_json_one_row_per_game(self):
        """w-236: the same game from two sources is one row (the GUI's
        mark_duplicates rule: Nexus before Steam); --every-copy, which the
        GUI asks with, keeps them all for its own setting."""
        apps = self.steam / 'steamapps'
        apps.mkdir(parents=True, exist_ok=True)
        (apps / 'appmanifest_10.acf').write_text(
            '"AppState"\n{\n"appid" "10"\n"name" "Test Game"\n"StateFlags" "4"\n'
            '"installdir" "TestGame"\n}\n')
        games = json.loads(self.cli('--library', '--json').stdout)['games']
        self.assertEqual([(g['slug'], g.get('dup_also')) for g in games],
                         [('test-game', ['steam'])])
        games = json.loads(self.cli('--library', '--json', '--every-copy').stdout)['games']
        self.assertEqual(sorted(g['slug'] for g in games), ['steam-10', 'test-game'])
        self.assertFalse(any('dup_of' in g or 'dup_also' in g for g in games))

    def test_library_play_time_adds_heroic_minutes(self):
        # A Nexus game added to Heroic gets Heroic's timed minutes on top of
        # its own (--launch) seconds; last played is the later of the two.
        self.cli('--heroic', 'test-game')
        app = self.registry()['heroic_app_name']
        reg = tests.sandbox.data_dir(self.home) / 'games.json'
        data = json.loads(reg.read_text())
        data['games']['test-game'].update(playtime_seconds=600,
                                          last_played='2026-01-01T10:00:00')
        reg.write_text(json.dumps(data))
        (self.heroic / 'store').mkdir()
        (self.heroic / 'store' / 'timestamp.json').write_text(json.dumps({
            app: {'firstPlayed': '2026-08-14T10:28:55.092Z',
                  'lastPlayed': '2026-08-29T16:39:27.738Z', 'totalPlayed': 741},
            'junk': None}))
        g = json.loads(self.cli('--library', '--json').stdout)['games'][0]
        self.assertEqual(g['playtime_minutes'], 751)
        self.assertTrue(g['last_played'].startswith('2026-08-29'))

    def test_game_facts_json_from_cache_with_gamedb_off(self):
        sys.path.insert(0, str(REPO))
        from nexus import hltb
        apps = self.steam / 'steamapps'
        apps.mkdir(parents=True, exist_ok=True)
        (apps / 'appmanifest_10.acf').write_text(
            '"AppState"\n{\n"appid" "10"\n"name" "Ten"\n"StateFlags" "4"\n'
            '"installdir" "Ten"\n}\n')
        reg = tests.sandbox.data_dir(self.home) / 'games.json'
        data = json.loads(reg.read_text())
        data['games']['test-game']['umu_gameid'] = 'umu-20'
        data['games']['sideloaded'] = {**data['games']['test-game'], 'slug': 'sideloaded',
                                       'display_name': 'Sideloaded', 'umu_gameid': None}
        reg.write_text(json.dumps(data))
        cache = tests.sandbox.cache_dir(self.home)
        (cache / 'store').mkdir(parents=True)
        for appid, name, cats, soon, genres in (
                (10, 'Ten', [{'id': 2, 'name': 'Single-player'}], False, ['Action', 'RPG']),
                (20, 'Twenty', [{'id': 9, 'name': 'Co-op'}], False, ['Indie', 'Early Access'])):
            (cache / 'store' / f'{appid}.json').write_text(json.dumps({
                'v': 2, 'name': name, 'blurb': 'b', 'genres': genres,
                'developers': [f'{name} Studio'], 'publishers': ['Pub'],
                'categories': cats, 'release': 'Sep 17, 2020', 'coming_soon': soon}))
        hit = cache / 'hltb' / f"{hltb.title_key('Ten')}.json"
        hit.parent.mkdir()
        hit.write_text(json.dumps({'hit': {'main': 12.5, 'plus': 20, 'complete': 30}}))
        out = json.loads(self.cli('--game-facts', '--json').stdout)
        self.assertEqual(set(out['games']), {'steam-10', 'test-game'})
        ten, rep = out['games']['steam-10'], out['games']['test-game']
        self.assertEqual((ten['developers'], ten['year'], ten['genres'], ten['modes'],
                          ten['status'], ten['length']['main'], ten['length']['source']),
                         (['Ten Studio'], 2020, ['Action', 'RPG'], ['single'], 'released',
                          12.5, 'hltb'))
        self.assertEqual((rep['appid'], rep['genres'], rep['modes'], rep['status'],
                          rep['length'], rep['igdbSlug']),
                         (20, ['Indie'], ['coop'], 'early_access', None, None))
        self.assertIsNone(out['fill'])
        self.assertEqual(json.loads((cache / 'facts.json').read_text())['games'], out['games'])
        self.assertIn('2 of 2 games', self.cli('--game-facts').stdout)

    def test_library_owned_adds_uninstalled_and_installing_games(self):
        sys.path.insert(0, str(REPO))
        from nexus import gamedb
        apps = self.steam / 'steamapps'
        apps.mkdir(parents=True, exist_ok=True)
        for appid, name, flags, extra in ((10, 'Ten Installed', 4, ''),
                                          (20, 'Twenty Downloading', 1026,
                                           '"BytesDownloaded" "50"\n"BytesToDownload" "200"\n')):
            (apps / f'appmanifest_{appid}.acf').write_text(
                f'"AppState"\n{{\n"appid" "{appid}"\n"name" "{name}"\n'
                f'"StateFlags" "{flags}"\n"installdir" "{name}"\n{extra}}}\n')
        token = 'gdb_' + 'a' * 43
        url = gamedb.check_url('https://gamedb.test')
        cache = tests.sandbox.cache_dir(self.home) / 'gamedb'
        cache.mkdir(parents=True)
        (cache / 'summary.json').write_text(json.dumps({
            'fingerprint': gamedb._fingerprint(url, token), 'fetched_at': 0,
            'data': {'library': [{'appid': a, 'title': t, 'playtimeMinutes': 5}
                                 for a, t in ((10, 'Ten'), (20, 'Twenty'), (30, 'Thirty'),
                                              (228980, 'Steamworks Common Redistributables'))]}}))
        store = self.heroic / 'store_cache'
        store.mkdir()
        (store / 'legendary_library.json').write_text(json.dumps({'library': [
            {'app_name': 'Inst', 'title': 'Installed Epic', 'is_installed': True,
             'install': {'install_path': '/x', 'install_size': '1 GiB', 'is_dlc': False}},
            {'app_name': 'Own', 'title': 'Owned Epic', 'is_installed': False,
             'install': {'install_size': '2 GiB', 'is_dlc': False}},
            {'app_name': 'Dlc', 'title': 'Some DLC', 'is_installed': False,
             'install': {'is_dlc': True}}]}))
        (self.heroic / 'store').mkdir()
        (self.heroic / 'store' / 'download-manager.json').write_text(json.dumps(
            {'finished': [], 'queue': [{'params': {'appName': 'Own', 'runner': 'legendary'}}]}))
        env = {**os.environ, **tests.sandbox.home_env(self.home), 'STEAMGRIDDB_API_KEY': '',
               'NEXUS_GAMEDB_TOKEN': token,
               'NEXUS_GAMEDB_URL': url}

        def library(*extra):
            r = subprocess.run([sys.executable, str(CLI), '--library', '--json', *extra],
                               env=env, text=True, capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return {g['slug']: g for g in json.loads(r.stdout)['games']}
        plain = library()
        self.assertEqual(sorted(plain), ['heroic-legendary-Inst', 'steam-10', 'test-game'])
        self.assertTrue(all(g['installed'] for g in plain.values()))
        games = library('--owned')
        self.assertTrue(games['steam-10']['installed'])
        for k in ('phase', 'rate', 'eta'):
            self.assertIn(k, games['steam-20']['installing'])
        self.assertEqual({k: games['steam-20']['installing'][k] for k in ('done', 'total', 'paused')},
                         {'done': 50, 'total': 200, 'paused': False})
        self.assertFalse(games['steam-20']['installed'])
        self.assertFalse(games['steam-30']['installed'])
        self.assertEqual(games['steam-30']['install_url'], 'steam://install/30')
        self.assertEqual(games['steam-30']['playtime_minutes'], 5)
        self.assertNotIn('steam-228980', games)                  # a tool, not a game
        own = games['heroic-legendary-Own']
        self.assertFalse(own['installed'])
        self.assertIn('installing', own)                          # in Heroic's queue
        self.assertIsNone(own['disk_bytes'])                      # not on disk yet
        self.assertEqual(own['download_bytes'], 2 << 30)
        self.assertNotIn('heroic-legendary-Dlc', games)
        self.assertTrue(games['heroic-legendary-Inst']['installed'])

    @linux_only                     # compatdata prefixes; the freedesktop Trash
    def test_cleanup_quarantine_and_trash(self):
        cd = self.steam / 'steamapps' / 'compatdata'
        stray = cd / '2999999999'
        (stray / 'pfx').mkdir(parents=True)
        (stray / 'pfx' / 'junk').write_bytes(b'x' * 1000)
        sc = self.steam / 'steamapps' / 'shadercache' / '555'
        sc.mkdir(parents=True)
        (sc / 'cache').write_bytes(b'y' * 500)
        data = json.loads(self.cli('--cleanup-scan', '--json').stdout)
        ids = {c['id']: c for c in data['candidates']}
        pid = f"orphan-prefix:{stray}"
        sid = f"shadercache:{sc}"
        self.assertIn(pid, ids)
        self.assertIn(sid, ids)
        self.assertEqual(ids[pid]['action'], 'quarantine')
        # Unknown ids are refused, nothing touched.
        r = self.cli('--cleanup', 'shadercache:/etc', '--yes', check=False)
        self.assertEqual(r.returncode, 1)
        self.cli('--cleanup', pid, sid, '--yes')
        self.assertFalse(stray.exists())
        self.assertFalse(sc.exists())
        q = json.loads(self.cli('--cleanup-scan', '--json').stdout)['quarantine']
        self.assertEqual([x['name'] for x in q], ['2999999999'])
        self.cli('--quarantine-restore', '2999999999')
        self.assertTrue((stray / 'pfx' / 'junk').exists())
        # The shader cache went to the (sandbox) Trash, not into the void.
        trash = self.home / '.local/share/Trash/files'
        self.assertTrue(any(trash.glob('555*')))

    def test_running_json(self):
        data = json.loads(self.cli('--running', '--json').stdout)
        self.assertIsInstance(data['playing'], list)

    def test_corrupt_registry_is_quarantined(self):
        reg = tests.sandbox.data_dir(self.home) / 'games.json'
        reg.write_text('{not json')
        r = self.cli('--list', '--json')
        # Falls back to a filesystem scan instead of an empty library.
        self.assertEqual([g['source'] for g in json.loads(r.stdout)['games']], ['scan'])
        self.assertTrue(list(reg.parent.glob('games.json.corrupt-*')))


if __name__ == '__main__':
    unittest.main()


class BaseProfile(unittest.TestCase):
    """w-181: the base launch profile's flags, run as the real CLI against
    the Sandbox home (its game, Steam, Heroic and Protons)."""
    setUp, tearDown, cli, registry = Sandbox.setUp, Sandbox.tearDown, Sandbox.cli, Sandbox.registry
    ACCOUNT, OTHER = Sandbox.ACCOUNT, Sandbox.OTHER

    def base_json(self):
        return json.loads(self.cli('--base-profile', '--json').stdout)

    def show(self):
        return json.loads(self.cli('--show-launch', 'test-game', '--json').stdout)

    @linux_only
    @needs_profiles
    def test_show_json_counts(self):
        state = self.home / '.config/protongen/state.toml'
        state.parent.mkdir(parents=True)
        state.write_text('[global_profile]\nruntime = "GE-Proton10-1"\n'
                         'env = [["PROTON_FSR4_UPGRADE", "1"]]\nwrappers = [["mangohud", ""]]\n')
        info = self.base_json()
        self.assertEqual(info['counts'], {'follow': 0, 'own_changes': 0, 'not_following': 1, 'steam': 0, 'reach': 0})
        self.assertEqual(info['games'], {'test-game': 'plain'})
        self.assertEqual(info['launch_options'], 'PROTON_FSR4_UPGRADE=1 mangohud %command%')
        self.assertEqual((info['rev'], info['new_games'], info['profile']['proton']),
                         (1, True, 'GE-Proton10-1'))
        self.assertEqual(info['imported']['from'], 'protongen')
        self.assertLessEqual({'this_pc', 'tiles'}, set(info))
        self.assertTrue((tests.sandbox.data_dir(self.home) / 'launch_base.json').is_file())
        self.cli('--base-new-games', 'off')
        self.assertFalse(self.base_json()['new_games'])
        self.assertFalse(info['imported']['seen'])
        self.cli('--base-seen')                       # Settings' "Got it" (w-186)
        self.assertTrue(self.base_json()['imported']['seen'])

    @linux_only
    @needs_profiles
    def test_follow_on_off(self):
        self.cli('--set-base', 'NEW=1 gamemoderun %command%')
        r = self.cli('--follow-base', 'test-game', 'on')
        self.assertIn('follows your base profile', r.stdout)
        self.assertEqual(self.registry()['launch']['env'], [['NEW', '1']])
        self.assertIn('NEW=', (self.game_dir / 'launch.sh').read_text())
        self.assertEqual(self.show()['base']['state'], 'follow')
        r = self.cli('--base-perf', 'fps=60')
        self.assertIn('reaches 1 game', r.stdout)
        show = self.show()
        self.assertTrue(show['base']['stale'])
        self.assertIn('DXVK_FRAME_RATE=60', show['launch_options'])
        self.cli('--base-edit', '--try-unset', 'NEW')
        self.assertNotIn('NEW', dict(self.registry()['launch']['env']))
        self.cli('--follow-base', 'test-game', 'off')
        self.assertNotIn('launch_base', self.registry())
        self.assertIn('DXVK_FRAME_RATE', dict(self.registry()['launch']['env']))

    @linux_only
    @needs_profiles
    def test_reset_to_base_keys(self):
        self.cli('--follow-base', 'test-game', 'on')
        self.cli('--keep-try', 'test-game', '--try-env', 'A=1', '--try-env', 'B=2')
        self.assertEqual(self.show()['base']['changes'], ['A', 'B'])
        self.cli('--reset-to-base', 'test-game', 'A')
        self.assertEqual(self.show()['base']['changes'], ['B'])
        r = self.cli('--reset-to-base', 'test-game', 'NOPE', check=False)
        self.assertEqual(r.returncode, 1)
        self.cli('--reset-to-base', 'test-game')
        self.assertEqual(self.show()['base']['n_changes'], 0)

    @linux_only
    @needs_profiles
    def test_apply_base_all_keeps_game_owned(self):
        path = tests.sandbox.data_dir(self.home) / 'games.json'
        reg = json.loads(path.read_text())
        reg['games']['other'] = {'slug': 'other', 'display_name': 'Other', 'exe': None,
                                 'compatdata': None, 'wine_prefix': None, 'launcher': None,
                                 'source': 'install', 'steam_appid': None, 'has_desktop': False}
        path.write_text(json.dumps(reg))
        self.cli('--set-launch', 'test-game', 'MINE=1 %command%')
        self.cli('--set-base', 'NEW=1 %command%')
        res = json.loads(self.cli('--apply-base-all', '--json').stdout)
        self.assertEqual(res, {'followed': ['other'], 'kept_plain': ['test-game']})
        reg = json.loads(path.read_text())['games']
        self.assertEqual(reg['test-game']['launch']['env'], [['MINE', '1']])
        self.assertNotIn('launch_base', reg['test-game'])
        self.assertEqual(reg['other']['launch']['env'], [['NEW', '1']])
        self.assertEqual(self.base_json()['counts']['follow'], 1)

    @linux_only
    @needs_profiles
    def test_show_launch_has_tiles(self):
        """w-182: the game page's tiles, This PC and the game's facts, from cached
        PCGamingWiki only (nothing fetched)."""
        path = tests.sandbox.data_dir(self.home) / 'games.json'
        reg = json.loads(path.read_text())
        reg['games']['test-game']['umu_gameid'] = 'umu-4321'
        path.write_text(json.dumps(reg))
        cache = tests.sandbox.cache_dir(self.home) / 'pcgw'
        cache.mkdir(parents=True)
        (cache / '4321.json').write_text(json.dumps(
            {'support': {'Ray tracing': 'true'}, 'apis': [], 'fixes': [],
             'upscaling_tech': ['FSR 3'], 'framegen_tech': []}))
        (self.exe.parent / 'nvngx_dlss.dll').write_bytes(b'')
        self.cli('--set-launch', 'test-game', 'DXVK_FRAME_RATE=60 %command%')
        info = self.show()
        self.assertEqual([c['id'] for c in info['tiles']],
                         ['display', 'upscaling', 'raytracing', 'performance', 'overlays',
                          'input', 'fixes', 'debug'])
        tiles = {t['key']: t for c in info['tiles'] for t in c['tiles']}
        self.assertEqual((tiles['framecap']['value'], tiles['framecap']['owner']), ('60', 'game'))
        self.assertTrue(info['game_facts']['rt'])
        self.assertEqual(info['game_facts']['upscalers'], ['dlss', 'fsr'])
        self.assertIn('tools', info['this_pc'])
        base = self.base_json()
        self.assertIn('rt', base['this_pc'])
        self.assertEqual(len(base['tiles']), 8)
        # w-184: the base profile itself (the game page previews Reset to base
        # from it) and lsfg-vk's dll path (for its environment mode).
        self.assertEqual(set(info['base']['profile']), {'env', 'wrappers', 'args', 'proton'})
        self.assertIn('lsfg_dll', info)

    @linux_only
    @needs_profiles
    def test_this_pc_set(self):
        self.cli('--this-pc-set', 'hdr=on', 'gpu_gen=rdna4')
        pc = json.loads(self.cli('--this-pc', '--json').stdout)
        self.assertEqual((pc['hdr'], pc['gen'], pc['rdna4'], pc['rt']), (True, 'rdna4', True, True))
        self.assertEqual(pc['overrides'], {'hdr': True, 'gpu_gen': 'rdna4'})
        self.assertEqual(self.base_json()['this_pc']['hdr'], True)
        self.cli('--this-pc-set', 'hdr=auto')
        pc = json.loads(self.cli('--this-pc', '--json').stdout)
        self.assertEqual(pc['overrides'], {'gpu_gen': 'rdna4'})
        for bad in (['hdr=maybe'], ['nope=on'], ['gpu_gen=rdna9'], ['hdr']):
            r = self.cli('--this-pc-set', *bad, check=False)
            self.assertEqual(r.returncode, 2, bad)

    def test_windows_refuses_base_flags_and_creates_nothing(self):
        env = {**os.environ, **tests.sandbox.home_env(self.home),
               'NEXUS_FEATURES': '-launch_profiles'}
        for args in (['--base-profile'], ['--set-base', 'A=1 %command%'],
                     ['--base-perf', 'fps=60'], ['--base-new-games', 'off'],
                     ['--follow-base', 'test-game', 'on'], ['--reset-to-base', 'test-game'],
                     ['--apply-base-all'], ['--base-edit', '--try-env', 'A=1'],
                     ['--protongen-default', 'all'], ['--this-pc'], ['--this-pc-set', 'hdr=on'],
                     ['--base-seen']):
            r = subprocess.run([sys.executable, str(CLI), *args], env=env, text=True,
                               capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(r.returncode, 2, (args, r.stdout, r.stderr))
        r = subprocess.run([sys.executable, str(CLI), '--show-launch', 'test-game', '--json'],
                           env=env, text=True, capture_output=True, timeout=60)
        self.assertIsNone(json.loads(r.stdout)['base'])
        self.assertFalse((tests.sandbox.data_dir(self.home) / 'launch_base.json').exists())


class SteamGridDB(unittest.TestCase):
    """Variants, picks and art overlays with the network mocked out and every
    path pointed at a temp dir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.patches = [
            patch_cli('ARTWORK_DIR', root / 'art'),
            patch_cli('SGDB_CACHE', root / 'cache'),
            patch_cli('load_config', lambda: {'api_key': 'k'}),
        ]
        for p in self.patches:
            p.start()
        self.calls = []

        def fake_json(path, key):
            self.calls.append(path)
            if path.startswith('/games/steam/'):
                return {'id': 42}, None
            if path.startswith('/search/autocomplete/'):
                return [{'id': 7}], None
            if path.startswith('/heroes/game/42'):
                return [{'id': 1, 'url': 'https://cdn2.steamgriddb.com/hero/a.png',
                         'thumb': 'https://cdn2.steamgriddb.com/hero_thumb/a.jpg',
                         'width': 1920, 'height': 620, 'style': 'alternate'},
                        {'id': 2, 'url': 'https://evil.example/x.png'}], None
            return [], None
        self.patches.append(patch_cli('_sgdb_json', fake_json))

        def fake_download(url, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'img')
            return dest
        self.patches.append(patch_cli('_download', fake_download))
        for p in self.patches[3:]:
            p.start()
        self.steam = {'slug': 'steam-10', 'source': 'steam', 'appid': 10,
                      'display_name': 'Ten', 'hero': '/steam/librarycache/hero.jpg'}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_game_id_by_appid_then_cached(self):
        self.assertEqual(fi.sgdb_game_id(self.steam, 'k'), (42, None))
        self.assertEqual(fi.sgdb_game_id(self.steam, 'k'), (42, None))
        self.assertEqual(self.calls.count('/games/steam/10'), 1)

    def test_pinned_match_wins_and_reset_clears_art(self):
        d = fi.art_dir_for(self.steam)
        d.mkdir(parents=True)
        (d / 'sgdb.json').write_text('{"id": 99, "name": "Right"}')
        self.assertEqual(fi.sgdb_game_id(self.steam, 'k'), (99, None))
        self.assertEqual(self.calls, [])
        (d / 'hero.png').write_bytes(b'x')
        (d / 'picks.json').write_text('{"hero": {"url": "u"}}')
        with patch_cli('_game_by_id', lambda i: self.steam):
            fi.cmd_set_sgdb('steam-10', None, None, True)
        self.assertFalse((d / 'sgdb.json').exists())
        self.assertFalse((d / 'hero.png').exists())
        self.assertFalse((d / 'picks.json').exists())
        self.assertEqual(fi.sgdb_game_id(self.steam, 'k'), (42, None))

    def test_set_sgdb_pins_id(self):
        with patch_cli('_game_by_id', lambda i: self.steam):
            fi.cmd_set_sgdb('steam-10', 5, 'Five', False)
        self.assertEqual(fi.read_sgdb_match(fi.art_dir_for(self.steam)),
                         {'id': 5, 'name': 'Five'})

    def test_search_shapes_results(self):
        with patch_cli('_sgdb_json', lambda p, k: (
                [{'id': 3, 'name': 'A', 'release_date': 1500000000, 'verified': True},
                 {'name': 'no id'}], None)):
            res = fi.sgdb_search('a b', 'k')
        self.assertEqual(res['items'], [{'id': 3, 'name': 'A', 'year': 2017, 'verified': True}])

    def test_repack_uses_name_not_shortcut_id(self):
        repack = {'slug': 'r', 'source': 'nexus', 'display_name': 'Some Game',
                  'steam_appid': 3000000000}
        self.assertEqual(fi.sgdb_game_id(repack, 'k'), (7, None))
        self.assertTrue(self.calls[0].startswith('/search/autocomplete/'))

    def test_variants_only_cdn_urls(self):
        res = fi.art_variants(self.steam, 'hero', 0, 'k')
        self.assertEqual([v['id'] for v in res['items']], [1])
        self.assertEqual(res['items'][0]['style'], 'alternate')
        fi.art_variants(self.steam, 'hero', 0, 'k')              # cached for a day
        self.assertEqual(sum(c.startswith('/heroes/') for c in self.calls), 1)

    def test_pick_overrides_source_art_and_reset_restores(self):
        from unittest import mock
        with patch_cli('_game_by_id', lambda ident: dict(self.steam)):
            fi.cmd_set_art('steam-10', 'hero', 'https://cdn2.steamgriddb.com/hero/a.png', False)
            d = fi.ARTWORK_DIR / 'steam-10'
            self.assertEqual(json.loads((d / 'picks.json').read_text())['hero']['url'],
                             'https://cdn2.steamgriddb.com/hero/a.png')
            g = dict(self.steam)
            fi.overlay_art(g)
            self.assertEqual(g['hero'], str(d / 'hero.png'))     # pick beats Steam's file
            fi.cmd_set_art('steam-10', 'hero', None, True)
            g = dict(self.steam)
            fi.overlay_art(g)
            self.assertEqual(g['hero'], '/steam/librarycache/hero.jpg')
            self.assertFalse(list(d.glob('hero.*')))

    def test_set_art_refuses_other_hosts(self):
        from unittest import mock
        with patch_cli('_game_by_id', lambda ident: dict(self.steam)), \
                self.assertRaises(SystemExit):
            fi.cmd_set_art('steam-10', 'hero', 'https://evil.example/x.png', False)

    def test_miss_is_remembered(self):
        from unittest import mock
        with patch_cli('_sgdb_json', lambda p, k: (None, 'none')):
            self.assertEqual(fi.sgdb_game_id({'slug': 'x', 'display_name': 'Nope'}, 'k'),
                             (None, 'none'))
        # A second lookup doesn't hit the network for a week.
        with patch_cli('_sgdb_json', side_effect=AssertionError):
            self.assertEqual(fi.sgdb_game_id({'slug': 'x', 'display_name': 'Nope'}, 'k'),
                             (None, 'none'))

    def test_fill_art_fills_only_gaps_once_a_day(self):
        from unittest import mock
        from nexus import steamlib
        bare = {'slug': 'steam-10', 'source': 'steam', 'appid': 10, 'display_name': 'Ten'}
        full = {'slug': 'steam-11', 'source': 'steam', 'appid': 11, 'display_name': 'Eleven',
                'hero_url': 'https://cdn/x', 'logo_url': 'https://cdn/y', 'wide_url': 'https://z'}
        with patch_cli('managed_entries', lambda *a, **k: []), \
                mock.patch.object(steamlib, 'scan', lambda *a, **k: [dict(bare), dict(full)]), \
                mock.patch.object(steamlib, 'heroic_store_games', lambda *a, **k: []), \
                patch_cli('find_heroic_config', lambda: None), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            fi.cmd_fill_art(Path(self.tmp.name), True, True)
            first = json.loads(out.getvalue().splitlines()[-1])
            fi.cmd_fill_art(Path(self.tmp.name), True, True)
            second = json.loads(out.getvalue().splitlines()[-1])
        # Only the bare game's hero exists on SGDB in the fake: 1 image.
        self.assertEqual(first['filled'], 1)
        self.assertTrue((fi.ARTWORK_DIR / 'steam-10' / 'hero.png').exists())
        self.assertFalse((fi.ARTWORK_DIR / 'steam-11').exists())
        self.assertTrue(second['skipped'])

    def test_store_source_games_get_art_by_name_once(self):
        from unittest import mock
        from nexus import sources, steamlib
        epic = {'slug': 'epic-Fig', 'source': 'epic', 'display_name': 'Hades',
                'cover_url': None, 'hero_url': None}
        got = {}

        def fake_json(path, key):
            self.calls.append(path)
            if path.startswith('/search/autocomplete/'):
                return [{'id': 42}], None
            kind = path.split('/')[1]
            return [{'id': 1, 'url': f'https://cdn2.steamgriddb.com/{kind}/a.png'}], None
        with patch_cli('managed_entries', lambda *a, **k: []), \
                patch_cli('_sgdb_json', fake_json), \
                mock.patch.object(steamlib, 'scan', lambda *a, **k: []), \
                mock.patch.object(steamlib, 'heroic_store_games', lambda *a, **k: []), \
                mock.patch.object(sources, 'installed_games', lambda: [dict(epic)]), \
                patch_cli('find_heroic_config', lambda: None), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            fi.cmd_fill_art(Path(self.tmp.name), True, False)
            got = json.loads(out.getvalue().splitlines()[-1])
            # The library and the art picker find the game and its settled id.
            self.assertEqual(fi.cached_sgdb_id(dict(epic)), 42)
            self.assertEqual(fi._game_by_id('epic-Fig')['sgdb_id'], 42)
        d = fi.ARTWORK_DIR / 'epic-Fig'
        self.assertEqual(got['filled'], 4)                      # cover too: Epic has none
        self.assertTrue((d / 'cover.png').exists())
        # A scan's game carries the id: no search at all.
        self.calls.clear()
        self.assertEqual(fi.sgdb_game_id({**epic, 'display_name': 'Renamed', 'sgdb_id': 42},
                                         'k'), (42, None))
        self.assertEqual(self.calls, [])

    def test_store_appid_looks_up_by_steam_id(self):
        g = {'slug': 'epic-Owl', 'source': 'epic', 'display_name': 'Control UE',
             'store_appid': 10}
        self.assertEqual(fi.sgdb_game_id(g, 'k'), (42, None))
        self.assertEqual(self.calls, ['/games/steam/10'])

    def test_network_error_is_not_remembered_as_a_miss(self):
        g = {'slug': 'x', 'display_name': 'Flaky'}
        with patch_cli('_sgdb_json', lambda p, k: (None, 'net')):
            self.assertEqual(fi.sgdb_game_id(g, 'k'), (None, 'net'))
        self.assertEqual(fi.sgdb_game_id(g, 'k'), (7, None))     # asked again, found

    def test_failed_variants_are_not_cached(self):
        with patch_cli('_sgdb_json', lambda p, k: ((None, 'rate') if p.startswith('/heroes/')
                                                   else ({'id': 42}, None))):
            self.assertEqual(fi.art_variants(self.steam, 'hero', 0, 'k')['error'], 'rate')
        res = fi.art_variants(self.steam, 'hero', 0, 'k')
        self.assertEqual(([v['id'] for v in res['items']], res['error']), ([1], None))
        # A thumb on another host falls back to the full image.
        v = fi._variant({'id': 3, 'url': 'https://cdn2.steamgriddb.com/grid/b.webp',
                         'thumb': 'https://evil.example/t.png', 'author': {'name': 'me'}})
        self.assertEqual((v['thumb'], v['author']),
                         ('https://cdn2.steamgriddb.com/grid/b.webp', 'me'))

    def test_save_art_keeps_the_old_file_when_the_download_fails(self):
        d = fi.ARTWORK_DIR / 'g'
        d.mkdir(parents=True)
        (d / 'cover.jpg').write_bytes(b'old')
        with patch_cli('_download', lambda url, dest: None):
            self.assertIsNone(fi.save_art(d, 'cover', 'https://cdn2.steamgriddb.com/grid/a.png'))
        self.assertEqual([p.name for p in d.iterdir()], ['cover.jpg'])
        # An odd extension is saved as .png and replaces the old cover.
        self.assertEqual(fi.save_art(d, 'cover', 'https://cdn2.steamgriddb.com/grid/a.gif'),
                         d / 'cover.png')
        self.assertEqual([p.name for p in d.iterdir()], ['cover.png'])

    def test_reset_of_a_repack_fetches_the_first_match_again(self):
        repack = {'slug': 'rp', 'source': 'nexus', 'display_name': 'Ten', 'steam_appid': None}
        with patch_cli('_game_by_id', lambda ident: dict(repack)), \
                mock.patch('sys.stdout', new_callable=io.StringIO):
            fi.cmd_set_art('rp', 'hero', 'https://cdn2.steamgriddb.com/hero/b.jpg', False)
            d = fi.ARTWORK_DIR / 'rp'
            self.assertTrue((d / 'hero.jpg').exists())
            with patch_cli('_sgdb_json', lambda p, k: (
                    [{'id': 7}] if p.startswith('/search/') else
                    [{'id': 1, 'url': 'https://cdn2.steamgriddb.com/hero/a.png'}], None)):
                fi.cmd_set_art('rp', 'hero', None, True)
        self.assertEqual(sorted(p.name for p in d.glob('hero.*')), ['hero.png'])
        self.assertEqual(json.loads((d / 'picks.json').read_text()), {})

    def test_fill_art_stops_on_a_rate_limit(self):
        from nexus import steamlib
        games = [{'slug': f'steam-{i}', 'source': 'steam', 'appid': i,
                  'display_name': str(i)} for i in range(10, 30)]
        with patch_cli('managed_entries', lambda *a, **k: []), \
                patch_cli('_sgdb_json', lambda p, k: (None, 'rate')), \
                mock.patch.object(steamlib, 'scan', lambda *a, **k: [dict(g) for g in games]), \
                mock.patch.object(steamlib, 'heroic_store_games', lambda *a, **k: []), \
                patch_cli('find_heroic_config', lambda: None), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            fi.cmd_fill_art(Path(self.tmp.name), True, False)
        got = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual((got['filled'], got['error']), (0, 'rate'))
        self.assertFalse(fi._cache_json('misses.json'))     # a rate limit isn't a miss

    def test_parallel_lookups_keep_every_id(self):
        import threading
        ts = [threading.Thread(target=fi._cache_set, args=('ids.json', f'name:{i}', i))
              for i in range(1, 21)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(fi._cache_json('ids.json')), 20)


class SteamGridDBRequests(unittest.TestCase):
    """_sgdb_json against a faked net.get: the key goes in a header, and
    HTTP failures become the short error codes the GUI words."""

    def ask(self, reply=None, error=None):
        from nexus import net
        seen = {}

        def get(url, timeout=20, headers=None, limit=0):
            seen.update(url=url, headers=headers)
            if error is not None:
                raise error
            return reply
        with mock.patch.object(net, 'get', get):
            return fi._sgdb_json('/games/steam/10', 'secret'), seen

    def test_key_in_the_header_and_data_unwrapped(self):
        got, seen = self.ask(b'{"success": true, "data": {"id": 42}}')
        self.assertEqual(got, ({'id': 42}, None))
        self.assertEqual(seen['url'], fi.SGDB_API + '/games/steam/10')
        self.assertEqual(seen['headers'], {'Authorization': 'Bearer secret'})
        self.assertNotIn('secret', seen['url'])

    def test_failures_map_to_short_codes(self):
        from nexus import net
        for status, code in ((401, 'auth'), (403, 'auth'), (404, 'none'), (429, 'rate'),
                             (500, 'net'), (None, 'net')):
            self.assertEqual(self.ask(error=net.NetError('x', status))[0], (None, code), status)
        self.assertEqual(self.ask(b'<html>')[0], (None, 'net'))
        self.assertEqual(self.ask(b'{"success": false}')[0], (None, 'none'))
        self.assertEqual(self.ask(b'[1, 2]')[0], (None, 'none'))
