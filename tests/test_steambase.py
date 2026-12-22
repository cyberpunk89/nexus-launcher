"""Steam games follow the base profile (w-239): the hook token in one
LaunchOptions value of localconfig.vdf, the per-app shell file, and the
--steam-base flags. Every Steam file here is a fixture in a temp dir."""

import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests.patching import patch_cli  # noqa: E402
from nexus import cli as fi  # noqa: E402,F401  (loads every CLI module for patch_cli)
from nexus.cli import steam, steambase  # noqa: E402

try:
    import vdf
except ImportError:
    vdf = None

HAS_SH = os.path.exists('/bin/sh') and sys.platform != 'win32'
POE2 = '2694490'
TOK = '/data/steam-hook/nexus-steam-hook 2694490'

POE2_LINE = ('MANGOHUD=1 MANGOHUD_CONFIG=fps,frame_timing,gpu_stats PROTON_FSR4_UPGRADE=1 '
             'game-performance %command%')


def localconfig(apps: dict) -> str:
    """A localconfig.vdf laid out the way Steam writes it (tabs, two between
    key and value), with other data around the apps block. `apps` maps
    appid -> raw LaunchOptions (VDF-escaped) or None for a block without it."""
    out = ['"UserLocalConfigStore"\n{\n',
           '\t"Broadcast"\n\t{\n\t\t"Permissions"\t\t"1"\n\t}\n',
           '\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n',
           '\t\t\t\t"apps"\n\t\t\t\t{\n']
    for aid, raw in apps.items():
        out.append(f'\t\t\t\t\t"{aid}"\n\t\t\t\t\t{{\n')
        out.append('\t\t\t\t\t\t"LastPlayed"\t\t"1751571146"\n')
        out.append('\t\t\t\t\t\t"cloud"\n\t\t\t\t\t\t{\n'
                   '\t\t\t\t\t\t\t"last_sync_state"\t\t"synchronized"\n\t\t\t\t\t\t}\n')
        if raw is not None:
            out.append(f'\t\t\t\t\t\t"LaunchOptions"\t\t"{raw}"\n')
        out.append('\t\t\t\t\t\t"Playtime"\t\t"1304"\n')
        out.append('\t\t\t\t\t}\n')
    out.append('\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n')
    # Another "apps" deeper elsewhere: must never be taken for the right one.
    out.append('\t"friends"\n\t{\n\t\t"apps"\n\t\t{\n\t\t\t"2694490"\n\t\t\t{\n'
               '\t\t\t\t"LaunchOptions"\t\t"decoy %command%"\n\t\t\t}\n\t\t}\n\t}\n')
    out.append('}\n')
    return ''.join(out)


# ---------------------------------------------------------------------------
# 1-2. The token: pure insert / remove
# ---------------------------------------------------------------------------

class HookToken(unittest.TestCase):
    def test_insert_before_command_keeps_rest(self):
        raw = 'A=1 game-performance %command% -arg'
        self.assertEqual(steambase.insert_token(raw, TOK),
                         f'A=1 game-performance {TOK} %command% -arg')

    def test_empty_line(self):
        self.assertEqual(steambase.insert_token('', TOK), f'{TOK} %command%')
        self.assertEqual(steambase.insert_token(None, TOK), f'{TOK} %command%')

    def test_no_command_line(self):
        self.assertEqual(steambase.insert_token('-skipintro -dx12', TOK),
                         f'{TOK} %command% -skipintro -dx12')

    def test_two_commands_refused(self):
        with self.assertRaises(steambase.TokenError):
            steambase.insert_token('a %command% b %command%', TOK)

    def test_already_hooked_is_noop(self):
        raw = f'A=1 {TOK} %command%'
        self.assertEqual(steambase.insert_token(raw, TOK), raw)

    def test_other_hook_for_this_game_refused(self):
        with self.assertRaises(steambase.TokenError):
            steambase.insert_token('/elsewhere/nexus-steam-hook 2694490 %command%', TOK)

    def test_path_with_space_and_quote_escaped(self):
        hook = Path("/home/u/it's here/nexus-steam-hook")
        tok = steambase.token(hook, POE2)
        new = steambase.insert_token('X=1 %command%', tok)
        self.assertNotIn('"', new.replace('\\"', ''))      # every " is VDF-escaped
        toks = shlex.split(steam._vdf_unescape(new))
        self.assertEqual(toks, ['X=1', str(hook), POE2, '%command%'])
        self.assertEqual(steambase.find_tokens(new), [(str(hook), POE2)])

    def test_off_restores_byte_for_byte(self):
        for orig in ('A=1 game-performance %command% -arg', '-skipintro', '', None):
            written = steambase.insert_token(orig, TOK)
            self.assertEqual(steambase.remove_token(written, TOK, orig, written),
                             ('restored', orig))

    def test_token_removed_after_user_edit(self):
        orig = 'A=1 %command%'
        written = steambase.insert_token(orig, TOK)
        edited = written.replace('A=1', 'A=2 B=3') + ' -windowed'
        self.assertEqual(steambase.remove_token(edited, TOK, orig, written),
                         ('removed', 'A=2 B=3 %command% -windowed'))

    def test_hand_edited_token_left_alone(self):
        orig = 'A=1 %command%'
        written = steambase.insert_token(orig, TOK)
        mangled = written.replace(TOK, TOK.replace(' ', '  '))   # same words, not the token text
        self.assertEqual(steambase.remove_token(mangled, TOK, orig, written),
                         ('hand-edited', mangled))
        twice = f'{TOK} {TOK} %command%'
        self.assertEqual(steambase.remove_token(twice, TOK, orig, written)[0], 'hand-edited')

    def test_token_needs_a_word_boundary(self):
        short = '/a/steam-hook/nexus-steam-hook 5'
        longer = '/data/a/steam-hook/nexus-steam-hook 5 %command%'
        with self.assertRaises(steambase.TokenError):     # another folder's hook, not ours
            steambase.insert_token(longer, short)
        self.assertEqual(steambase.remove_token(longer, short, None, 'x'),
                         ('hand-edited', longer))
        self.assertEqual(steambase.remove_token(f'A=1 {short} %command%', short, None, 'x'),
                         ('removed', 'A=1 %command%'))
        self.assertEqual(steambase.insert_token(f'{short} %command%', short),
                         f'{short} %command%')

    def test_token_gone_is_already_off(self):
        self.assertEqual(steambase.remove_token('A=1 %command%', TOK, None, f'{TOK} %command%'),
                         ('gone', 'A=1 %command%'))


# ---------------------------------------------------------------------------
# 3-4. The per-app file
# ---------------------------------------------------------------------------

BASE = {'env': [['MANGOHUD', '1'], ['DXVK_FRAME_RATE', '141'], ['PROTON_FSR4_UPGRADE', '1']],
        'wrappers': ['gamemoderun', 'mangohud'], 'args': ['-skipintro'], 'proton': 'GE-Proton10-1'}


class PerAppFile(unittest.TestCase):
    def test_user_env_key_dropped_and_recorded(self):
        user = steambase.user_profile('PROTON_FSR4_UPGRADE=0 %command%')
        prof, skipped = steambase.merge(user, BASE)
        self.assertEqual(prof['env'], [['MANGOHUD', '1'], ['DXVK_FRAME_RATE', '141']])
        self.assertIn('env:PROTON_FSR4_UPGRADE', skipped)

    def test_user_wrapper_program_dropped(self):
        # Path of Exile 2's line: MangoHud env, its config, game-performance.
        base = dict(BASE, wrappers=['mangohud', 'game-performance'])
        user = steambase.user_profile(f'{POE2_LINE.replace("%command%", TOK + " %command%")}')
        self.assertEqual(user['wrappers'], ['game-performance'])     # the hook is not the user's
        prof, skipped = steambase.merge(user, base)
        self.assertEqual(prof['wrappers'], ['mangohud'])
        self.assertEqual(prof['env'], [['DXVK_FRAME_RATE', '141']])
        self.assertEqual(sorted(skipped), ['env:MANGOHUD', 'env:PROTON_FSR4_UPGRADE',
                                           'wrapper:game-performance'])

    def test_power_mode_family(self):
        user = steambase.user_profile('game-performance %command%')
        prof, skipped = steambase.merge(user, BASE)
        self.assertEqual(prof['wrappers'], ['mangohud'])
        self.assertIn('wrapper:gamemoderun', skipped)

    def test_proton_ignored(self):
        prof, _ = steambase.merge(steambase.user_profile(''), BASE)
        self.assertIsNone(prof.get('proton'))
        self.assertNotIn('GE-Proton', steambase.render_sh(POE2, prof, 3))

    def test_user_args_kept_once(self):
        prof, skipped = steambase.merge(steambase.user_profile('%command% -skipintro'), BASE)
        self.assertEqual((prof['args'], skipped), ([], ['arg:-skipintro']))

    def test_render_shape(self):
        prof, _ = steambase.merge(steambase.user_profile(''), BASE)
        text = steambase.render_sh(POE2, prof, 7)
        self.assertEqual(text.splitlines(), [
            '# Nexus base profile for Steam app 2694490, rev 7. Generated by Nexus; '
            'edits are overwritten.',
            '[ -n "${MANGOHUD+x}" ] || export MANGOHUD=1',
            '[ -n "${DXVK_FRAME_RATE+x}" ] || export DXVK_FRAME_RATE=141',
            '[ -n "${PROTON_FSR4_UPGRADE+x}" ] || export PROTON_FSR4_UPGRADE=1',
            'set -- gamemoderun mangohud "$@" -skipintro'])
        empty = steambase.render_sh(POE2, {'env': [['A', '1']], 'wrappers': [], 'args': []}, 1)
        self.assertNotIn('set --', empty)

    @unittest.skipUnless(HAS_SH, "needs /bin/sh")
    def test_render_passes_sh_n(self):
        prof = {'env': [['A', "it's $HOME `x`"], ['B', 'a b']],
                'wrappers': ['gamescope', '-W', '1920', '--'], 'args': ['--x=1 2']}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'x.sh'
            f.write_text(steambase.render_sh(POE2, prof, 1))
            subprocess.run(['/bin/sh', '-n', str(f)], check=True)
            subprocess.run(['/bin/sh', '-n', '-c', steambase.HOOK_SCRIPT], check=True)


@unittest.skipUnless(HAS_SH, "needs /bin/sh")
class HookRuns(unittest.TestCase):
    """The hook and a data file, run for real on a fake command that prints its
    env and argv."""

    def setUp(self):
        d = tempfile.mkdtemp(prefix='nexus hook ')       # a space in the path
        self.addCleanup(shutil.rmtree, d, True)
        self.dir = Path(d)
        self.hook = self.dir / steambase.HOOK_NAME
        self.hook.write_text(steambase.HOOK_SCRIPT)
        self.hook.chmod(0o755)
        self.fake = self.dir / 'fake-game'
        self.fake.write_text('#!/bin/sh\necho "A=${A-unset} B=${B-unset}"\n'
                             'for a in "$@"; do echo "arg:$a"; done\n')
        self.fake.chmod(0o755)
        self.wrap = self.dir / 'wrapper-one'
        self.wrap.write_text('#!/bin/sh\necho "wrap:one"\nexec "$@"\n')
        self.wrap.chmod(0o755)

    def run_hook(self, *argv, env=None):
        e = {'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
        e.update(env or {})
        return subprocess.run([str(self.hook), *argv], capture_output=True, text=True,
                              env=e, check=True).stdout.splitlines()

    def test_hook_runs_fake_command(self):
        prof = {'env': [['A', 'from base'], ['B', 'base b']], 'wrappers': [str(self.wrap)],
                'args': ['-skip intro']}
        (self.dir / f'{POE2}.sh').write_text(steambase.render_sh(POE2, prof, 2))
        out = self.run_hook(POE2, str(self.fake), 'game.exe', env={'A': 'mine'})
        self.assertEqual(out, ['wrap:one', 'A=mine B=base b', 'arg:game.exe',
                               'arg:-skip intro'])

    def test_missing_data_file_plain_launch(self):
        self.assertEqual(self.run_hook('123', str(self.fake), 'x'),
                         ['A=unset B=unset', 'arg:x'])

    def test_bad_id_runs_plain(self):
        (self.dir / 'evil.sh').write_text('echo pwned\n')
        self.assertEqual(self.run_hook('evil', str(self.fake), 'x'),
                         ['A=unset B=unset', 'arg:x'])


# ---------------------------------------------------------------------------
# 5. One LaunchOptions value in localconfig.vdf
# ---------------------------------------------------------------------------

@unittest.skipIf(vdf is None, "python-vdf not installed")
class LocalConfig(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.path = Path(d) / 'localconfig.vdf'
        self.esc = 'X=\\"a b\\" %command%'               # a value with an escaped quote
        self.text = localconfig({'10': 'A=1 %command%', POE2: POE2_LINE, '20': None,
                                 '30': self.esc})
        self.path.write_text(self.text)

    def backups(self):
        return sorted(p.name for p in self.path.parent.iterdir() if '.bak-' in p.name)

    def test_reads_raw_value_case_insensitive(self):
        self.path.write_text(self.text.replace('"Software"', '"software"')
                             .replace('"LaunchOptions"\t\t"A=1', '"launchoptions"\t\t"A=1'))
        raw, span, has_block = steam.launch_options_raw(self.path, '10')
        self.assertEqual((raw, has_block), ('A=1 %command%', True))
        self.assertEqual(self.path.read_text()[span[0]:span[1]], raw)
        self.assertEqual(steam.launch_options_raw(self.path, '30')[0], self.esc)
        self.assertEqual(steam.launch_options_raw(self.path, '20')[::2], (None, True))
        self.assertEqual(steam.launch_options_raw(self.path, '99')[::2], (None, False))

    def test_rest_of_file_byte_identical(self):
        before = self.path.read_bytes()
        new = steambase.insert_token(POE2_LINE, TOK)
        self.assertTrue(steam.set_launch_options_raw(self.path, POE2, POE2_LINE, new))
        after = self.path.read_bytes()
        self.assertEqual(after, before.replace(POE2_LINE.encode(), new.encode(), 1))
        self.assertTrue(steam.set_launch_options_raw(self.path, POE2, new, POE2_LINE))
        self.assertEqual(self.path.read_bytes(), before)

    def test_escaped_value_round_trips(self):
        before = self.path.read_bytes()
        new = steambase.insert_token(self.esc, TOK)
        steam.set_launch_options_raw(self.path, '30', self.esc, new)
        self.assertEqual(vdf.loads(self.path.read_text())['UserLocalConfigStore']['Software']
                         ['Valve']['Steam']['apps']['30']['LaunchOptions'],
                         f'X="a b" {TOK} %command%')
        steam.set_launch_options_raw(self.path, '30', new, self.esc)
        self.assertEqual(self.path.read_bytes(), before)

    def test_backup_written(self):
        steam.set_launch_options_raw(self.path, '10', 'A=1 %command%', f'{TOK} A=1 %command%')
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual((self.path.parent / self.backups()[0]).read_text(), self.text)

    def test_unparseable_never_written(self):
        broken = self.text[:-3]                         # truncated: braces don't close
        self.path.write_text(broken)
        with self.assertRaises(steam.LocalConfigError):
            steam.set_launch_options_raw(self.path, '10', 'A=1 %command%', 'B=2 %command%')
        self.assertEqual((self.path.read_text(), self.backups()), (broken, []))

    def test_changed_meanwhile_refused(self):
        with self.assertRaises(steam.LocalConfigError):
            steam.set_launch_options_raw(self.path, '10', 'A=0 %command%', 'B=2 %command%')
        self.assertEqual(self.path.read_text(), self.text)

    def test_no_block_refused(self):
        with self.assertRaises(steam.LocalConfigError):
            steam.set_launch_options_raw(self.path, '99', None, '%command%')

    def test_missing_key_added_and_removed(self):
        before = self.path.read_bytes()
        self.assertTrue(steam.set_launch_options_raw(self.path, '20', None, f'{TOK} %command%'))
        data = vdf.loads(self.path.read_text())
        app = data['UserLocalConfigStore']['Software']['Valve']['Steam']['apps']['20']
        self.assertEqual(app['LaunchOptions'], f'{TOK} %command%')
        self.assertIn('\t\t\t\t\t\t"LaunchOptions"\t\t"', self.path.read_text())
        self.assertTrue(steam.set_launch_options_raw(self.path, '20', f'{TOK} %command%', None))
        self.assertEqual(self.path.read_bytes(), before)

    def test_bad_new_value_refused(self):
        with self.assertRaises(steam.LocalConfigError):
            steam.set_launch_options_raw(self.path, '10', 'A=1 %command%', 'a"b')
        self.assertEqual(self.path.read_text(), self.text)


# ---------------------------------------------------------------------------
# 6-7. The flags
# ---------------------------------------------------------------------------

@unittest.skipIf(vdf is None, "python-vdf not installed")
class Cli(unittest.TestCase):
    ACCOUNTS = ('111', '222')

    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.root = Path(d) / 'Steam'
        self.data = Path(d) / 'data'
        self.data.mkdir()
        self.texts = {}
        for acc in self.ACCOUNTS:
            cfg = self.root / 'userdata' / acc / 'config'
            cfg.mkdir(parents=True)
            self.texts[acc] = localconfig({'10': '-dx12', POE2: POE2_LINE})
            (cfg / 'localconfig.vdf').write_text(self.texts[acc])
        self.running = False
        base = {'version': 1, 'rev': 4, 'profile': {
            'env': [['MANGOHUD', '1'], ['DXVK_FRAME_RATE', '141']],
            'wrappers': ['game-performance', 'gamemoderun'], 'args': [], 'proton': None}}
        for p in (patch_cli('STEAM_ROOT', self.root), patch_cli('DATA_DIR', self.data),
                  patch_cli('steam_is_running', lambda: self.running),
                  patch_cli('resolve_steam_account',
                            lambda: ({'accountid': 111}, 'pinned')),
                  patch_cli('load_base', lambda: base)):
            p.start()
            self.addCleanup(p.stop)

    def lc(self, acc='111'):
        return self.root / 'userdata' / acc / 'config' / 'localconfig.vdf'

    def raw(self, appid=POE2, acc='111'):
        return steam.launch_options_raw(self.lc(acc), appid)[0]

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(sys, 'argv', ['nexus-cli', *argv]):
            try:
                fi._main()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue() + err.getvalue()

    def hook(self):
        return self.data / 'steam-hook' / steambase.HOOK_NAME

    def test_on_with_steam_closed_inserts_one_token(self):
        code, out = self.cli('--steam-base', POE2, 'on')
        self.assertEqual(code, 0, out)
        tok = steambase.token(self.hook(), POE2)
        self.assertEqual(self.raw(), POE2_LINE.replace('%command%', tok + ' %command%'))
        self.assertEqual(self.raw().count('nexus-steam-hook'), 1)
        self.assertEqual(self.lc('222').read_text(), self.texts['222'])    # other account untouched
        self.assertTrue(os.access(self.hook(), os.X_OK))
        sh = (self.data / 'steam-hook' / f'{POE2}.sh').read_text()
        self.assertIn('DXVK_FRAME_RATE=141', sh)
        self.assertNotIn('MANGOHUD=', sh)                   # the user's line sets it
        self.assertNotIn('gamemoderun', sh)                 # the user has game-performance
        state = steambase.load_state()['apps'][POE2]
        self.assertEqual((state['state'], state['account'], state['orig'], state['rev']),
                         ('on', '111', POE2_LINE, 4))
        self.assertEqual(sorted(state['skipped']),
                         ['env:MANGOHUD', 'wrapper:game-performance', 'wrapper:gamemoderun'])
        again = self.lc().read_bytes()
        self.assertEqual(self.cli('--steam-base', POE2, 'on')[0], 0)          # once only
        self.assertEqual(self.lc().read_bytes(), again)

    def test_steam_running_sets_pending_no_write(self):
        self.running = True
        code, out = self.cli('--steam-base', POE2, 'on')
        self.assertEqual(code, 0, out)
        self.assertIn('Steam is running', out)
        self.assertEqual(self.lc().read_text(), self.texts['111'])
        self.assertEqual(steambase.load_state()['apps'][POE2]['state'], 'pending-on')

    def test_flush_writes_pending(self):
        self.running = True
        self.cli('--steam-base', f'{POE2},10', 'on')
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        self.assertEqual(self.lc().read_text(), self.texts['111'])         # still running
        self.running = False
        code, out = self.cli('--steam-base-flush')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.raw().count('nexus-steam-hook'), 1)
        self.assertEqual(self.raw('10'), f"{steambase.token(self.hook(), '10')} %command% -dx12")
        self.assertEqual({a['state'] for a in steambase.load_state()['apps'].values()}, {'on'})

    def test_off_restores_line(self):
        self.cli('--steam-base', POE2, 'on')
        self.running = True
        self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 0)
        self.assertEqual(steambase.load_state()['apps'][POE2]['state'], 'pending-off')
        self.assertIn('nexus-steam-hook', self.raw())
        self.running = False
        code, out = self.cli('--steam-base', POE2, 'off')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.lc().read_text(), self.texts['111'])          # byte for byte
        self.assertNotIn(POE2, steambase.load_state()['apps'])
        self.assertFalse((self.data / 'steam-hook' / f'{POE2}.sh').exists())

    def test_off_after_hand_edit_leaves_line(self):
        self.cli('--steam-base', POE2, 'on')
        tok = steambase.token(self.hook(), POE2)
        cur = self.raw()
        mangled = cur.replace(tok, tok.replace(' ', '  '))
        steam.set_launch_options_raw(self.lc(), POE2, cur, mangled)
        code, out = self.cli('--steam-base', POE2, 'off')
        self.assertEqual(code, 1)
        self.assertEqual(self.raw(), mangled)
        self.assertEqual(steambase.load_state()['apps'][POE2]['state'], 'hand-edited')

    def test_off_writes_the_recorded_account(self):
        self.cli('--steam-base', POE2, 'on')
        with patch_cli('resolve_steam_account', lambda: ({'accountid': 222}, 'pinned')):
            self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 0)
        self.assertEqual(self.lc('111').read_text(), self.texts['111'])
        self.assertEqual(self.lc('222').read_text(), self.texts['222'])

    def test_all_off(self):
        self.cli('--steam-base', f'{POE2},10', 'on')
        self.assertEqual(self.cli('--steam-base', 'all', 'off')[0], 0)
        self.assertEqual(self.lc().read_text(), self.texts['111'])
        self.assertEqual(steambase.load_state()['apps'], {})

    def test_refusals(self):
        code, out = self.cli('--steam-base', str(0x80000001), 'on')
        self.assertEqual(code, 1)
        self.assertIn('Nexus shortcut', out)
        code, out = self.cli('--steam-base', '99', 'on')        # never started from Steam
        self.assertEqual(code, 1)
        self.assertIn('from Steam once', out)
        self.assertEqual(self.cli('--steam-base', 'all', 'on')[0], 2)
        self.assertEqual(self.cli('--steam-base', 'abc', 'on')[0], 2)
        self.assertEqual(self.cli('--steam-base', POE2, 'maybe')[0], 2)
        self.assertEqual(self.lc().read_text(), self.texts['111'])

    def test_status_json_shape(self):
        self.cli('--steam-base', POE2, 'on')
        code, out = self.cli('--steam-base-status', POE2, '--json')
        self.assertEqual(code, 0, out)
        st = json.loads(out)
        self.assertEqual({k: st[k] for k in ('appid', 'follow', 'state', 'pending',
                                              'steam_running', 'rev')},
                         {'appid': POE2, 'follow': True, 'state': 'on', 'pending': False,
                          'steam_running': False, 'rev': 4})
        self.assertIn('wrapper:gamemoderun', st['skipped'])
        self.assertIn('DXVK_FRAME_RATE=141', st['line'])
        self.assertNotIn('nexus-steam-hook', st['line'])
        st10 = json.loads(self.cli('--steam-base-status', '10', '--json')[1])
        self.assertEqual((st10['follow'], st10['state']), (False, 'off'))
        everything = json.loads(self.cli('--steam-base-status', '--json')[1])
        self.assertEqual(list(everything['apps']), [POE2])
        self.assertEqual(everything['hook'], str(self.hook()))

    def test_status_writes_nothing(self):
        self.cli('--steam-base-status', POE2, '--json')
        self.assertEqual(list(self.data.iterdir()), [])

    def test_failed_app_keeps_the_others_state(self):
        real = steambase.write_app_file
        calls = []

        def flaky(appid, raw):
            calls.append(appid)
            if len(calls) == 2:
                raise OSError(28, 'No space left on device')
            return real(appid, raw)
        with mock.patch.object(steambase, 'write_app_file', flaky):
            res = steambase.set_follow(f'10,{POE2}', True)
        self.assertEqual([ok for _a, ok, _m in res], [True, False])
        self.assertIn('No space left', res[1][2])
        self.assertEqual(self.raw(POE2), POE2_LINE)                    # nothing written
        self.assertEqual(steambase.load_state()['apps']['10']['state'], 'on')
        self.assertEqual(self.cli('--steam-base', '10', 'off')[0], 0)
        self.assertEqual(self.lc().read_text(), self.texts['111'])

    def test_state_save_failing_after_the_write(self):
        real = steambase._save_state
        calls = []

        def flaky(state):
            calls.append(1)
            if len(calls) == 2:                         # the save after the Steam write
                raise OSError(28, 'No space left on device')
            real(state)
        with mock.patch.object(steambase, '_save_state', flaky):
            res = steambase.set_follow(POE2, True)
        self.assertFalse(res[0][1])
        self.assertIn('nexus-steam-hook', self.raw())
        e = steambase.load_state()['apps'][POE2]                  # written ahead
        self.assertEqual((e['state'], e['orig']), ('pending-on', POE2_LINE))
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        self.assertEqual(steambase.load_state()['apps'][POE2]['state'], 'on')
        self.assertEqual(steambase.load_state()['apps'][POE2]['orig'], POE2_LINE)
        self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 0)
        self.assertEqual(self.lc().read_text(), self.texts['111'])

    def test_written_ahead_entry_turns_off_cleanly(self):
        real = steambase._save_state
        calls = []

        def flaky(state):
            calls.append(1)
            if len(calls) == 2:
                raise OSError(28, 'No space left on device')
            real(state)
        with mock.patch.object(steambase, '_save_state', flaky):
            steambase.set_follow(POE2, True)
        self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 0)    # still pending-on
        self.assertEqual(self.lc().read_text(), self.texts['111'])

    def test_legacy_hooked_line_without_orig(self):
        tok = steambase.token(steambase.ensure_hook(), '10')
        steam.set_launch_options_raw(self.lc(), '10', '-dx12', f'{tok} %command% -dx12')
        steambase._save_state({'version': 1, 'apps': {'10': {
            'follow': True, 'account': '111', 'state': 'pending-on'}}})
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        e = steambase.load_state()['apps']['10']
        self.assertEqual((e['state'], e['orig']), ('on', '%command% -dx12'))
        self.assertEqual(self.cli('--steam-base', '10', 'off')[0], 0)
        self.assertEqual(self.raw('10'), '%command% -dx12')        # same launch in Steam

    def test_failed_off_keeps_follow(self):
        self.cli('--steam-base', POE2, 'on')
        with mock.patch.object(steambase, 'set_launch_options_raw',
                               side_effect=steam.LocalConfigError('nope')):
            self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 1)
        e = steambase.load_state()['apps'][POE2]
        self.assertEqual((e['follow'], e['state']), (True, 'on'))
        self.assertIn('nexus-steam-hook', self.raw())

    def test_non_ascii_digits_refused(self):
        self.assertEqual(self.cli('--steam-base-status', '\u00b2')[0], 2)
        self.assertEqual(self.cli('--steam-base', '\u00b2', 'on')[0], 2)

    def test_corrupt_state_reads_empty(self):
        (self.data / 'steam_base.json').write_text('{not json')
        self.assertEqual(steambase.load_state(), {'version': 1, 'apps': {}})

    def test_flags_refused_without_launch_profiles(self):
        from nexus import features
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            for argv in (['--steam-base', POE2, 'on'], ['--steam-base-status'],
                         ['--steam-base-flush']):
                code, out = self.cli(*argv)
                self.assertEqual(code, 2, argv)
                self.assertIn("isn't available", out)
            self.assertNotIn('--steam-base', fi.build_parser().format_help())
        self.assertEqual(self.lc().read_text(), self.texts['111'])
        self.assertEqual(list(self.data.iterdir()), [])


if __name__ == '__main__':
    unittest.main()


class Regen(unittest.TestCase):
    """w-240: a base edit reaches Steam followers through their <appid>.sh only."""
    ACCOUNTS, setUp, lc, raw, cli, hook = (Cli.ACCOUNTS, Cli.setUp, Cli.lc, Cli.raw, Cli.cli,
                                           Cli.hook)

    def test_base_edit_rewrites_sh_not_localconfig(self):
        self.assertEqual(self.cli('--steam-base', POE2, 'on')[0], 0)
        lc, mtime = self.lc().read_bytes(), self.lc().stat().st_mtime_ns
        sh = self.data / 'steam-hook' / f'{POE2}.sh'
        new = {'version': 1, 'rev': 5, 'profile': {
            'env': [['DXVK_FRAME_RATE', '60']], 'wrappers': [], 'args': [], 'proton': None}}
        with patch_cli('load_base', lambda: new):
            self.assertEqual(steambase.regen_all(), 1)
        self.assertIn('DXVK_FRAME_RATE=60', sh.read_text())
        self.assertEqual((self.lc().read_bytes(), self.lc().stat().st_mtime_ns), (lc, mtime))
        self.assertEqual(steambase.load_state()['apps'][POE2]['rev'], 5)

    def test_regen_skips_off_and_never_writes_steam(self):
        self.cli('--steam-base', POE2, 'on')
        self.cli('--steam-base', POE2, 'off')
        before = self.lc().read_bytes()
        self.assertEqual(steambase.regen_all(), 0)
        self.assertFalse((self.data / 'steam-hook' / f'{POE2}.sh').exists())
        self.assertEqual(self.lc().read_bytes(), before)

    def test_regen_pending_while_steam_runs(self):
        self.running = True
        self.cli('--steam-base', POE2, 'on')
        self.assertEqual(steambase.regen_all(), 1)            # the file matters once written

    def test_counts_include_steam(self):
        self.cli('--steam-base', f'{POE2},10', 'on')
        self.assertEqual(steambase.follower_count(), 2)
        from nexus.cli import launchbase
        c = launchbase.counts({'games': {}})
        self.assertEqual((c['follow'], c['steam'], c['reach']), (0, 2, 2))

    def test_save_base_regenerates(self):
        self.cli('--steam-base', POE2, 'on')
        with mock.patch.object(steambase, 'regen_all', return_value=1) as regen:
            from nexus.cli import launchbase
            with patch_cli('load_base', launchbase.load_base):
                launchbase.save_base({'env': [['A', '1']], 'wrappers': [], 'args': [],
                                      'proton': None})
        regen.assert_called_once()
