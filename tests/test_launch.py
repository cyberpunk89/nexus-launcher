"""Launching a game a store install made that needs the store's sign-in
(w-232, Epic): the session tracker's store-auth hook, launch.sh's umu STORE,
and the Steam shortcut that goes through nexus-cli. No network: Epic is
faked by tests.test_epic.FakeGet; every code and token here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import json
import os
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from nexus import net, paths
from nexus.sources import epic
from tests import test_epic as te
from tests.patching import linux_features


def epic_entry(tmp: Path, **epic_kw) -> dict:
    game = tmp / 'games' / 'kestrel-run'
    return {'slug': 'kestrel-run', 'display_name': 'Kestrel Run', 'source': 'install',
            'store': 'epic', 'store_id': 'Kestrel', 'store_lang': 'en-US',
            'wine_prefix': str(game / 'pfx'), 'compatdata': str(game),
            'exe': str(game / 'pfx/drive_c/Games/kestrel-run/Game/Bin/game.exe'),
            'launcher': str(game / 'launch.sh'),
            'epic': {'ns': 'nsk', 'item': 'itemk', 'args': ['-fast'], 'offline': False,
                     'ot': False, **epic_kw}}


class StoreAuth(te.Home):
    """cli/sunshine.cmd_track_session's hook: the exchange code is asked for
    just before the game starts and goes onto the game's own argv only."""

    def setUp(self):
        super().setUp()
        from nexus.cli import registry
        self.tmp = Path(paths.CACHE_DIR).parent
        self.reg = self.tmp / 'games.json'
        self.entry = epic_entry(self.tmp)
        self.started = []
        self.get = te.FakeGet({te.EXCHANGE: {'code': te.XCODE},
                               te.OVT: b'OVT-BYTES-SECRET'})
        te.signed_in()
        from nexus import platform
        self.notified = []
        for p in (mock.patch.object(registry, 'REGISTRY_PATH', self.reg),
                  mock.patch.object(platform, 'notify_local',
                                    lambda title, body: self.notified.append((title, body))),
                  mock.patch.object(net, 'get', self.get),
                  mock.patch.object(net, 'post', lambda url, data, headers=None, timeout=20, **k:
                                    self.get(url, data=data, headers=headers))):
            p.start()
            self.addCleanup(p.stop)
        self.put(self.entry)

    def put(self, entry):
        self.reg.write_text(json.dumps({'version': 1, 'games': {entry['slug']: entry}}))

    def launcher(self, text='#!/bin/bash\nexec true "$@"\n'):
        sh = Path(self.entry['launcher'])
        sh.parent.mkdir(parents=True, exist_ok=True)
        sh.write_text(text)
        return str(sh)

    def session(self, launcher=None, during=None, lingering=()):
        """`lingering`: what game_processes answers, call by call (the game
        the launcher handed over to), then nothing."""
        from nexus.cli import sunshine
        out = self.tmp / 'launch.log'
        ovt = Path(self.entry['wine_prefix']) / 'drive_c/nexus/epic/nskitemk.ovt'
        answers = list(lingering)
        self.ovt_while_lingering = []

        def processes(entry):
            if not answers:
                return []
            self.ovt_while_lingering.append(ovt.exists())
            return answers.pop(0)

        def start(launcher, exe, fh, extra=()):
            self.started.append((launcher, list(extra)))
            ovt = Path(self.entry['wine_prefix']) / 'drive_c/nexus/epic/nskitemk.ovt'
            self.ovt_seen = ovt.exists()
            if during:
                during()
            return 0
        with mock.patch.object(sunshine, '_start_game', start), \
                mock.patch.object(sunshine, 'game_processes', processes), \
                mock.patch.object(sunshine.time, 'sleep'):
            rc, _ = sunshine._run_session('kestrel-run', launcher or self.launcher(), out,
                                          datetime.now())
        return rc, out.read_text(encoding='utf-8')

    def assert_clean(self, *blobs):
        for blob in blobs:
            for bad in (te.XCODE, te.ACCESS, te.REFRESH, 'OVT-BYTES-SECRET'):
                self.assertNotIn(bad, blob)

    def test_tracker_appends_args_and_logs_none(self):
        rc, log = self.session()
        self.assertEqual(rc, 0)
        [(launcher, extra)] = self.started
        self.assertEqual(launcher, self.entry['launcher'])
        self.assertIn(f'-AUTH_PASSWORD={te.XCODE}', extra)
        self.assertEqual(extra[0], '-fast')
        self.assertEqual(len(self.get.of(te.EXCHANGE)), 1)     # fresh, just before the start
        self.assertIn('\n# Epic: signed in for this run\n# store sign-in: ready\n', log)
        self.assertNotIn('\\n', log)                          # real line breaks
        self.assert_clean(log, self.reg.read_text(), Path(self.entry['launcher']).read_text())

    def test_ownership_token_file_is_gone_after_the_game(self):
        self.entry = epic_entry(self.tmp, ot=True)
        self.put(self.entry)
        rc, log = self.session()
        self.assertEqual(rc, 0)
        self.assertTrue(self.ovt_seen)                         # there while the game ran
        self.assertFalse((Path(self.entry['wine_prefix'])
                          / 'drive_c/nexus/epic/nskitemk.ovt').exists())
        self.assert_clean(log)

    def test_ownership_token_file_stays_while_the_handed_over_game_runs(self):
        """A bootstrapper starts the real game and exits: the game still
        needs the token file until it is gone."""
        self.entry = epic_entry(self.tmp, ot=True)
        self.put(self.entry)
        rc, log = self.session(lingering=[[1], [1]])
        self.assertEqual(rc, 0)
        self.assertEqual(self.ovt_while_lingering, [True, True])
        self.assertFalse((Path(self.entry['wine_prefix'])
                          / 'drive_c/nexus/epic/nskitemk.ovt').exists())
        self.assertIn("waited for the game's processes", log)

    def test_sign_in_lapsed_the_game_does_not_start(self):
        self.get.fail[te.EXCHANGE] = (401, {'errorCode': 'x'})
        rc, log = self.session()
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.started, [])
        # started from a Steam shortcut or the app menu, nobody reads the log
        self.assertEqual(self.notified, [(
            "Kestrel Run didn't start", "Sign in to Epic Games again in Nexus › Accounts and keys")])
        self.assertIn("\n# Sign in to Epic Games again; the game wasn't started\n", log)
        self.assertNotIn('\\n', log)
        self.assertNotIn('sign-in: ready', log)
        self.assert_clean(log)

    def test_token_file_goes_on_interrupt_and_terminate_whatever_the_registry_says(self):
        self.entry = epic_entry(self.tmp, ot=True)
        self.put(self.entry)
        ovt = Path(self.entry['wine_prefix']) / 'drive_c/nexus/epic/nskitemk.ovt'

        def moved_then_killed():                # the registry changes under the game
            self.put({**self.entry, 'epic': {**self.entry['epic'], 'ns': 'other'}})
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.session(during=moved_then_killed)
        self.assertTrue(self.ovt_seen)
        self.assertFalse(ovt.exists())
        self.put(self.entry)
        import signal
        before = signal.getsignal(signal.SIGTERM)   # CI's serial run: an earlier test may own it

        def terminated():       # the handler itself: a real SIGTERM kills the runner on Windows
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        with self.assertRaises(SystemExit) as cm:
            self.session(during=terminated)
        self.assertEqual(cm.exception.code, 128 + signal.SIGTERM)
        self.assertFalse(ovt.exists())
        self.assertIs(signal.getsignal(signal.SIGTERM), before)   # put back

    def test_a_killed_runs_token_file_is_swept_next_time(self):
        self.entry = epic_entry(self.tmp, ot=True)
        self.put(self.entry)
        left = Path(self.entry['wine_prefix']) / 'drive_c/nexus/epic/oldleft.ovt'
        left.parent.mkdir(parents=True)
        left.write_bytes(b'x')
        long_ago = time.time() - 13 * 3600           # fresh ones may be another game's, running
        os.utime(left, (long_ago, long_ago))
        fresh = left.with_name('fresh.ovt')
        fresh.write_bytes(b'x')
        self.session()
        self.assertFalse(left.exists())
        self.assertTrue(fresh.exists())

    def test_command_line_loggers_get_no_code(self):
        from nexus.cli import sunshine
        from nexus.launchtiles import logs_command_line
        self.assertTrue(logs_command_line({'WINEDEBUG': '+relay,-all'}))
        self.assertTrue(logs_command_line({'UMU_LOG': '1'}))
        self.assertTrue(logs_command_line({'PROTON_LOG': "'1'"}))
        for quiet in ({'WINEDEBUG': '-all'}, {'PROTON_LOG': '0'}, {'UMU_LOG': ''}, {}):
            self.assertFalse(logs_command_line(quiet), quiet)
        for line in ("export UMU_LOG=1", "export WINEDEBUG='+seh'", "export PROTON_LOG=1"):
            with self.subTest(line=line):
                sh = self.launcher(f'#!/bin/bash\n{line}\nexec true "$@"\n')
                self.assertTrue(sunshine._logs_command_line(sh))
        sh = self.launcher('#!/bin/bash\nexport WINEDEBUG=-all\nexec true "$@"\n')
        self.assertFalse(sunshine._logs_command_line(sh))
        with mock.patch.dict('os.environ', {'WINEDEBUG': '+loaddll'}):
            self.assertTrue(sunshine._logs_command_line(sh))
            self.session(sh)
        self.assertEqual(self.get.of(te.EXCHANGE), [])

    def launch(self, tracker_log, codes):
        """cmd_launch over a fake tracker that writes `tracker_log` after a
        while and then answers wait() from `codes` (None: still running)."""
        from nexus import platform
        from nexus.cli import sunshine
        import subprocess
        self.launcher()
        out = sunshine.launch_log_path('kestrel-run')
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text('# store sign-in: ready\n')           # an old run's: must not count
        codes = list(codes)

        class Proc:
            def wait(self, timeout=None):
                code = codes.pop(0) if codes else None
                if len(codes) == 1:
                    out.write_text(tracker_log)
                if code is None:
                    raise subprocess.TimeoutExpired('tracker', timeout)
                return code
        err = __import__('io').StringIO()
        with mock.patch.object(platform, 'spawn_detached', lambda argv, env=None: Proc()), \
                mock.patch.object(sunshine, 'game_processes', return_value=[]), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': []}), \
                mock.patch('sys.stderr', err):
            try:
                sunshine.cmd_launch(self.tmp / 'games', 'kestrel-run')
                code = 0
            except SystemExit as e:
                code = e.code
        return code, err.getvalue()

    def test_launch_waits_for_the_sign_in(self):
        # a slow refusal (Epic busy, then no): a failure, not "Launched"
        code, err = self.launch("# Sign in to Epic Games again; the game wasn't started\n",
                                [None] * 8 + [1, 1])
        self.assertEqual(code, 1)
        self.assertIn("Sign in to Epic Games again", err)
        # the sign-in is there and the game runs on: launched
        code, err = self.launch("# store sign-in: ready\n", [None] * 8 + [None, None])
        self.assertEqual(code, 0)

    def test_proton_log_run_gets_no_code(self):
        sh = self.launcher('#!/bin/bash\nexport PROTON_LOG=1\nexec true "$@"\n')
        rc, log = self.session(sh)
        self.assertEqual(rc, 0)
        [(_, extra)] = self.started
        self.assertIn('-AUTH_PASSWORD=', extra)
        self.assertEqual(self.get.of(te.EXCHANGE), [])
        self.started.clear()
        with mock.patch.dict('os.environ', {'PROTON_LOG': '1'}):
            self.session()
        self.assertEqual(self.get.of(te.EXCHANGE), [])

    def test_games_without_store_auth_get_nothing(self):
        plain = {**self.entry, 'store': 'gog', 'store_id': '1000002'}
        plain.pop('epic')
        self.put(plain)
        self.session()
        self.assertEqual(self.started[0][1], [])
        self.assertEqual(self.get.calls, [])

    def test_nexus_cli_argv_has_no_code(self):
        """--launch spawns the tracker with the slug and the launcher only."""
        from nexus import platform
        from nexus.cli import sunshine
        self.launcher()
        spawned = []

        class Proc:
            def wait(self, timeout=None):
                return 0
        with mock.patch.object(platform, 'spawn_detached',
                               lambda argv, env=None: spawned.append(argv) or Proc()), \
                mock.patch.object(sunshine, 'game_processes', return_value=[]), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': []}):
            sunshine.cmd_launch(self.tmp / 'games', 'kestrel-run')
        [argv] = spawned
        self.assertEqual(argv[-3:], ['--track-session', 'kestrel-run', self.entry['launcher']])
        self.assertEqual(self.get.calls, [])                   # asked for by the tracker only
        self.assert_clean(' '.join(argv))


class LaunchScript(te.Home):
    """launch.sh of an Epic game run by umu: STORE=egs, so umu-protonfixes
    looks its fixes up under Epic's ids (Heroic does the same)."""

    def test_umu_store_egs(self):
        from nexus.cli import runner
        from nexus.cli.apply import regen_launch_sh
        tmp = Path(paths.CACHE_DIR).parent
        proton = Path('/ge/GE-Proton10-1/proton')
        sh = runner.write_launch_script(tmp / 'a/launch.sh', tmp / 'a', tmp / 'a/pfx',
                                        tmp / 'a/game.exe', 'a', proton, runner='umu',
                                        store='epic')
        self.assertIn('export STORE=egs', sh.read_text())
        for kw in ({'runner': 'umu'}, {'runner': 'proton', 'store': 'epic'},
                   {'runner': 'umu', 'store': 'gog'}):
            with self.subTest(**kw):
                sh = runner.write_launch_script(tmp / 'b/launch.sh', tmp / 'b', tmp / 'b/pfx',
                                                tmp / 'b/game.exe', 'b', proton, **kw)
                self.assertNotIn('STORE=', sh.read_text())
        # the registry's store carries over when launch.sh is written again
        e = {**epic_entry(tmp), 'proton': 'GE-Proton10-1'}
        with mock.patch('nexus.cli.apply.select_runner', return_value='umu'), \
                mock.patch('nexus.cli.apply.resolve_umu_gameid', return_value=None):
            sh = regen_launch_sh(e, {'runner': 'umu'}, proton)
        text = sh.read_text()
        self.assertIn('export STORE=egs', text)
        self.assertNotIn(te.XCODE, text)
        self.assertNotIn('AUTH_PASSWORD', text)


try:
    import vdf
except ImportError:
    vdf = None


@unittest.skipIf(vdf is None, "python-vdf not installed")
@linux_features
class Shortcut(te.Home):
    """A game that needs its store's sign-in at every start runs from Steam
    as `nexus-cli --launch SLUG --from-steam` (Steam can't fetch the code)."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(paths.CACHE_DIR).parent
        self.cfg = self.tmp / 'steam/userdata/111/config'
        self.cfg.mkdir(parents=True)
        self.sc = self.cfg / 'shortcuts.vdf'
        self.sc.write_bytes(vdf.binary_dumps({'shortcuts': {}}))

    def add(self, entry, **kw):
        from nexus.cli import steam
        with mock.patch.object(steam, 'find_steam_userdata', lambda announce=False: self.cfg), \
                mock.patch.object(steam, '_wait_for_steam_closed', lambda: True), \
                mock.patch.object(steam, '_write_compat_mapping') as mapping, \
                mock.patch.object(steam, 'set_steam_compat_tool') as tool, \
                mock.patch.object(steam, '_redirect_compatdata') as redirect, \
                mock.patch.object(steam, '_copy_grid_art'), \
                mock.patch.object(steam, '_stored_appid', lambda slug: None):
            appid = steam.add_steam_shortcut_native(
                entry['display_name'], entry['slug'], Path(entry['exe']),
                Path(entry['compatdata']), Path('/ge/GE-Proton10-1/proton'), None, **kw)
        with open(self.sc, 'rb') as f:
            [sc] = vdf.binary_load(f)['shortcuts'].values()
        return appid, sc, mapping, tool, redirect

    def test_store_auth_game_targets_nexus_launch(self):
        e = epic_entry(self.tmp)
        appid, sc, mapping, tool, redirect = self.add(e, store_auth=True,
                                                      launch_options='-dx11')
        cli, *rest = paths.cli_command()         # from source on Windows: python + a script
        self.assertEqual(sc['Exe'], f'"{cli}"')
        self.assertTrue(sc['LaunchOptions'].endswith('--launch kestrel-run --from-steam'))
        for part in rest:
            self.assertIn(Path(part).name, sc['LaunchOptions'])
        self.assertEqual(sc['StartDir'], str(Path(cli).parent))
        tool.assert_not_called()                     # nexus-cli is a Linux program
        redirect.assert_not_called()
        mapping.assert_called_with(appid, None)
        # the same game without the store's sign-in: the exe through Proton, as before
        appid, sc, mapping, tool, redirect = self.add(e)
        self.assertEqual(sc['Exe'], f'"{e["exe"]}"')
        tool.assert_called_once()

    def test_windows_from_source_argv_kept_whole(self):
        """From source on Windows nexus-cli is python plus a script: the
        shortcut keeps both (only the first would start a bare interpreter)."""
        from nexus import features
        e = epic_entry(self.tmp)
        argv = [r'C:\Py\python.exe', r'C:\My Nexus\nexus\cli\__main__.py']
        with mock.patch.object(features, 'FEATURES', features.WINDOWS), \
                mock.patch('nexus.paths.cli_command', lambda same_python=False: list(argv)):
            appid, sc, mapping, tool, redirect = self.add(e, store_auth=True)
        self.assertEqual(sc['Exe'], f'"{argv[0]}"')
        self.assertEqual(sc['LaunchOptions'],
                         f'"{argv[1]}" --launch kestrel-run --from-steam')

    def test_callers_pass_store_auth_and_skip_heroic(self):
        from nexus.cli import apply
        e = epic_entry(self.tmp)
        with mock.patch.object(apply, 'add_steam_shortcut_native', return_value=7) as add:
            apply.sync_steam(e, {}, None)
        self.assertIs(add.call_args.kwargs['store_auth'], True)
        with mock.patch.object(apply, 'add_heroic_entry') as heroic:
            self.assertIsNone(apply.sync_heroic(e, {}, None))
        heroic.assert_not_called()                   # Heroic would start it signed out
        plain = {k: v for k, v in e.items() if k not in ('store', 'epic')}
        with mock.patch.object(apply, 'add_steam_shortcut_native', return_value=7) as add:
            apply.sync_steam(plain, {}, None)
        self.assertIs(add.call_args.kwargs['store_auth'], False)

    def test_desktop_entry_runs_nexus_launch(self):
        from nexus.cli import desktop
        e = epic_entry(self.tmp)
        with mock.patch.object(desktop, '_desktop_path',
                               lambda slug: self.tmp / f'{slug}.desktop'):
            path = desktop.write_desktop_entry('Kestrel Run', 'kestrel-run',
                                               Path(e['launcher']), None, store_auth=True)
        text = path.read_text()
        self.assertIn('--launch', text)
        self.assertIn('"kestrel-run"', text)
        self.assertNotIn('launch.sh', text)

    def test_from_steam_never_loops_back_into_steam(self):
        from nexus import platform
        from nexus.cli import registry, sunshine
        e = {**epic_entry(self.tmp), 'launch_via': 'steam', 'steam_appid': 0x80000001}
        Path(e['launcher']).parent.mkdir(parents=True, exist_ok=True)
        Path(e['launcher']).write_text('#!/bin/bash\n')
        reg = self.tmp / 'games.json'
        reg.write_text(json.dumps({'version': 1, 'games': {e['slug']: e}}))
        spawned = []

        class Proc:
            def wait(self, timeout=None):
                if timeout:                         # still running after the first look
                    import subprocess
                    raise subprocess.TimeoutExpired('game', timeout)
                return 0
        with mock.patch.object(registry, 'REGISTRY_PATH', reg), \
                mock.patch.object(platform, 'spawn_detached',
                                  lambda argv, env=None: spawned.append(argv) or Proc()), \
                mock.patch.object(sunshine, 'game_processes', return_value=[]), \
                mock.patch.object(sunshine, '_launch_through_steam') as steam, \
                mock.patch.object(sunshine, 'SIGN_IN_WAIT', 0), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': []}):
            with self.assertRaises(SystemExit):     # waits for the game: its exit code
                sunshine.cmd_launch(self.tmp / 'games', 'kestrel-run', from_steam=True)
            steam.assert_not_called()
            self.assertEqual(len(spawned), 1)
            sunshine.cmd_launch(self.tmp / 'games', 'kestrel-run')
            steam.assert_called_once()

    def test_flag_parses(self):
        from nexus.cli import entry
        args = entry.build_parser().parse_args(['--launch', 'kestrel-run', '--from-steam'])
        self.assertIs(args.from_steam, True)


class StoreName(unittest.TestCase):
    def test_third_party_names_match_exactly(self):
        try:
            from nexus.gui.win_downloads import _store_name
        except ImportError:
            self.skipTest("PyQt6 not installed")
        for given, want in (('Origin', "the EA app"), ('EA app', "the EA app"),
                            ('EA', "the EA app"), ('UPlay', "Ubisoft Connect"),
                            ('Ubisoft Connect', "Ubisoft Connect"),
                            ('Eagle Store', 'Eagle Store'), ('Easy', 'Easy')):
            self.assertEqual(_store_name(given), want, given)


if __name__ == '__main__':
    import unittest
    unittest.main()
