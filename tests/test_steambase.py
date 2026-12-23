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
from tests.patching import linux_features, patch_cli  # noqa: E402
from nexus import cli as fi  # noqa: E402,F401  (loads every CLI module for patch_cli)
from nexus.cli import steam, steambase  # noqa: E402
from nexus import compat, platform as nx_platform  # noqa: E402

try:
    import vdf
except ImportError:
    vdf = None

# The feature is off in the Windows edition; these need the hook's real path on a sh line.
POSIX_LINE = "a Steam launch line is a sh line: a Windows path's backslashes don't fit"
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


def install(root: Path, appid, name: str, proton: bool = True, ac_dir: str | None = None,
            installdir: str | None = None) -> Path:
    """An installed Steam app in the fixture library: its appmanifest, its
    game folder (with an anti-cheat folder when asked) and, for a game that
    ran under Proton, its compatdata. The game folder."""
    apps = root / 'steamapps'
    idir = installdir or f'game{appid}'
    game = apps / 'common' / idir
    game.mkdir(parents=True, exist_ok=True)
    (apps / f'appmanifest_{appid}.acf').write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n'
        f'\t"installdir"\t\t"{idir}"\n\t"StateFlags"\t\t"4"\n}}\n')
    if proton:
        (apps / 'compatdata' / str(appid)).mkdir(parents=True, exist_ok=True)
    if ac_dir:
        (game / ac_dir).mkdir()
    return game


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
        with open(self.path, encoding='utf-8', newline='') as f:     # as written, CRLF and all
            self.assertEqual(f.read()[span[0]:span[1]], raw)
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
@linux_features                  # launch_profiles: off in the Windows edition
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
        for aid, name in (('10', 'Counter-Strike'), (POE2, 'Path of Exile 2'),
                          ('99', 'Never Started')):
            install(self.root, aid, name)
        self.cache = Path(d) / 'cache'
        self.mapping, self.protons = {}, {}
        self.running = False
        base = {'version': 1, 'rev': 4, 'profile': {
            'env': [['MANGOHUD', '1'], ['DXVK_FRAME_RATE', '141']],
            'wrappers': ['game-performance', 'gamemoderun'], 'args': [], 'proton': None}}
        for p in (patch_cli('STEAM_ROOT', self.root), patch_cli('DATA_DIR', self.data),
                  patch_cli('steam_is_running', lambda: self.running),
                  patch_cli('resolve_steam_account',
                            lambda: ({'accountid': 111}, 'pinned')),
                  patch_cli('load_base', lambda: base),
                  patch_cli('_read_compat_mapping', lambda: self.mapping),
                  patch_cli('list_protons', lambda: self.protons),
                  mock.patch.object(compat, 'CACHE_DIR', self.cache),
                  mock.patch.object(nx_platform, 'PROFILE', '')):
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

    def test_status_all_lists_installed_games_with_eligibility(self):
        """w-242: the chooser's one call: every installed game, whether it can
        follow, and whether it has Steam options of its own."""
        self.cli('--steam-base', POE2, 'on')
        code, out = self.cli('--steam-base-status', 'all', '--json')
        self.assertEqual(code, 0, out)
        games = {g['appid']: g for g in json.loads(out)['games']}
        self.assertEqual(set(games), {'10', POE2, '99'})
        self.assertEqual((games[POE2]['follow'], games[POE2]['state']), (True, 'on'))
        self.assertTrue(games['10']['own'])                    # '-dx12' is the user's own
        self.assertTrue(games[POE2]['own'])
        self.assertFalse(games['99']['own'])
        self.assertIn('ok', games['10']['eligible'])
        self.assertEqual(games['10']['name'], 'Counter-Strike')

    def test_status_all_parses_manifests_and_compat_once(self):
        """The chooser's call stays linear: no per-game manifest or config.vdf parse."""
        maps, apps = [], []
        from nexus import steamlib
        with patch_cli('_read_compat_mapping', lambda: maps.append(1) or {}), \
                mock.patch.object(steamlib, 'installed_app',
                                  lambda *a, **k: apps.append(a) or None):
            code, out = self.cli('--steam-base-status', 'all', '--json')
        self.assertEqual(code, 0, out)
        self.assertEqual((len(maps), apps), (1, []))
        self.assertEqual(len(json.loads(out)['games']), 3)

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



@linux_features                  # launch_profiles: off in the Windows edition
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



# ---------------------------------------------------------------------------
# w-241: safety rails
# ---------------------------------------------------------------------------

def awacy(cache: Path, games: list[dict]) -> None:
    """The Are We Anti-Cheat Yet list as Nexus caches it."""
    (cache / 'http').mkdir(parents=True, exist_ok=True)
    (cache / 'http' / compat.AWACY_FILE).write_text(json.dumps(games))


@linux_features                  # launch_profiles: off in the Windows edition
class Eligibility(unittest.TestCase):
    ACCOUNTS, setUp, lc, raw, cli, hook = (Cli.ACCOUNTS, Cli.setUp, Cli.lc, Cli.raw, Cli.cli,
                                           Cli.hook)

    def add_block(self, appid, raw='-x'):
        """Give `appid` a Steam settings block in account 111."""
        text = self.lc().read_text().replace(
            '\t\t\t\t\t"10"\n', f'\t\t\t\t\t"{appid}"\n\t\t\t\t\t{{\n'
            f'\t\t\t\t\t\t"LaunchOptions"\t\t"{raw}"\n\t\t\t\t\t}}\n\t\t\t\t\t"10"\n', 1)
        self.lc().write_text(text)
        return self.lc().read_text()

    def native(self, appid='20'):
        game = install(self.root, appid, 'Native Game', proton=False)
        (game / 'game.x86_64').write_bytes(b'\x7fELF\x02\x01\x01')
        return game

    def test_native_refused_with_reason(self):
        self.native()
        before = self.add_block('20')
        el = steambase.eligibility('20')
        self.assertEqual((el['ok'], el['reason']), (False, 'native'))
        self.assertIn('native Linux', el['text'])
        code, out = self.cli('--steam-base', '20', 'on')
        self.assertEqual(code, 1)
        self.assertIn('native Linux', out)
        self.assertEqual(self.lc().read_text(), before)
        self.assertNotIn('20', steambase.load_state()['apps'])
        self.assertTrue(steambase.eligibility(POE2)['ok'])

    def test_tool_refused(self):
        install(self.root, '1493710', 'Proton Experimental')
        install(self.root, '555', 'Steam Linux Runtime 3.0 (sniper)')
        for aid in ('1493710', '555'):
            before = self.add_block(aid)
            el = steambase.eligibility(aid)
            self.assertEqual((el['ok'], el['reason']), (False, 'tool'), aid)
            code, out = self.cli('--steam-base', aid, 'on')
            self.assertEqual(code, 1)
            self.assertIn('Steam tool', out)
            self.assertEqual(self.lc().read_text(), before)
        el = steambase.eligibility('12345')
        self.assertEqual((el['ok'], el['reason']), (False, 'not-installed'))

    def test_global_default_mapping_is_not_proton(self):
        self.native()
        self.add_block('20')
        self.mapping = {'0': 'proton_experimental', '20': ''}
        self.assertEqual(steambase.eligibility('20')['reason'], 'native')
        self.mapping = {'0': 'proton_experimental', '20': 'GE-Proton10-1'}
        self.assertTrue(steambase.eligibility('20')['ok'])            # forced to Proton
        self.assertEqual(self.cli('--steam-base', '20', 'on')[0], 0)

    def test_anticheat_shows_proton_ge_suggestion(self):
        install(self.root, '30', 'Listed Shooter')
        install(self.root, '40', 'Folder Shooter', ac_dir='BattlEye')
        for aid in ('30', '40'):
            self.add_block(aid)
        awacy(self.cache, [{'name': 'Listed Shooter', 'storeIds': {'steam': '30'},
                            'anticheats': ['Easy Anti-Cheat'], 'status': 'Denied'},
                           {'name': 'Fine', 'storeIds': {'steam': '10'}, 'anticheats': []}])
        self.protons = {'GE-Proton9-20': '/p/a', 'GE-Proton10-3': '/p/b',
                        'proton-cachyos': '/p/c'}
        el = steambase.eligibility('30')
        self.assertEqual((el['ok'], el['reason']), (False, 'anticheat'))
        self.assertIn('Easy Anti-Cheat', el['text'])
        self.assertIn('leaves it alone', el['text'])
        self.assertIn('GE-Proton10-3', el['suggestion'])
        self.assertIn('Compatibility', el['suggestion'])
        el = steambase.eligibility('40')
        self.assertEqual(el['reason'], 'anticheat')
        self.assertIn('BattlEye', el['text'])
        self.protons = {}
        self.assertIn('Install GE-Proton', steambase.eligibility('40')['suggestion'])
        self.assertTrue(steambase.eligibility('10')['ok'])           # listed without one
        before = self.lc().read_text()
        code, out = self.cli('--steam-base', '10,30', 'on')          # batch: skips with reason
        self.assertEqual(code, 0, out)
        self.assertIn('Easy Anti-Cheat', out)
        self.assertIn('Install GE-Proton', out)
        self.assertEqual(list(steambase.load_state()['apps']), ['10'])
        self.assertNotIn('nexus-steam-hook', self.raw('30'))
        self.assertNotEqual(self.lc().read_text(), before)          # 10 was written
        self.assertEqual(self.cli('--steam-base', '30', 'on')[0], 1)   # nothing went through
        st = json.loads(self.cli('--steam-base-status', '30', '--json')[1])
        self.assertEqual(st['eligible']['reason'], 'anticheat')
        code, out = self.cli('--steam-base', '30', 'on', '--force')
        self.assertEqual(code, 0, out)
        self.assertIn('nexus-steam-hook', self.raw('30'))

    def test_anticheat_cached_never_fetches(self):
        def no_net(*a, **k):
            raise AssertionError('fetched')
        with mock.patch.object(compat.net, 'cached', no_net), \
                mock.patch.object(compat.net, 'cached_json', no_net):
            self.assertIsNone(compat.anticheat_cached(30))           # no list yet
            awacy(self.cache, [{'storeIds': {'steam': '30'}, 'anticheats': ['BattlEye']}])
            self.assertEqual(compat.anticheat_cached(30)['anticheats'], ['BattlEye'])
            self.assertIsNone(compat.anticheat_cached(31))
            (self.cache / 'http' / compat.AWACY_FILE).write_text('{broken')
            self.assertIsNone(compat.anticheat_cached(30))

    def test_dev_profile_refused_without_force(self):
        with mock.patch.object(nx_platform, 'PROFILE', 'dev'):
            el = steambase.eligibility(POE2)
            self.assertEqual((el['ok'], el['reason']), (False, 'dev'))
            code, out = self.cli('--steam-base', POE2, 'on')
            self.assertEqual(code, 1)
            self.assertIn('--force', out)
            self.assertEqual(self.lc().read_text(), self.texts['111'])
            code, out = self.cli('--steam-base', POE2, 'on', '--force')
            self.assertEqual(code, 0, out)
            self.assertEqual(self.cli('--steam-base', POE2, 'off')[0], 0)    # off never checks
        self.assertEqual(self.lc().read_text(), self.texts['111'])

    def test_never_run_windows_game_is_not_called_native(self):
        game = install(self.root, '77', 'Windows Game', proton=False)
        (game / 'Game.exe').write_bytes(b'MZ')
        self.mapping = {'0': 'proton_experimental'}
        el = steambase.eligibility('77')
        self.assertEqual((el['ok'], el['reason']), (False, 'no-prefix'))
        self.assertIn("can't tell it runs through Proton yet", el['text'])
        self.assertIn('start it from Steam once', el['text'])
        self.assertNotIn('native', el['text'])
        install(self.root, '78', 'Empty Folder', proton=False)        # nothing to go by
        self.assertEqual(steambase.eligibility('78')['reason'], 'no-prefix')

    def test_eac_eos_folder(self):
        for aid, folder, ac in (('88', 'EasyAntiCheat_EOS', 'Easy Anti-Cheat'),
                                ('89', 'battleye_x64', 'BattlEye')):
            install(self.root, aid, 'Shooter', ac_dir=folder)
            el = steambase.eligibility(aid)
            self.assertEqual(el['reason'], 'anticheat', folder)
            self.assertIn(ac, el['text'])

    def test_force_skips_native_and_tool(self):
        self.native()
        self.add_block('20')
        self.assertEqual(self.cli('--steam-base', '20', 'on', '--force')[0], 0)
        self.assertIn('nexus-steam-hook', self.raw('20'))
        code, out = self.cli('--steam-base', str(0x80000001), 'on', '--force')
        self.assertEqual(code, 1)                                    # never a shortcut
        self.assertIn('Nexus shortcut', out)


@linux_features                  # launch_profiles: off in the Windows edition
class Doctor(unittest.TestCase):
    ACCOUNTS, setUp, lc, raw, cli, hook = (Cli.ACCOUNTS, Cli.setUp, Cli.lc, Cli.raw, Cli.cli,
                                           Cli.hook)

    def rows(self):
        out = []
        steambase.doctor_rows(lambda *a, **k: out.append((a, k)), 'Games')
        return [dict(zip(('group', 'status', 'title', 'detail', 'fix'), a), **k)
                for a, k in out]

    def stray(self, appid, acc, hook):
        """A hook token Nexus has no record of (state lost, another copy)."""
        cur = self.raw(appid, acc)
        new = steambase.insert_token(cur, steambase.token(hook, appid))
        steam.set_launch_options_raw(self.lc(acc), appid, cur, new)

    def test_dangling_token_flagged(self):
        self.assertEqual(self.cli('--steam-base', POE2, 'on')[0], 0)
        self.assertEqual(self.rows(), [])
        self.hook().unlink()
        from nexus.cli import doctor
        with mock.patch.object(doctor, 'load_config', return_value={}):
            checks = doctor.doctor_checks(self.root / 'Games')
        row = next(c for c in checks if 'Path of Exile 2' in c['title'])
        self.assertEqual((row['status'], row['title']),
                         ('fail', "Path of Exile 2: won't start from Steam"))
        self.assertEqual([(a['label'], a['args'], a['steam']) for a in row['actions']],
                         [('Restore', ['--steam-base-flush'], False),
                          ('Remove from Steam', ['--steam-base', POE2, 'off'], True)])
        self.assertFalse(self.hook().exists())                       # the doctor reads only

    def test_restore_rewrites_hook(self):
        self.cli('--steam-base', POE2, 'on')
        lc = self.lc().read_bytes()
        self.hook().unlink()
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        self.assertTrue(os.access(self.hook(), os.X_OK))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.lc().read_bytes(), lc)
        steambase.state_path().unlink()                              # state lost too
        self.hook().unlink()
        row = self.rows()[0]
        self.assertEqual(row['actions'][0]['label'], 'Restore')
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        self.assertTrue(self.hook().exists())

    def test_remove_token(self):
        self.stray('10', '222', '/gone/nexus-steam-hook')
        row = next(r for r in self.rows() if r['title'].startswith('Counter-Strike'))
        self.assertEqual(row['status'], 'fail')
        self.assertEqual([a['label'] for a in row['actions']], ['Remove from Steam'])
        self.running = True
        code, out = self.cli(*row['actions'][0]['args'])             # waits for Steam
        self.assertEqual(code, 0, out)
        self.assertIn('nexus-steam-hook', self.raw('10', '222'))
        self.running = False
        self.assertEqual(self.cli('--steam-base-flush')[0], 0)
        self.assertEqual(self.raw('10', '222'), '%command% -dx12')
        self.assertEqual(steambase.load_state()['apps'], {})
        self.assertEqual(self.rows(), [])

    def test_stray_token_with_a_hook_is_flagged(self):
        self.stray('10', '111', steambase.ensure_hook())
        row = self.rows()[0]
        self.assertEqual(row['status'], 'warn')
        self.assertEqual([a['label'] for a in row['actions']], ['Remove from Steam'])
        self.assertEqual([h['appid'] for h in steambase.hooked_apps()], ['10'])
        self.assertFalse(steambase.hooked_apps()[0]['known'])


@linux_features                  # launch_profiles: off in the Windows edition
class OffAll(unittest.TestCase):
    ACCOUNTS, setUp, lc, raw, cli, hook = (Cli.ACCOUNTS, Cli.setUp, Cli.lc, Cli.raw, Cli.cli,
                                           Cli.hook)
    stray = Doctor.stray

    def test_off_all_leaves_no_tokens(self):
        self.assertEqual(self.cli('--steam-base', POE2, 'on')[0], 0)
        self.stray('10', '222', steambase.hook_path())               # not in the state
        self.stray(POE2, '222', '/old/copy/nexus-steam-hook')        # same game, other account
        code, out = self.cli('--steam-base', 'all', 'off')
        self.assertEqual(code, 0, out)
        for acc in self.ACCOUNTS:
            self.assertNotIn('nexus-steam-hook', self.lc(acc).read_text(), acc)
        self.assertEqual(self.lc('111').read_text(), self.texts['111'])
        self.assertEqual(steambase.load_state()['apps'], {})
        self.assertEqual(steambase.hooked_apps(), [])

    def put(self, appid, acc, raw):
        cur = self.raw(appid, acc)
        steam.set_launch_options_raw(self.lc(acc), appid, cur, raw)

    def test_unreadable_account_reported(self):
        self.put('10', '222', f"{steambase.hook_path()} 10 %command%")
        self.lc('222').write_text(self.lc('222').read_text() + '\nbareword\n')
        code, out = self.cli('--steam-base', 'all', 'off')
        self.assertEqual(code, 1, out)
        self.assertIn('Steam account 222', out)
        self.assertNotIn('No Steam game follows', out)
        rows = Doctor.rows(self)
        self.assertEqual([(r['status'], r['title'].startswith('Steam account 222')) for r in rows],
                         [('warn', True)])

    @unittest.skipIf(sys.platform == 'win32', POSIX_LINE)
    def test_other_quoting_removed_by_its_own_text(self):
        h = str(steambase.hook_path())
        self.put('10', '222', f"'{h}' 10 %command% -dx12")
        found = steambase.hooked_apps()
        self.assertEqual([(f['appid'], f['text']) for f in found], [('10', f"'{h}' 10")])
        s, e = found[0]['span']
        self.assertEqual(self.raw('10', '222')[s:e], f"'{h}' 10")
        code, out = self.cli('--steam-base', 'all', 'off')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.raw('10', '222'), '%command% -dx12')

    @unittest.skipIf(sys.platform == 'win32', POSIX_LINE)
    def test_escaped_quotes_around_the_token(self):
        h = str(steambase.hook_path())
        self.put('10', '222', f'FOO=\\"a b\\" {h} 10 %command% -x \\"y\\"')
        self.assertEqual(self.cli('--steam-base', '10', 'off')[0], 0)
        self.assertEqual(self.raw('10', '222'), 'FOO=\\"a b\\" %command% -x \\"y\\"')

    @unittest.skipIf(sys.platform == 'win32', POSIX_LINE)
    def test_off_one_leaves_other_games(self):
        h = str(steambase.hook_path())
        self.put('10', '222', f"{h} 10 %command%")
        self.put(POE2, '222', f"{h} {POE2} %command%")
        self.assertEqual(self.cli('--steam-base', '10', 'off')[0], 0)
        self.assertEqual(self.raw('10', '222'), '%command%')
        self.assertEqual(self.raw(POE2, '222'), f"{h} {POE2} %command%")

    def test_dev_copy_leaves_release_tokens(self):
        release = '/release/data/steam-hook/nexus-steam-hook'
        self.stray('10', '222', release)
        with mock.patch.object(nx_platform, 'PROFILE', 'dev'):
            self.assertEqual(self.cli('--steam-base', POE2, 'on', '--force')[0], 0)
            self.assertEqual([r['title'] for r in Doctor.rows(self)], [])
            code, out = self.cli('--steam-base', 'all', 'off')
            self.assertEqual(code, 0, out)
            self.assertIn('another copy of Nexus', out)
            code, out = self.cli('--steam-base', '10', 'off')
            self.assertIn('another copy of Nexus', out)
        self.assertEqual(self.lc('111').read_text(), self.texts['111'])
        self.assertIn(release, self.raw('10', '222'))

    def test_docs_say_to_turn_it_off_before_removing(self):
        self.assertIn('nexus-cli --steam-base all off', (REPO / 'docs' / 'LINUX.md').read_text())


@linux_features                  # launch_profiles: off in the Windows edition
class Flatpak(unittest.TestCase):
    ACCOUNTS, lc, raw, cli = Cli.ACCOUNTS, Cli.lc, Cli.raw, Cli.cli

    def setUp(self):
        self.var = Path.home() / '.var/app/com.valvesoftware.Steam'
        self.addCleanup(shutil.rmtree, Path.home() / '.var', True)
        Cli.setUp(self)
        root = self.var / '.local/share/Steam'
        root.parent.mkdir(parents=True)
        shutil.copytree(self.root, root, symlinks=True)
        self.root = root
        p = patch_cli('STEAM_ROOT', root)
        p.start()
        self.addCleanup(p.stop)

    def test_hook_under_var_app(self):
        with mock.patch.object(nx_platform, 'SUFFIX', ''):
            self.assertEqual(steambase.hook_dir(), self.var / 'data' / 'nexus' / 'steam-hook')
            code, out = self.cli('--steam-base', POE2, 'on')
            self.assertEqual(code, 0, out)
            self.assertEqual([h for h, _a in steambase.find_tokens(self.raw())],
                             [str(self.var / 'data' / 'nexus' / 'steam-hook' /
                                  steambase.HOOK_NAME)])
            self.assertTrue(os.access(steambase.hook_path(), os.X_OK))
            self.assertFalse((self.data / 'steam-hook').exists())
        with mock.patch.object(nx_platform, 'SUFFIX', '-dev'):
            self.assertEqual(steambase.hook_dir().parent.name, 'nexus-dev')

    def test_wrappers_dropped_with_reason(self):
        user = steambase.user_profile('A=1 %command%')
        prof, skipped = steambase.merge(user, BASE, flatpak=True)
        self.assertEqual(prof['wrappers'], [])
        self.assertIn(['DXVK_FRAME_RATE', '141'], prof['env'])
        self.assertIn('flatpak:gamemoderun', skipped)
        self.assertIn('flatpak:mangohud', skipped)
        self.assertEqual(steambase.merge(user, BASE)[0]['wrappers'], ['gamemoderun', 'mangohud'])
        self.assertTrue(steambase.is_flatpak())
        self.assertEqual(self.cli('--steam-base', '10', 'on')[0], 0)
        sh = steambase.app_file('10').read_text()
        self.assertNotIn('gamemoderun', sh)
        self.assertIn('DXVK_FRAME_RATE=141', sh)
        st = json.loads(self.cli('--steam-base-status', '10', '--json')[1])
        self.assertIn('flatpak:gamemoderun', st['skipped'])
        code, out = self.cli('--steam-base-status', '10')
        self.assertIn("Flatpak Steam can't run", out)


if __name__ == '__main__':
    unittest.main()
