"""Store installs on the Windows edition (w-210): no prefix, the game in
<install base>\\<slug>, its redistributables and GOG's script interpreter
behind one UAC prompt (install_win.run_tools_elevated). Runs on Linux with
the Windows feature set; the prompt is faked. The @windows_only tests write
past 260 characters for real, on the VM."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import io
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from nexus import features
from nexus.cli import common, install_win as IW, runner
from tests.oskind import windows_only
from tests.test_gog_content import FakeGet, InstallBase
from tests import test_epic_content as tec
from tests import test_store_install as tsi
from tests import test_store_update as tsu

REAL_RUN_TOOLS = runner.run_windows_tools          # InstallBase fakes it; these use the real one


class Tools(unittest.TestCase):
    """runner.run_windows_tools without a prefix: one elevated batch."""

    def setUp(self):
        self.batches = []
        self.answer = None                 # None: every tool exits 0
        p = mock.patch.object(IW, 'run_tools_elevated', self.fake_batch)
        p.start()
        self.addCleanup(p.stop)
        self.out = io.StringIO()
        common.use_logger(common.Logger())
        p = mock.patch('sys.stdout', self.out)
        p.start()
        self.addCleanup(p.stop)

    def fake_batch(self, tools, on_each=None):
        self.batches.append([t.name for t in tools])
        if self.answer == 'declined':
            return None
        rcs = [self.answer.get(t.name, 0) if self.answer else 0 for t in tools]
        for i, rc in enumerate(rcs):
            if on_each:
                on_each(i, rc)
        return rcs

    def tools(self):
        return [runner.Tool('DirectX 9.0c', Path('/c/dx/DXSETUP.exe'), ['/silent'], key='DirectX'),
                runner.Tool('Visual C++ 2022', Path('/c/vc/VC_redist.x86.exe'), ['/q'],
                            key='MSVC2022'),
                runner.Tool('ISI', Path('/c/isi/scriptinterpreter.exe'), ['/DIR=C:\\G'])]

    def test_no_prefix_one_elevated_batch(self):
        self.answer = {'Visual C++ 2022': 3}
        heard = []
        with mock.patch.object(runner, 'run_installer') as one_by_one:
            got = runner.run_windows_tools(self.tools(), None,
                                           on_done=lambda k, rc: heard.append((k, rc)))
        one_by_one.assert_not_called()
        self.assertEqual(self.batches, [['DirectX 9.0c', 'Visual C++ 2022', 'ISI']])
        self.assertEqual(got, {'DirectX': 0, 'MSVC2022': 3, 'ISI': 0})
        self.assertEqual(heard, [('DirectX', 0), ('MSVC2022', 3), ('ISI', 0)])
        out = self.out.getvalue()
        for line in ("[1/3] DirectX 9.0c: ok", "[2/3] Visual C++ 2022: exit 3", "[3/3] ISI: ok"):
            self.assertIn(line, out)

    def test_windows_success_codes_are_ok(self):
        """1638 (a newer copy is there), 3010/1641 (a restart is wanted) are
        how VC++ and msiexec say it worked."""
        self.answer = {'DirectX 9.0c': 1638, 'Visual C++ 2022': 3010, 'ISI': 1603}
        runner.run_windows_tools(self.tools(), None)
        out = self.out.getvalue()
        for line in ("[1/3] DirectX 9.0c: ok", "[2/3] Visual C++ 2022: ok", "[3/3] ISI: exit 1603"):
            self.assertIn(line, out)
        self.assertEqual(runner.WINDOWS_OK, frozenset({0, 1638, 1641, 3010}))

    def test_declined_marks_every_tool_skipped(self):
        self.answer = 'declined'
        heard = []
        got = runner.run_windows_tools(self.tools(), None,
                                       on_done=lambda k, rc: heard.append((k, rc)))
        self.assertEqual(got, {'DirectX': None, 'MSVC2022': None, 'ISI': None})
        self.assertEqual(heard, [])
        self.assertNotIn('[1/3]', self.out.getvalue())


class WindowsBase(InstallBase):
    """A GOG install with the Windows edition's features: the real
    run_windows_tools, and the elevated batch faked (one call = one UAC
    prompt)."""

    def setUp(self):
        super().setUp()
        self.batches = []
        self.declined = False
        for p in (mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS)),
                  mock.patch.object(runner, 'run_windows_tools', REAL_RUN_TOOLS),
                  mock.patch.object(runner, 'prepare_prefix', self.no_prefix),
                  mock.patch.object(IW, 'run_tools_elevated', self.batch)):
            p.start()
            self.addCleanup(p.stop)

    def no_prefix(self, *a, **k):
        raise AssertionError("the Windows edition makes no prefix")

    def batch(self, tools, on_each=None):
        self.batches.append([t.name for t in tools])
        if self.declined:
            return None
        rcs = []
        for i, t in enumerate(tools):
            self.tools.append((t.name, t.exe, t.args))
            rcs.append(self.tool_rc.get(t.key or t.name, 0))
            if on_each:
                on_each(i, rcs[-1])
            if self.die_after == (t.key or t.name):
                raise SystemExit(1)                       # killed right after this one
        return rcs

    def events(self, out, name):
        return [json.loads(line.split(' ', 2)[2]) for line in out.splitlines()
                if line.startswith(f'@nexus {name} ')]


class WindowsInstall(WindowsBase):
    def test_installs_into_base_slug_without_prefix(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        game = self.base / 'sample-bento'
        e = self.entry()
        self.assertEqual((e['platform'], e['install_dir'], e['exe']),
                         ('windows', str(game), str(game / 'bin' / 'game.exe')))
        self.assertFalse(e.get('wine_prefix'))
        self.assertEqual((e['store'], e['store_id'], e['store_build'], e['store_version'],
                          e['store_lang'], e['store_platform']),
                         ('gog', '1000002', '4444', '2.54', 'en-US', 'windows'))
        self.assertNotIn('store_skipped', e)
        self.assertEqual((game / 'bin' / 'game.exe').read_bytes(), self.world.exe)
        self.assertTrue((game / '.nexus' / 'gog-support' / '1000002' / 'support' / 'vc.exe').is_file())
        self.assertFalse((game / 'pfx').exists())
        self.assertFalse((game / '.nexus-incomplete').exists())
        _, exe, args = self.tools[-1]
        self.assertEqual(exe.name, 'scriptinterpreter.exe')
        self.assertIn(f'/DIR={game}', args)
        self.assertIn(f'/supportDir={game / ".nexus" / "gog-support" / "1000002"}', args)
        installed = self.events(out, 'installed')
        self.assertEqual((installed[0]['slug'], installed[0]['skipped']), ('sample-bento', []))
        self.assertNotIn('prefix', out.lower())

    def test_redists_and_isi_share_one_prompt(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches, [['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI']])
        for line in ('[1/3] DirectX 9.0c: ok', '[2/3] Visual C++ Redist 2022: ok', '[3/3] ISI: ok'):
            self.assertIn(line, out)

    def test_resume_skips_tools_already_done(self):
        self.die_after = 'DirectX'
        code, out, err = self.install()
        self.assertEqual(code, 1)
        game = self.base / 'sample-bento'
        marker = json.loads((game / '.nexus-incomplete').read_text())
        self.assertEqual(marker['done'], ['DirectX'])
        self.die_after = None
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches[-1], ['Visual C++ Redist 2022', 'ISI'])
        self.assertEqual(self.entry()['install_dir'], str(game))

    def test_declined_prompt_leaves_playable_game_with_note(self):
        self.declined = True
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        game = self.base / 'sample-bento'
        e = self.entry()
        self.assertEqual(e['exe'], str(game / 'bin' / 'game.exe'))
        self.assertEqual(e['store_skipped'], ['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI'])
        self.assertFalse((game / '.nexus-incomplete').exists())
        self.assertIn("Redistributables skipped (the admin prompt was declined): DirectX 9.0c, "
                      "Visual C++ Redist 2022, ISI", out)
        self.assertNotIn('[1/3]', out)
        self.assertEqual(self.events(out, 'installed')[0]['skipped'],
                         ['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI'])

    def test_restart_wanted_counts_as_done(self):
        self.tool_rc = {'DirectX': 1638, 'MSVC2022': 3010}
        self.die_after = 'MSVC2022'
        code, out, err = self.install()
        self.assertEqual(code, 1)
        marker = json.loads((self.base / 'sample-bento' / '.nexus-incomplete').read_text())
        self.assertEqual(marker['done'], ['DirectX', 'MSVC2022'])
        self.assertNotIn('exited', out)
        self.die_after = None
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.batches[-1], ['ISI'])

    def test_platform_linux_still_refused(self):
        code, out, err = self.install('--platform', 'linux')
        self.assertEqual(code, 1)
        self.assertIn("Native Linux games aren't available here", out + err)
        self.assertFalse(self.base.exists())
        self.assertEqual(self.batches, [])

    def test_exe_fallback_skips_nexus_folder(self):
        """GOG's support files hold programs of their own (Prince of Persia's
        NVidia\\PrinceOfPersia.EXE): never the game's."""
        from nexus.cli import repack
        from nexus.sources import gog_content as gc

        def every_exe(root):
            return [(1, p) for p in sorted(Path(root).rglob('*.exe'))]
        self.world.support = {'support/PrinceOfPersia.exe': b'MZ' + b'\0' * 300}
        self.get = FakeGet(self.world.routes(self.serve))
        with mock.patch.object(gc, 'launch_exe', return_value=None), \
                mock.patch.object(repack, 'exe_candidates', every_exe):
            code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['exe'], str(self.base / 'sample-bento' / 'bin' / 'game.exe'))


def deep_install_dir(tmp: Path) -> Path:
    """An install folder of 215 characters wherever the temp folder is: the
    game's folder in it (228) stays under the 248 characters a folder can
    have without long paths (the user's own pick, not Nexus's), and its
    deepest file (a support file under .nexus, 270) passes 260. Cleaned up
    through platform.long_path, as shutil.rmtree can't reach that file on
    Windows."""
    base = tmp / ('g' * (113 - len(str(tmp)))) / ('h' * 100)
    assert len(str(base)) == 215, base
    return base


class LongPaths(WindowsBase):
    """Windows' 260-character limit, with long paths off as Windows ships."""

    def deep_base(self):
        """The deepest file: a support file, under .nexus."""
        from nexus import platform
        self.base = deep_install_dir(self.tmp)
        self.addCleanup(shutil.rmtree, platform.long_path(self.base.parent), True)
        return self.base / 'sample-bento' / '.nexus/gog-support/1000002/support/vc.exe'

    def test_warns_when_a_file_passes_260(self):
        from nexus import platform
        longest = self.deep_base()
        self.assertGreater(len(str(longest)), 260)
        with mock.patch.object(platform, 'long_paths_enabled', return_value=False):
            code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Windows' long paths are off", out)
        self.assertIn(f"{len(str(longest))} characters", out)

    def test_exactly_260_warns(self):
        """MAX_PATH counts the closing NUL: 259 characters is the longest
        path that fits."""
        from types import SimpleNamespace
        from nexus import platform
        from nexus.cli import storeinstall as si
        folder = 'C:\\' + 'x' * 200
        for length, warns in ((259, False), (260, True)):
            m = SimpleNamespace(entries=[SimpleNamespace(path='f' * (length - len(folder) - 1))])
            out = io.StringIO()
            with mock.patch.object(platform, 'long_paths_enabled', return_value=False), \
                    mock.patch('sys.stdout', out):
                common.use_logger(common.Logger())
                si._warn_long_paths('G', [(m, folder)])
            self.assertEqual("long paths are off" in out.getvalue(), warns, length)

    def test_no_warning_when_long_paths_are_on_or_paths_are_short(self):
        from nexus import platform
        for deep, on in ((False, False), (True, True)):
            with self.subTest(deep=deep, on=on):
                if self.reg.exists():
                    self.reg.unlink()
                if deep:
                    self.deep_base()
                else:
                    self.base = self.tmp / 'short'
                with mock.patch.object(platform, 'long_paths_enabled', return_value=on):
                    code, out, err = self.install()
                self.assertEqual(code, 0, out + err)
                self.assertNotIn("long paths are off", out)

    @windows_only
    def test_deep_file_lands_and_verifies(self):
        import os
        from nexus import platform
        deep = 'Content/' + 'Paks' * 30 + '/' + 'p' * 40 + '/level1.pak'    # 180 on its own
        self.world.game = {'bin/game.exe': self.world.exe, deep: b'level' * 100}
        self.get = FakeGet(self.world.routes(self.serve))
        self.base = self.tmp / ('g' * 60)
        self.addCleanup(shutil.rmtree, platform.long_path(self.base), True)    # past 260 too
        target = self.base / 'sample-bento' / deep
        self.assertGreater(len(str(target)), 260)
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(platform.long_path(target)))
        os.remove(platform.long_path(target))
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out.splitlines()[-1])['repaired'], 1)
        self.assertTrue(os.path.isfile(platform.long_path(target)))


from tests.test_store_update import UpdateBase  # noqa: E402  (after InstallBase's users)


class WindowsVerifyUpdate(WindowsBase, UpdateBase):
    """--store-verify and --store-update of a game the Windows edition
    installed: found by its install_dir, no prefix anywhere."""

    def setUp(self):
        super().setUp()
        self.root = self.game                       # no pfx/drive_c/Games/<slug>

    def test_verify_finds_install_dir(self):
        self.installed_old()
        (self.root / 'bin' / 'game.exe').unlink()
        (self.game / '.nexus' / 'gog-support' / '1000002' / 'support' / 'vc.exe').write_bytes(b'x')
        code, out, err = self.run_cli('--store-verify', self.SPEC, '--json', '--install-dir',
                                      str(self.base))
        self.assertEqual(code, 0, out + err)
        got = json.loads(out.splitlines()[-1])           # after the progress events
        self.assertEqual((got['broken'], got['repaired']), (2, 2))
        self.assertEqual((self.root / 'bin' / 'game.exe').read_bytes(), self.world.exe)

    def test_declined_redists_are_offered_again_on_update(self):
        self.declined = True
        self.installed_old()
        names = ['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI']
        self.assertEqual(self.entry()['store_skipped'], names)
        saved = json.loads((self.game / '.nexus' / 'store-manifest.json').read_text())
        self.assertNotIn('DirectX', saved['deps'])
        self.assertNotIn('MSVC2022', saved['deps'])
        self.declined = False
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches[-1], names)
        self.assertNotIn('store_skipped', self.entry())
        saved = json.loads((self.game / '.nexus' / 'store-manifest.json').read_text())
        self.assertLessEqual({'ISI', 'DirectX', 'MSVC2022'}, set(saved['deps']))

    def test_skipped_again_is_merged_not_doubled(self):
        self.declined = True
        self.installed_old()
        self.tool_rc = {}
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['store_skipped'],
                         ['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI'])

    def test_update_warns_about_long_paths(self):
        from nexus import platform
        self.base = deep_install_dir(self.tmp)
        self.addCleanup(shutil.rmtree, platform.long_path(self.base.parent), True)
        self.game = self.root = self.base / 'sample-bento'
        self.installed_old()
        with mock.patch.object(platform, 'long_paths_enabled', return_value=False):
            code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertIn("Windows' long paths are off", out)

    def test_update_runs_new_redists_in_one_prompt(self):
        self.installed_old()
        self.assertEqual(self.batches, [['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI']])
        saved = self.game / '.nexus' / 'store-manifest.json'
        data = json.loads(saved.read_text())
        data['deps'] = ['ISI', 'DirectX']               # as if 3333 had no VC++ 2022
        saved.write_text(json.dumps(data))
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches[1:], [['Visual C++ Redist 2022', 'ISI']])
        for rel, data in self.new.items():
            self.assertEqual((self.root / rel).read_bytes(), data, rel)
        self.assertFalse((self.root / 'data' / 'old.dat').exists())
        e = self.entry()
        self.assertEqual((e['store_build'], e['install_dir']), ('4444', str(self.game)))
        self.assertFalse((self.game / 'pfx').exists())
        self.assertNotIn('prefix', out.lower())


class WindowsUninstall(WindowsBase):
    """w-236: removing a Nexus store install also removes the GOG registry
    key its script interpreter wrote (one elevated batch), and never a key
    of a game Nexus didn't install."""

    GAMES = r'SOFTWARE\WOW6432Node\GOG.com\Games'

    def setUp(self):
        super().setUp()
        from nexus import platform
        from nexus.cli import uninstall
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.game = self.base / 'sample-bento'
        win = str(self.game).replace('/', '\\')
        self.keys = {'1000002': {'gameID': '1000002', 'path': win, 'dependsOn': ''},
                     '1000003': {'gameID': '1000003', 'path': win, 'dependsOn': '1000002'},
                     '1000009': {'gameID': '1000009', 'path': r'C:\GOG Games\Other',
                                 'dependsOn': ''}}
        self.batches.clear()
        self.tools.clear()
        for p in (mock.patch.object(platform, 'reg_subkeys',
                                    lambda path: self.keys if path == self.GAMES else {}),
                  mock.patch.object(platform, 'trash', lambda p: shutil.rmtree(p)),
                  mock.patch.object(uninstall, 'game_has_steam_shortcut', return_value=False),
                  mock.patch.object(uninstall, 'remove_heroic_entry')):
            p.start()
            self.addCleanup(p.stop)

    def uninstall(self):
        return self.run_cli('--uninstall', 'sample-bento', '--yes')

    def test_removes_its_gog_keys_behind_one_prompt(self):
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(self.entry())
        self.assertFalse(self.game.exists())
        self.assertEqual(len(self.batches), 1)
        deleted = [args[1] for _name, exe, args in self.tools]
        self.assertTrue(all(str(exe).lower().endswith('reg.exe') for _n, exe, _a in self.tools))
        self.assertEqual(deleted, ['HKLM\\' + self.GAMES + '\\1000002',
                                   'HKLM\\' + self.GAMES + '\\1000003'])

    def test_no_key_no_prompt(self):
        self.keys.pop('1000002')
        self.keys.pop('1000003')
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches, [])
        self.assertIsNone(self.entry())

    def test_galaxy_copy_elsewhere_is_left_alone(self):
        self.keys['1000002']['path'] = r'C:\GOG Games\Sample Bento'
        self.keys.pop('1000003')
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.batches, [])

    def test_declined_prompt_keeps_the_key_with_a_note(self):
        self.declined = True
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        self.assertIsNone(self.entry())               # the game itself is gone
        self.assertIn("GOG's registry entry was left", out + err)


if __name__ == '__main__':
    unittest.main()


class EpicWindowsInstall(tsi.EpicInstallBase):
    """--store-install epic:APP on the Windows edition (w-234): straight into
    <base>\\<slug>, no prefix and no launcher registry key, the prerequisite
    behind the one UAC prompt."""

    def setUp(self):
        self.batches, self.declined = [], False
        super().setUp()
        self.game = self.base / 'demo-game'

    def edition(self):
        return (mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS)),
                mock.patch.object(runner, 'run_windows_tools', REAL_RUN_TOOLS),
                mock.patch.object(runner, 'prepare_prefix', self.no_prefix),
                mock.patch.object(IW, 'run_tools_elevated', self.batch))

    def no_prefix(self, *a, **k):
        raise AssertionError("the Windows edition makes no prefix")

    def batch(self, tools, on_each=None):
        self.batches.append([t.name for t in tools])
        if self.declined:
            return None
        rcs = []
        for i, t in enumerate(tools):
            self.tools.append((t.key or t.name, t.exe, t.args))
            rcs.append(self.tool_rc.get(t.key or t.name, 0))
            if on_each:
                on_each(i, rcs[-1])
        return rcs

    def saved(self):
        return json.loads((self.game / '.nexus' / 'store-manifest.json').read_text())

    def test_installs_into_base_slug_no_prefix_no_hkcr(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual((e['platform'], e['install_dir'], e['exe']),
                         ('windows', str(self.game), str(self.game / 'Game/Bin/game.exe')))
        self.assertFalse(e.get('wine_prefix'))
        self.assertFalse((self.game / 'pfx').exists())
        self.assertFalse((self.game / 'launch.sh').exists())
        self.assertEqual(self.keys, [])                      # no HKCR\\com.epicgames.launcher
        self.assertEqual((e['store'], e['store_id'], e['store_build'], e['store_platform']),
                         ('epic', 'Demo', '1.0', 'windows'))
        self.assertEqual(e['epic'], {'ns': 'nsdemo', 'item': 'itemdemo', 'args': ['-fast'],
                                     'offline': False, 'ot': False})
        self.assertEqual((self.game / 'Game/Bin/game.exe').read_bytes(), tec.DATA[0][:600])
        # the prerequisite, run from the game's folder with its own arguments, behind one prompt
        self.assertEqual(self.batches, [['Epic Redist']])
        self.assertEqual([(k, a) for k, _, a in self.tools],
                         [('prereq:pre-1', ['/quiet', '/norestart'])])
        self.assertEqual(self.tools[0][1], self.game / 'Game/Data/tail.bin')
        self.assertEqual(self.saved()['deps'], ['prereq:pre-1'])
        for blob in (out, err, self.reg.read_text()):
            for bad in (tec.TOKEN, 'QTOK', 'r-SECRET'):
                self.assertNotIn(bad, blob)

    def test_declined_uac_leaves_playable_game_with_note(self):
        self.declined = True
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual(e['exe'], str(self.game / 'Game/Bin/game.exe'))
        self.assertEqual(e['store_skipped'], ['Epic Redist'])
        self.assertIn("Redistributables skipped (the admin prompt was declined): Epic Redist", out)
        self.assertEqual(self.saved()['deps'], [])           # offered again by the next update

    def test_prereq_once_across_update(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.tools.clear()
        self.batches.clear()
        raw, files, _ = tsu.EpicUpdate.build2(self, cmd='-fast -newer')
        tsu.EpicBase.go_live(self, raw, files)
        code, out, err = tsu.EpicUpdate.update(self)
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.tools, self.batches), ([], []))   # no second prompt
        self.assertEqual(self.saved()['deps'], ['prereq:pre-1'])
        self.assertEqual(self.entry()['store_build'], '2.0')
        self.assertEqual(self.entry()['install_dir'], str(self.game))

