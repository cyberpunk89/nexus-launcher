"""Bug reports, phase 1a (nexus/report, nexus-cli --report-*): the scrubber,
the draft, the issue text and link, crash files and the launch log's
system block. Nothing here touches the network."""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import features  # noqa: E402
from nexus.report import crash, relay as RL, render as RD, scrub as S, sysinfo  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
CLI = REPO / 'bin' / 'nexus-cli'
NEXUS = REPO / 'nexus'

# A machine full of decoys: none of these may be in anything a report shows.
CTX = {'home': '/home/zelda', 'user': 'zelda',
       'hosts': ['hyrule-castle', 'Triforce Rig'],
       'paths': ['/mnt/games/Repacks', '/home/zelda/.local/share/Steam', r'D:\Repacks',
                 r'C:\Program Files (x86)\Steam'],
       'games': ['majoras-mask', "Majora's Mask", 'MajoraLauncher', 'ocarina-of-time',
                 'Ocarina of Time'],
       'secrets': ['sgdb-0123456789abcdef', 'gdb_tok_9f8e7d6c5b4a']}
DECOYS = ('zelda', 'hyrule', 'triforce', 'repacks', 'majora', 'ocarina', 'sgdb-0123',
          'gdb_tok', 'link@example.org', '192.168.1.44', 'fe80::1ff:fe23:4567:890a',
          '123e4567-e89b-12d3-a456-426614174000', '76561198012345678', 'eyJhbGciOi',
          'hunter2', 'Bearer abc', 'secretkey123', '/home/sheik', 'Users\\Impa',
          'aa:bb:cc:dd:ee:ff')

TRACEBACK = '''Traceback (most recent call last):
  File "/home/zelda/src/nexus-launcher/nexus/cli/entry.py", line 23, in main
    _main()
  File "/home/zelda/src/nexus-launcher/nexus/cli/install.py", line 412, in cmd_install
    run(game_dir / 'setup.exe')
  File "/usr/lib/python3.13/subprocess.py", line 554, in run
  File "C:\\Program Files\\nexus-launcher\\_internal\\nexus\\gui\\win_play.py", line 9 in stopped
FileNotFoundError: [Errno 2] No such file or directory: '/mnt/games/Repacks/majoras-mask/setup.exe'
KeyError: "Majora's Mask"'''

DOCTOR_ROWS = [
    {'group': 'Requirements', 'status': 'ok', 'title': 'Wine', 'detail': 'wine-10.0'},
    {'group': 'Requirements', 'status': 'ok', 'title': 'Install folder',
     'detail': '/mnt/games/Repacks'},
    {'group': 'Requirements', 'status': 'ok', 'title': 'Proton',
     'detail': 'GE-Proton10-25, proton-cachyos'},
    {'group': 'Integrations', 'status': 'ok', 'title': 'Steam account',
     'detail': 'ZeldaFan (76561198012345678) — the most recent login'},
    {'group': 'Integrations', 'status': 'ok', 'title': 'Heroic',
     'detail': '/home/zelda/.config/heroic'},
    {'group': 'Integrations', 'status': 'ok', 'title': 'Play Proton',
     'detail': 'GE-Proton10-25 ([runner] proton)'},
    {'group': 'Games', 'status': 'warn', 'title': "Majora's Mask: launcher uses a different "
                                                  "Proton", 'detail': 'x'},
    {'group': 'Storage', 'status': 'info', 'title': 'Ocarina of Time takes 60 GB',
     'detail': ''},
]

LOG_TAIL = [
    "[12:30:45] Installing Majora's Mask from /mnt/games/Repacks/Majora's Mask [v1.2]/setup.exe",
    '[12:30:46] GET https://hyrule.example.net/api/v1/games?token=hunter2 -> 200',
    '[12:30:47] Authorization: Bearer abcdefghijklmnop',
    '[12:30:48] user link@example.org from 192.168.1.44 and fe80::1ff:fe23:4567:890a',
    '[12:30:49] device 123e4567-e89b-12d3-a456-426614174000 steam 76561198012345678',
    '[12:30:50] jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcdefghijk',
    '[12:30:51] api_key=secretkey123 controller aa:bb:cc:dd:ee:ff on hyrule-castle',
    '[12:30:52] config at /home/sheik/.config/nexus and C:\\Users\\Impa\\AppData\\Roaming',
    '[12:30:53] zelda started MajoraLauncher.exe on Triforce Rig',
    '[12:30:54] sgdb key sgdb-0123456789abcdef, gamedb gdb_tok_9f8e7d6c5b4a',
]

PROTON_LOG = [
    'pid 4242: ZELDA environment: WINEPREFIX=/mnt/games/Repacks/majoras-mask/pfx',
    'Proton: /home/zelda/.local/share/Steam/steamapps/common/Proton - Experimental/proton',
    'exe: /home/zelda/.local/share/Steam/steamapps/common/Ocarina of Time/oot.exe',
    "err:module:import_dll Library d3dx9_43.dll (needed by L\"D:\\\\Repacks\\\\Majora's Mask"
    "\\\\majora.exe\") not found",
    'Z:\\home\\zelda\\Games\\x.exe; C:\\Program Files (x86)\\Steam\\steamapps\\common\\'
    'Ocarina of Time\\oot.exe',
]


def survivors(text: str) -> list[str]:
    low = text.lower()
    return [d for d in DECOYS if d.lower() in low]


class Scrub(unittest.TestCase):
    def test_no_decoy_survives(self):
        with mock.patch.object(features, 'FEATURES', features.ALL):
            runtime = sysinfo.runtime_group(CTX, DOCTOR_ROWS)
        texts = {
            'traceback': S.scrub(TRACEBACK, CTX),
            'doctor': '\n'.join(runtime),
            'log': '\n'.join(S.scrub_lines(LOG_TAIL, CTX)),
            'proton': '\n'.join(S.scrub_lines(PROTON_LOG, CTX)),
            'hostname': S.scrub('Built on HYRULE-CASTLE for triforce rig', CTX),
        }
        for name, text in texts.items():
            self.assertEqual(survivors(text), [], f"{name}:\n{text}")
        self.assertNotIn('Games', '\n'.join(runtime))         # no Games/Storage rows
        self.assertIn('Wine: ok, wine-10.0', runtime)
        self.assertIn('Steam account: ok, found', runtime)
        # what makes a report useful is still there
        self.assertIn('GE-Proton10-25', texts['doctor'])
        self.assertIn('d3dx9_43.dll', texts['proton'])
        self.assertIn('[12:30:45]', texts['log'])

    def test_nexus_frames_kept(self):
        out = S.scrub(TRACEBACK, CTX).splitlines()
        self.assertIn('  File "nexus/cli/entry.py", line 23, in main', out)
        self.assertIn('  File "nexus/cli/install.py", line 412, in cmd_install', out)
        self.assertIn('  File "<stdlib>", line 554, in run', out)
        self.assertIn('  File "nexus/gui/win_play.py", line 9 in stopped', out)
        try:
            RD.render(None)
        except AttributeError as e:
            frames = crash.frames_of(e)
        self.assertEqual(frames, ['nexus/report/render.py:render',
                                  'nexus/report/render.py:included'])

    def test_config_secrets_never_appear_even_allow_listed(self):
        from nexus.cli.common import SECRET_ENV
        from nexus.cli.info import CONFIG_SECRETS
        values = {f"{sec}.{key}": f"v4lue-{i}-xyz" for i, (sec, key, _) in
                  enumerate(CONFIG_SECRETS)}
        data = {'runner': {'backend': 'proton'}}
        for (sec, key, _), v in zip(CONFIG_SECRETS, values.values()):
            data.setdefault(sec, {})[key] = v
        env = {var: f"envsecret-{i}-abc" for i, var in enumerate(SECRET_ENV)}
        allow = sysinfo.SETTINGS_ALLOW + tuple((s, k) for s, k, _ in CONFIG_SECRETS)
        with mock.patch.object(sysinfo, 'SETTINGS_ALLOW', allow), \
                mock.patch.object(sysinfo, 'ENV_ALLOW', sysinfo.ENV_ALLOW + SECRET_ENV), \
                mock.patch.dict(os.environ, env):
            out = '\n'.join(sysinfo.settings_group({}, data))
            draft = sysinfo.collect(ctx={'secrets': [*values.values(), *env.values()]},
                                    rows=[], config=data,
                                    log_lines=[f"token is {v}" for v in values.values()])
        self.assertIn('runner.backend = proton', out)
        body = RD.render(draft, {'exclude': []})['body']
        for v in (*values.values(), *env.values()):
            self.assertNotIn(v, out)
            self.assertNotIn(v, body)

    def test_steam_web_api_key_is_scrubbed(self):
        from nexus import paths
        from nexus.cli.common import SECRET_ENV
        from nexus.cli.info import CONFIG_SECRETS
        self.assertIn(('steam', 'web_api_key'), {(s, k) for s, k, _ in CONFIG_SECRETS})
        self.assertIn('STEAM_WEB_API_KEY', SECRET_ENV)
        key, env_key = 'ABCDEF0123456789ABCDEF0123456789', 'FEDCBA9876543210FEDCBA9876543210'
        cfg = paths.CONFIG_PATH
        cfg.parent.mkdir(parents=True, exist_ok=True)
        old = cfg.read_text() if cfg.exists() else None
        self.addCleanup(lambda: cfg.write_text(old) if old is not None
                        else cfg.unlink(missing_ok=True))
        cfg.write_text(f'[steam]\nweb_api_key = "{key}"\n')
        with mock.patch.dict(os.environ, {'STEAM_WEB_API_KEY': env_key}):
            ctx = S.context()
        self.assertIn(key, ctx['secrets'])
        self.assertIn(env_key, ctx['secrets'])
        out = S.scrub(f"GET /ISteamUser/GetFriendList/v1/?key={key} and {env_key}", ctx)
        self.assertNotIn(key, out)
        self.assertNotIn(env_key, out)
        lines = '\n'.join(sysinfo.settings_group({}, {'steam': {'web_api_key': key}}))
        self.assertNotIn(key, lines)

    def test_an_exchange_code_on_a_command_line_is_scrubbed(self):
        code = '0123456789abcdef0123456789abcdef'
        out = S.scrub(f"wine game.exe -AUTH_LOGIN=unused -AUTH_PASSWORD={code} "
                      f"-AUTH_TYPE=exchangecode exchange_code={code} exchangecode: {code}", {})
        self.assertNotIn(code, out)
        self.assertIn('-AUTH_TYPE=', out)

    def test_report_package_is_qt_free(self):
        for p in (NEXUS / 'report').glob('*.py'):
            text = p.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?m)^\s*(?:from|import)\s.*\b(?:PyQt6?|facts)\b', p.name)


GOLDEN_DRAFT = {
    'schema': 1, 'id': 'a1b2c3d4e5f6', 'kind': 'cli-internal', 'version': '0.5.3',
    'edition': 'linux', 'signature': '3f9a0c1b2d4e',
    'title': '[cli] KeyError in nexus/cli/entry.py:_main (0.5.3, linux)',
    'groups': {'app': ['Version: 0.5.3', 'Edition: linux'],
               'error': ['Type: KeyError', "Message: '<s>'"],
               'log': ['line ``` one', '<home>/x'],
               'game': ['Title: Decoy'],
               'proton_log': ['p1']},
    'default_exclude': ['proton_log']}

GOLDEN_BODY = '''Nexus 0.5.3 (linux), cli-internal, sig:3f9a0c1b2d4e

### What happened

```text
It broke
```

<details><summary>Error</summary>

```text
Type: KeyError
Message: '<s>'
```

</details>

<details><summary>App</summary>

```text
[line removed by reporter]
Edition: linux
```

</details>

<details><summary>Recent log</summary>

```text
line \'\'\' one
<home>/x
```

</details>

''' + ('<sub>Made by Nexus\'s "Report a problem". Names and paths were replaced before it '
       'left the computer.</sub>')


def big_draft(lines: int) -> dict:
    groups = {'app': ['Version: 0.5.3', 'Edition: linux', 'Install: git'],
              'system': ['OS: Test OS', 'Kernel: 6.1'],
              'runtime': ['Wine: ok, wine-10.0', 'umu-run: ok, found'],
              'log': [f"log line {i} " + 'x' * 60 for i in range(lines)],
              'game': ["Title: Majora's Mask", 'Steam appid: 4242']}
    return {'schema': 1, 'id': 'b' * 12, 'kind': 'user-report', 'version': '0.5.3',
            'edition': 'linux', 'signature': None, 'title': '[report] Problem report',
            'groups': groups, 'default_exclude': ['proton_log']}


class Render(unittest.TestCase):
    def test_golden(self):
        out = RD.render(GOLDEN_DRAFT, {'description': 'It broke', 'remove': [4]})
        self.assertEqual(out['body'], GOLDEN_BODY)
        self.assertEqual(out['title'], GOLDEN_DRAFT['title'])
        self.assertEqual([g['key'] for g in out['groups'] if g['included']],
                         ['error', 'app', 'log'])

    def test_with_game_is_only_way_title_appears(self):
        game = {'slug': 'twilight-princess', 'display_name': 'Twilight Princess HD',
                'steam_appid': 4242}
        crash_rec = {'id': '20261105T120000Z-abcd', 'kind': 'game-failure', 'type': 'KeyError',
                     'message': "'Twilight Princess HD'", 'signature': 'abcdef012345',
                     'frames': ['nexus/cli/sunshine.py:cmd_launch'],
                     'traceback': 'KeyError: Twilight Princess HD', 'count': 1}
        draft = sysinfo.collect(ctx=dict(CTX), crash=crash_rec, game=game, rows=[], config={},
                                log_lines=['started Twilight Princess HD (twilight-princess)'])
        for sel in ({}, {'exclude': []}, {'exclude': ['log'], 'remove': [1]}):
            out = RD.render(draft, sel)
            self.assertNotIn('twilight', (out['title'] + out['body']).lower(), sel)
            self.assertNotIn('4242', out['body'])
        out = RD.render(draft, {'with_game': True})
        self.assertIn('Title: Twilight Princess HD', out['body'])
        self.assertIn('Steam appid: 4242', out['body'])
        self.assertNotIn('twilight', out['title'].lower())

    def test_remove_line_stable_across_exclude(self):
        draft = big_draft(5)
        full = RD.numbered(draft)
        target = next(ln for ln in full if ln['text'].startswith('log line 2 '))
        numbers = None
        for exclude in ([], ['runtime'], ['system', 'runtime'], None):
            out = RD.render(draft, {'exclude': exclude, 'remove': [target['n']]})
            self.assertNotIn(target['text'], out['body'])
            self.assertIn(RD.REMOVED, out['body'])
            self.assertIn('log line 3 ', out['body'])
            now = [(ln['n'], ln['text']) for ln in out['lines']]
            self.assertEqual(now, numbers or now)
            numbers = now
        out = RD.render(draft, {'exclude': ['log'], 'remove': [target['n']]})
        self.assertNotIn(RD.REMOVED, out['body'])

    def test_past_7500_uses_clipboard(self):
        small = RD.render(big_draft(3))
        link = RD.issue_url(small, big_draft(3))
        self.assertIsNone(link['clipboard'])
        self.assertTrue(link['url'].startswith(
            'https://github.com/cyberpunk89/nexus-launcher/issues/new?template=bug.yml&'))
        self.assertIn('report=Nexus+0.5.3', link['url'])
        self.assertLessEqual(len(link['url']), RD.MAX_URL)
        big = RD.render(big_draft(200))
        link = RD.issue_url(big, big_draft(200))
        self.assertEqual(link['clipboard'], big['body'])
        self.assertLessEqual(len(link['url']), RD.MAX_URL)
        self.assertNotIn('log+line', link['url'])
        self.assertIn('clipboard', link['url'])


class CrashFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        p = mock.patch.object(crash, '_dir', lambda: self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def files(self, pattern='crash-*.json'):
        return sorted(self.dir.glob(pattern))

    def error(self):
        try:
            RD.render(None)
        except AttributeError as e:
            return e

    def test_cli_internal_error_writes_file(self):
        from nexus.cli import entry
        argv = ['nexus-cli', '--list', '--json', '--game', 'majoras-mask', '--describe=hunter2']
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(entry, '_main', side_effect=KeyError('boom')), \
                mock.patch.object(sys, 'argv', argv), redirect_stdout(out), \
                redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            entry.main()
        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(json.loads(out.getvalue())['error']['kind'], 'internal')
        [f] = self.files()
        rec = json.loads(f.read_text(encoding='utf-8'))
        self.assertEqual((rec['kind'], rec['type'], rec['count']), ('cli-internal', 'KeyError', 1))
        self.assertEqual(rec['flags'], ['--list', '--json', '--game', '--describe'])
        self.assertNotIn('majoras', json.dumps(rec['flags']))
        self.assertNotIn('hunter2', f.read_text(encoding='utf-8'))
        self.assertRegex(rec['signature'], r'^[0-9a-f]{12}$')
        self.assertTrue(crash.CRASH_ID.match(rec['id']))
        if os.name != 'nt':
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_record_never_raises(self):
        with mock.patch.object(crash, '_write', side_effect=OSError('disk full')), \
                mock.patch.object(sys, 'stderr', None):
            self.assertIsNone(crash.record('gui-exception', self.error()))

    def test_same_signature_counts(self):
        a = crash.record('gui-exception', self.error())
        b = crash.record('gui-exception', self.error())
        self.assertEqual(a, b)
        [f] = self.files()
        self.assertEqual(json.loads(f.read_text(encoding='utf-8'))['count'], 2)
        crash.record('gui-exception', ValueError('elsewhere'))      # no frames: another sig
        self.assertEqual(len(self.files()), 2)
        self.assertEqual([r['count'] for r in crash.pending()], [1, 2])

    def test_keeps_newest_10(self):
        ids = []
        for i in range(12):
            cid = crash.record('native-crash', f"Fatal Python error: Kind{i}\n")
            ids.append(cid)
            os.utime(self.dir / f"crash-{cid}.json", (1000 + i, 1000 + i))
        self.assertEqual(len(self.files()), crash.KEEP)
        self.assertEqual({p.stem[6:] for p in self.files()}, set(ids[2:]))

    def native(self, pid, text):
        p = self.dir / f"native-{pid}.txt"
        p.write_text(text, encoding='utf-8')
        return p

    DUMP = ('Fatal Python error: Segmentation fault\n\n'
            'Current thread 0x00007f (most recent call first):\n'
            '  File "/home/zelda/nexus/nexus/gui/tiles.py", line 88 in paintEvent\n'
            '  File "/home/zelda/nexus/nexus/gui/app.py", line 412 in main\n')

    def test_stale_native_becomes_report(self):
        p = self.native(999991, self.DUMP)
        with mock.patch.object(crash, '_alive_pids', return_value={1, 2}):
            [cid] = crash.harvest()
        self.assertFalse(p.exists())
        rec = crash.load(cid)
        self.assertEqual((rec['kind'], rec['type']), ('native-crash', 'Segmentation fault'))
        self.assertEqual(rec['frames'], ['nexus/gui/app.py:main', 'nexus/gui/tiles.py:paintEvent'])

    def test_empty_native_dropped(self):
        p = self.native(999992, '')
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            self.assertEqual(crash.harvest(), [])
        self.assertFalse(p.exists())
        self.assertEqual(self.files(), [])

    def test_live_pid_skipped(self):
        p = self.native(999993, self.DUMP)
        with mock.patch.object(crash, '_alive_pids', return_value={999993}):
            self.assertEqual(crash.harvest(), [])
            self.assertEqual(crash.pending(), [])
        self.assertTrue(p.exists())

    def test_native_file_lives_until_a_clean_exit(self):
        import faulthandler
        was = faulthandler.is_enabled()
        path = crash.enable_native()
        try:
            self.assertEqual(path, self.dir / f"native-{os.getpid()}.txt")
            self.assertEqual(crash.native_path(), path)
            crash.native_note('qFatal: test')
            with mock.patch.object(crash, '_alive_pids', return_value=set()):
                self.assertEqual(crash.harvest(), [])        # ours: never touched
            self.assertTrue(path.exists())
        finally:
            crash.disable_native()
        self.assertFalse(path.exists())
        self.assertIsNone(crash.native_path())
        self.assertEqual(faulthandler.is_enabled(), was)

    # ---- the UI watchdog (w-101) ----
    STALL = ('Timeout (0:00:15)!\n'
             'Thread 0x00000000000000a1 (most recent call first):\n'
             '  File "/home/zelda/nexus/nexus/gui/jobs.py", line 478 in run\n'
             '\n'
             'Thread 0x00000000000000b2 (most recent call first):\n'
             '  File "/home/zelda/nexus/nexus/gui/dashboard.py", line 2392 in relayout\n'
             '  File "/home/zelda/nexus/nexus/gui/win_library.py", line 1513 in _selection_changed\n'
             '  File "/home/zelda/nexus/nexus/gui/app.py", line 353 in main\n')
    UI = '# Nexus UI thread 0xb2: a dump after "Timeout" means it didn\'t answer for 15 s\n'

    def test_watchdog_arms_on_each_beat_and_a_clean_exit_cancels_it(self):
        import faulthandler
        path = crash.enable_native()
        try:
            with mock.patch.object(faulthandler, 'dump_traceback_later') as arm:
                self.assertTrue(crash.watch_stalls())
                crash.stall_beat()
            self.assertEqual(arm.call_count, 2)
            args, kw = arm.call_args
            self.assertEqual(args, (crash.STALL_SECONDS,))
            self.assertEqual((kw['repeat'], kw['exit']), (False, False))
            self.assertIs(kw['file'], crash._native['fh'])
            self.assertIn(crash.UI_MARK, path.read_text(encoding='utf-8'))
        finally:
            with mock.patch.object(faulthandler, 'cancel_dump_traceback_later') as cancel:
                crash.disable_native()
        cancel.assert_called_once_with()
        self.assertFalse(path.exists())                  # no misleading file left
        crash.stall_beat()                               # off now: nothing armed, no error

    def test_no_watchdog_without_a_native_file(self):
        self.assertIsNone(crash.native_path())
        self.assertFalse(crash.watch_stalls())

    def test_a_real_stall_dumps_and_the_beat_after_it_says_so(self):
        """faulthandler for real, at 0.3 s: the dump lands in the native
        file, the next beat marks it answered, and that file would not be a
        report even if the process died afterwards."""
        import time
        path = crash.enable_native()
        try:
            with mock.patch.object(crash, 'STALL_SECONDS', 0.3):
                self.assertTrue(crash.watch_stalls())
                time.sleep(0.8)                          # the UI thread "stalls"
                text = path.read_text(encoding='utf-8')
                self.assertRegex(text, r'(?m)^Timeout \(0:00:00\.\d+\)!')
                self.assertIn('test_a_real_stall_dumps', text)
                self.assertIsNotNone(crash.native_reading(text))   # killed now: a freeze
                crash.stall_beat()
                crash.stall_cancel()                     # no second dump on a slow runner
            text = path.read_text(encoding='utf-8')
            self.assertIn(crash.RECOVERED, text)
            self.assertIsNone(crash.native_reading(text))
        finally:
            crash.disable_native()
        self.assertFalse(path.exists())

    def test_a_freeze_never_answered_is_reported_as_one(self):
        self.native(999994, self.UI + self.STALL)
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            [cid] = crash.harvest()
        rec = crash.load(cid)
        self.assertEqual((rec['kind'], rec['type']), ('native-crash', 'Nexus stopped answering'))
        self.assertTrue(rec['freeze'])
        self.assertTrue(crash.pending()[0]['freeze'])            # the window reads the summary
        # The UI thread's frames, not the job thread's, and its stack first.
        self.assertEqual(rec['frames'], ['nexus/gui/app.py:main',
                                         'nexus/gui/win_library.py:_selection_changed',
                                         'nexus/gui/dashboard.py:relayout'])
        tb = rec['traceback']
        self.assertLess(tb.index('in relayout'), tb.index('in run'))
        self.assertNotIn(crash.UI_MARK, tb)

    def test_a_freeze_report_is_tagged_freeze(self):
        froze = {'id': '20261105T120000Z-abcd', 'kind': 'native-crash', 'freeze': True,
                 'type': 'Nexus stopped answering', 'frames': ['nexus/gui/dashboard.py:relayout'],
                 'traceback': 'Freeze: Nexus stopped answering\n', 'log': []}
        title = sysinfo._title(froze, 'native-crash')
        old = sysinfo._title(dict(froze, freeze=None, type='Segmentation fault'), 'native-crash')
        self.assertTrue(title.startswith('[freeze] Nexus stopped answering in '
                                         'nexus/gui/dashboard.py:relayout'), title)
        self.assertTrue(old.startswith('[crash] Segmentation fault'), old)

    def test_old_and_crash_records_are_no_freeze(self):
        self.native(999981, self.DUMP)
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            [cid] = crash.harvest()
        self.assertFalse(crash.load(cid).get('freeze'))
        self.assertIn('freeze', crash.SUMMARY)

    def test_a_note_from_another_thread_after_a_dump_keeps_it_noticed(self):
        """(a) A Qt warning written after a dump must not hide the dump: the
        next beat still says the UI thread answered."""
        import faulthandler
        path = crash.enable_native()
        try:
            with mock.patch.object(faulthandler, 'dump_traceback_later'), \
                    mock.patch.object(faulthandler, 'cancel_dump_traceback_later'):
                crash.watch_stalls()
                os.write(crash._native['fh'].fileno(), self.STALL.encode())   # "faulthandler"
                crash.native_note('Qt critical: something')                  # any thread
                crash.stall_beat()
            self.assertIn(crash.RECOVERED, path.read_text(encoding='utf-8'))
            self.assertIsNone(crash.native_reading(path.read_text(encoding='utf-8')))
        finally:
            crash.disable_native()

    def test_a_beat_joins_a_running_dump_before_it_writes(self):
        """(b) The beat cancels (which waits for faulthandler's thread) before
        it looks at the file or writes, so the line never lands mid-dump."""
        import faulthandler
        crash.enable_native()
        order = []
        try:
            with mock.patch.object(faulthandler, 'dump_traceback_later',
                                   side_effect=lambda *a, **k: order.append('arm')), \
                    mock.patch.object(faulthandler, 'cancel_dump_traceback_later',
                                      side_effect=lambda: order.append('cancel')):
                crash.watch_stalls()
                order.clear()
                real = crash._fd_pos
                with mock.patch.object(crash, '_fd_pos',
                                       side_effect=lambda fh: order.append('look') or real(fh)):
                    crash.stall_beat()
            self.assertEqual(order[0], 'cancel')
            self.assertLess(order.index('cancel'), order.index('look'))
            self.assertEqual(order[-1], 'arm')
        finally:
            crash.disable_native()

    def test_no_spurious_answer_line_from_our_own_notes(self):
        """(c) Our own notes, from any thread, never look like a dump."""
        import faulthandler
        import threading
        path = crash.enable_native()
        try:
            with mock.patch.object(faulthandler, 'dump_traceback_later'), \
                    mock.patch.object(faulthandler, 'cancel_dump_traceback_later'):
                crash.watch_stalls()
                ts = [threading.Thread(target=lambda: [crash.native_note('Qt critical: x')
                                                       for _ in range(200)]) for _ in range(3)]
                for t in ts:
                    t.start()
                for _ in range(200):
                    crash.stall_beat()
                for t in ts:
                    t.join()
                crash.stall_beat()
            text = path.read_text(encoding='utf-8')
            self.assertNotIn(crash.RECOVERED, text)
            self.assertEqual(text.count('Qt critical: x'), 600)
        finally:
            crash.disable_native()

    def test_a_stack_fragment_without_a_header_is_no_report(self):
        """What follows an answer line with no Timeout or Fatal line is the
        rest of a dump the beat raced, not a crash of its own."""
        frag = ('  File "/home/zelda/nexus/nexus/gui/app.py", line 353 in main\n'
                '\nThread 0x00000000000000a1 (most recent call first):\n'
                '  File "/home/zelda/nexus/nexus/gui/jobs.py", line 478 in run\n')
        text = self.UI + self.STALL[:60] + '\n' + crash.RECOVERED + ' after 16 s\n' + frag
        self.assertIsNone(crash.native_reading(text))
        self.assertIsNotNone(crash.native_reading(text + self.DUMP))

    def test_a_freeze_reads_the_same_with_windows_line_ends(self):
        text = (self.UI.replace('\n', '\r\r\n') + self.STALL.replace('\n', '\r\n'))
        out, frames = crash.native_reading(text)
        self.assertTrue(out.startswith(crash.FREEZE))
        self.assertEqual(frames[-1], 'nexus/gui/dashboard.py:relayout')
        self.assertEqual(len(frames), 3)
        answered = text + (crash.RECOVERED + ' after 11 s\n').replace('\n', '\r\r\n')
        self.assertIsNone(crash.native_reading(answered))

    def test_a_freeze_that_answered_again_is_no_report(self):
        p = self.native(999995, self.UI + self.STALL + crash.RECOVERED + ' after 12 s\n')
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            self.assertEqual(crash.harvest(), [])
        self.assertFalse(p.exists())
        self.assertEqual(self.files(), [])

    def test_only_the_watchdog_header_is_no_report(self):
        """A kill -9 with nothing dumped: the header alone isn't a crash."""
        self.native(999996, self.UI)
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            self.assertEqual(crash.harvest(), [])
        self.assertEqual(self.files(), [])

    def test_a_crash_after_an_answered_freeze_is_the_crash(self):
        self.native(999997, self.UI + self.STALL + crash.RECOVERED + ' after 12 s\n' + self.DUMP)
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            [cid] = crash.harvest()
        rec = crash.load(cid)
        self.assertEqual(rec['type'], 'Segmentation fault')
        self.assertEqual(rec['frames'], ['nexus/gui/app.py:main', 'nexus/gui/tiles.py:paintEvent'])
        self.assertNotIn('Timeout', rec['traceback'])

    def test_a_crash_during_a_freeze_is_the_crash(self):
        self.native(999998, self.UI + self.STALL + '\n' + self.DUMP)
        with mock.patch.object(crash, '_alive_pids', return_value=set()):
            [cid] = crash.harvest()
        rec = crash.load(cid)
        self.assertEqual(rec['type'], 'Segmentation fault')
        self.assertEqual(rec['frames'], ['nexus/gui/app.py:main', 'nexus/gui/tiles.py:paintEvent'])
        self.assertIn('stopped answering', rec['traceback'])

    def test_ids_are_checked(self):
        for bad in ('../x', '20261105T120000Z-abcd/../../y', '', 'a' * 12 + '/'):
            self.assertIsNone(crash.load(bad))
            self.assertIsNone(crash.load_draft(bad))
            self.assertFalse(crash.dismiss(bad))


class Editions(unittest.TestCase):
    def test_windows_set_hides_proton_groups(self):
        from nexus.paths import LOG_DIR
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        plog = LOG_DIR / 'steam-4242.log'
        plog.write_text('proton says hi\n', encoding='utf-8')
        self.addCleanup(plog.unlink)
        game = {'slug': 'twilight-princess', 'display_name': 'Twilight Princess HD'}
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            rows = sysinfo.runtime_group({}, DOCTOR_ROWS)
            draft = sysinfo.collect(ctx={}, game=game, rows=DOCTOR_ROWS, config={})
        self.assertFalse([r for r in rows if re.search(r'(?i)proton|wine|umu|ntsync', r)], rows)
        self.assertIn('Heroic: ok, <home>/.config/heroic', rows)
        self.assertNotIn('proton_log', draft['groups'])
        body = RD.render(draft, {'exclude': []})['body']
        self.assertNotIn('Proton', body)
        with mock.patch.object(features, 'FEATURES', features.ALL):
            draft = sysinfo.collect(ctx={}, game=game, rows=DOCTOR_ROWS, config={})
        self.assertIn('proton_log', draft['groups'])
        self.assertNotIn('Proton log', RD.render(draft)['body'])     # off until asked for
        self.assertIn('Proton log', RD.render(draft, {'exclude': []})['body'])


class LaunchLog(unittest.TestCase):
    def test_system_block_keeps_exit_code_readable(self):
        from nexus.cli import sunshine
        from nexus.paths import LOG_DIR
        try:
            from nexus.gui.win_play import last_exit_code
        except ImportError:
            self.skipTest("PyQt6 not installed")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        slug = 'system-block-test'
        out = sunshine.launch_log_path(slug)
        self.addCleanup(out.unlink, missing_ok=True)
        gpus = [{'vendor': 'acme', 'name': 'Error Fatal Crash GPU', 'integrated': False,
                 'driver': 'failsafe', 'driver_version': None}]
        with mock.patch.object(sunshine, '_start_game', return_value=3), \
                mock.patch.object(sunshine, 'registry_get', return_value={}), \
                mock.patch.object(sunshine, 'game_processes', return_value=[]), \
                mock.patch('nexus.platform.gpus', return_value=gpus):
            rc, _ = sunshine._run_session(slug, '/nowhere/launch.sh', out, datetime.now())
        self.assertEqual(rc, 3)
        text = out.read_text(encoding='utf-8')
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith(f'# {slug} launched '))
        self.assertTrue(lines[1].startswith('# Nexus '), text)
        block = [ln for ln in lines[1:] if ln.startswith('# ') and 'exited' not in ln]
        self.assertTrue(any(ln.startswith('# GPU ') for ln in block), text)
        for ln in block:          # explain_log's own pattern for trouble
            self.assertNotRegex(ln, r'(?i)\b(err|error|fail|fatal|exception|crash|unhandled)\b')
        self.assertEqual(last_exit_code(slug), 3)


class Relay(unittest.TestCase):
    def test_payload_is_the_preview(self):
        draft = big_draft(3)
        body = RL.payload(draft, {'exclude': ['runtime'], 'remove': [10], 'with_game': False,
                                  'description': 'It froze'}, '@someone', True)
        self.assertEqual(set(body['groups']), {'app', 'system', 'log'})   # no game, no runtime
        self.assertEqual(body['groups']['log'][0], RD.REMOVED)            # line 10 = log 1
        self.assertEqual(body['removed_lines'], 1)
        self.assertEqual((body['contact'], body['mention_me']), ('someone', True))
        self.assertEqual(body['description'], 'It froze')
        self.assertNotIn('Majora', json.dumps(body))
        none = RL.payload(draft, {}, '', True)
        self.assertEqual((none['contact'], none['mention_me']), (None, False))
        long = dict(draft, groups={'app': ['x' * 900]})
        self.assertEqual(len(RL.payload(long, {})['groups']['app'][0]), RL.MAX_LINE)

    def test_relay_url(self):
        self.assertEqual(RL.relay_url({}), RL.DEFAULT_URL)
        self.assertIsNone(RL.relay_url({'report_relay': False}))
        self.assertEqual(RL.relay_url({'report_url': 'https://x.test/'}), 'https://x.test')

    def test_errors_become_reasons(self):
        import urllib.error
        err = urllib.error.HTTPError('u', 503, 'x', {}, io.BytesIO(
            b'{"error": "off", "reason": "Paused."}'))
        with mock.patch('urllib.request.urlopen', side_effect=err):
            self.assertEqual(RL.send('https://x.test', {}), {'error': 'off', 'reason': 'Paused.'})
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('down')):
            self.assertEqual(RL.status('https://x.test')['error'], 'offline')

    def test_sent_log_has_no_contact(self):
        with mock.patch.object(crash, '_dir', return_value=Path(tempfile.mkdtemp())) as d:
            RL.note_sent({'kind': 'crash', 'sig': 'abc', 'contact': 'someone'},
                         {'status': 'filed', 'where': 'inbox'})
            text = (d.return_value / 'sent.jsonl').read_text()
            self.assertIn('filed', text)
            self.assertNotIn('someone', text)
            if os.name != 'nt':
                self.assertEqual((d.return_value / 'sent.jsonl').stat().st_mode & 0o777, 0o600)


class Sent(unittest.TestCase):
    """w-79: sent.jsonl keeps the relay's token; the daily check asks about it."""
    URL = 'https://relay.invalid'

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        p = mock.patch.object(crash, '_dir', lambda: self.dir)
        p.start()
        self.addCleanup(p.stop)

    def send(self, token='t' * 32, **answer):
        return RL.note_sent({'kind': 'gui-exception', 'sig': 'abcdef', 'title': '[crash] X',
                             'contact': 'someone'},
                            {'status': 'filed', 'where': 'inbox', 'issue': None,
                             'token': token, **answer})

    def test_sent_log_keeps_token_not_contact(self):
        sid = self.send()
        text = (self.dir / 'sent.jsonl').read_text()
        self.assertIn('t' * 32, text)
        self.assertNotIn('someone', text)
        rows = RL.load_sent()
        self.assertEqual(rows[0]['id'], sid)
        pub = RL.public_row(rows[0])
        self.assertNotIn('token', pub)
        self.assertEqual(pub['text'], 'Received, waiting for review')

    def test_old_lines_load_unknown(self):
        (self.dir / 'sent.jsonl').write_text(
            json.dumps({'at': '2026-11-04T10:00:00Z', 'kind': 'user-report', 'sig': None,
                        'status': 'filed', 'where': 'inbox', 'issue': None}) + '\nnot json\n')
        rows = RL.load_sent(datetime(2026, 11, 5, tzinfo=timezone.utc))
        self.assertEqual(rows[0]['id'], 'old-20261104100000')
        self.assertEqual(RL.describe(rows[0]), 'Sent, status unknown')

    def test_refresh_merges_and_stamps(self):
        a = self.send('a' * 32)
        self.send('b' * 32)
        answer = {'a' * 32: {'state': 'fixed', 'issue': 123,
                             'url': 'https://github.com/o/r/issues/123', 'fixed_in': '0.5.4',
                             'extra': 'dropped'}}
        now = datetime.now(timezone.utc)
        with mock.patch.object(RL, 'track', return_value=answer) as tr:
            self.assertEqual(RL.refresh_sent(self.URL, now=now), {'checked': 2})
            self.assertEqual(sorted(tr.call_args[0][1]), ['a' * 32, 'b' * 32])
            self.assertEqual(RL.refresh_sent(self.URL, now=now), {'checked': 0})  # once a day
            later = now + timedelta(hours=25)
            self.assertEqual(RL.refresh_sent(self.URL, now=later), {'checked': 2})
        row = next(r for r in RL.load_sent() if r['id'] == a)
        self.assertEqual(RL.describe(row), '#123 fixed in 0.5.4')
        self.assertNotIn('extra', row['track'])
        self.assertEqual(RL.public_row(row)['url'], 'https://github.com/o/r/issues/123')

    def test_refresh_offline_keeps_states(self):
        self.send()
        with mock.patch.object(RL, 'track', return_value={'error': 'offline', 'reason': 'x'}):
            self.assertEqual(RL.refresh_sent(self.URL)['error'], 'offline')
        self.assertNotIn('checked', RL.load_sent()[0])

    def test_bad_answers_are_dropped(self):
        self.assertEqual(RL._clean({'state': 'pwned', 'issue': -1,
                                    'url': 'https://evil.test/issues/1', 'fixed_in': '<b>'}),
                         {'state': None, 'issue': None, 'url': None, 'fixed_in': None})

    def test_prune_and_remove(self):
        (self.dir / 'sent.jsonl').write_text(
            json.dumps({'id': 'old1', 'at': '2026-01-01T00:00:00Z'}) + '\n')
        keep = self.send()
        self.assertEqual([r['id'] for r in RL.load_sent()], [keep])    # 90 days
        self.assertTrue(RL.remove_sent(keep))
        self.assertFalse(RL.remove_sent(keep))
        self.assertEqual(RL.load_sent(), [])

    def test_describe(self):
        d = RL.describe
        self.assertEqual(d({'token': 'x', 'track': {'state': 'open', 'issue': 7}}), '#7 open')
        self.assertEqual(d({'token': 'x', 'track': {'state': 'closed', 'issue': None}}),
                         'Closed after review')
        self.assertEqual(d({'token': 'x', 'track': {'state': 'closed', 'issue': 7}}), '#7 closed')
        self.assertEqual(d({'issue': 'https://github.com/o/r/issues/9'}), '#9')


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.reports = tests.sandbox.data_dir(self.home) / 'logs' / 'reports'
        self.reports.mkdir(parents=True)

    def cli(self, *args):
        env = {**os.environ, **tests.sandbox.home_env(self.home)}
        return subprocess.run([sys.executable, str(CLI), *args], env=env, text=True,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=60)

    def test_preview_url_and_pending_json(self):
        draft = big_draft(4)
        (self.reports / f"draft-{draft['id']}.json").write_text(json.dumps(draft),
                                                                encoding='utf-8')
        r = self.cli('--report-preview', draft['id'], '--json', '--exclude', 'runtime',
                     '--remove-line', '1', '--describe', 'It froze')
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out['draft'], draft['id'])
        self.assertTrue({'title', 'body', 'lines', 'groups', 'length'} <= set(out))
        self.assertNotIn('Wine', out['body'])
        self.assertIn('It froze', out['body'])
        r = self.cli('--report-url', draft['id'], '--json', '--with-game')
        link = json.loads(r.stdout)
        self.assertIsNone(link['clipboard'])
        self.assertIn('Majora', link['url'].replace('%27', "'").replace('+', ' '))
        r = self.cli('--report-pending', '--json')
        self.assertEqual(json.loads(r.stdout), {'reports': []})

    def test_relay_off_in_config(self):
        cfg = tests.sandbox.config_dir(self.home) / 'config.toml'
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('[report]\nrelay = false\n', encoding='utf-8')
        r = self.cli('--report-status', '--json')
        self.assertEqual(json.loads(r.stdout)['off'], True)
        draft = big_draft(1)
        (self.reports / f"draft-{draft['id']}.json").write_text(json.dumps(draft),
                                                                encoding='utf-8')
        r = self.cli('--report-send', draft['id'], '--json')
        self.assertEqual((r.returncode, json.loads(r.stdout)['error']['kind']), (1, 'off'))

    def test_refresh_skipped_when_off(self):
        cfg = tests.sandbox.config_dir(self.home) / 'config.toml'
        cfg.parent.mkdir(parents=True, exist_ok=True)
        for text in ('[updates]\ncheck = false\n', '[report]\nrelay = false\n'):
            cfg.write_text(text, encoding='utf-8')
            r = self.cli('--report-refresh', '--json')
            self.assertEqual(json.loads(r.stdout), {'skipped': 'off'}, r.stderr)

    def test_sent_and_remove_json(self):
        (self.reports / 'sent.jsonl').write_text(json.dumps(
            {'id': 'abc123', 'at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
             'kind': 'gui-exception', 'token': 'secret' * 6, 'title': '[crash] X'}) + '\n')
        r = self.cli('--report-sent', '--json')
        self.assertNotIn('secret', r.stdout)
        self.assertEqual(json.loads(r.stdout)['reports'][0]['text'],
                         'Received, waiting for review')
        r = self.cli('--report-sent-remove', 'abc123', '--json')
        self.assertEqual(json.loads(r.stdout), {'removed': True})
        r = self.cli('--report-sent-remove', '../x', '--json')
        self.assertEqual(json.loads(r.stdout)['error']['kind'], 'bad-id')

    def test_similar_without_signature_asks_nothing(self):
        draft = dict(big_draft(1), signature=None)
        (self.reports / f"draft-{draft['id']}.json").write_text(json.dumps(draft),
                                                                encoding='utf-8')
        r = self.cli('--report-similar', draft['id'], '--json')
        self.assertEqual(json.loads(r.stdout), {'match': None}, r.stderr)

    def test_send_refuses_a_bad_contact(self):
        draft = big_draft(1)
        (self.reports / f"draft-{draft['id']}.json").write_text(json.dumps(draft),
                                                                encoding='utf-8')
        r = self.cli('--report-send', draft['id'], '--contact', 'not a user', '--json')
        self.assertEqual(json.loads(r.stdout)['error']['kind'], 'bad-contact')

    def test_bad_ids_are_refused(self):
        for args in (('--report-preview', '../../etc'), ('--report-url', 'nope'),
                     ('--report-collect', '--crash', '../x'), ('--report-dismiss', 'x/y')):
            r = self.cli(*args, '--json')
            self.assertEqual(r.returncode, 1, args)
            self.assertEqual(json.loads(r.stdout)['error']['kind'], 'bad-id', args)


if __name__ == '__main__':
    unittest.main()
