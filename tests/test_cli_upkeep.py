"""w-305: the commands that move, replace or delete things and had no test of
their own: Proton install, remove and migrate, snapshots convert, reindex,
clean orphan compatdata, winetricks parts and importing settings.

In process, in a temp folder: Steam, GitHub, btrfs and winetricks are stand-ins,
so nothing here can reach the real ones."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import cleanup, net, protons as PR  # noqa: E402
from nexus.cli import (backup, common, doctor, gamecmds, protoncmds as PC, runner,  # noqa: E402
    snapshots as SN)
from tests.oskind import linux_only  # noqa: E402
from tests.patching import patch_cli  # noqa: E402


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        self.out, self.err = io.StringIO(), io.StringIO()

    def use(self, *patches):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_cmd(self, fn, *args, code=0):
        """Run a command, keeping what it prints; `code` is how it must exit."""
        self.out, self.err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            try:
                got = fn(*args) or 0
            except SystemExit as e:
                got = e.code
        self.assertEqual(got, code, self.out.getvalue() + self.err.getvalue())


class Proton(_Case):
    def setUp(self):
        super().setUp()
        self.builds = {}
        for name in ('GE-Proton10-1', 'GE-Proton10-2'):
            self.build(name)
        self.trashed, self.user = [], True
        self.use(patch_cli('list_protons', lambda *a, **k: self.builds, home='runner'),
                 patch_cli('damaged_protons', dict, home='runner'),
                 patch_cli('proton_tool_name', lambda p: 'tool-' + p.parent.name, home='runner'),
                 mock.patch.object(PR, 'is_user_build', lambda d: self.user),
                 mock.patch.object(PR, 'releases', lambda *a: {'releases': [
                     {'tag': 'GE-Proton10-3'}, {'tag': 'GE-Proton10-2'}]}),
                 mock.patch.object(cleanup, 'trash', self.trashed.append))

    def build(self, name):
        p = self.t / 'tools' / name / 'proton'
        p.parent.mkdir(parents=True)
        p.write_text('#!/bin/sh\n')
        self.builds[name] = p

    def install(self, tag, force=False, code=0):
        with mock.patch.object(PR, 'install',
                               return_value=self.t / 'tools' / 'new') as inst:
            self.run_cmd(PC.cmd_proton_install, tag, force, code=code)
        return inst

    def test_latest_is_the_first_release(self):
        inst = self.install('latest')
        self.assertEqual(inst.call_args.args[0]['tag'], 'GE-Proton10-3')
        self.assertIsNone(inst.call_args.kwargs['replace'])
        self.assertIn("Restart Steam", self.out.getvalue())

    def test_an_installed_or_unknown_one_downloads_nothing(self):
        self.install('GE-Proton10-2').assert_not_called()
        self.assertIn("already installed", self.out.getvalue())
        self.install('GE-Proton1-1', code=1).assert_not_called()

    def test_force_replaces_through_the_trash_but_never_a_system_package(self):
        self.assertIs(self.install('GE-Proton10-2', force=True).call_args.kwargs['replace'],
                      cleanup.trash)
        self.user = False
        self.install('GE-Proton10-2', force=True, code=1).assert_not_called()

    def test_offline_and_a_failed_install_exit_1(self):
        with mock.patch.object(PR, 'releases', side_effect=net.NetError('offline')):
            self.install('latest', code=1).assert_not_called()
        with mock.patch.object(PR, 'install', side_effect=PR.InstallError('checksum mismatch')):
            self.run_cmd(PC.cmd_proton_install, 'latest', code=1)
        self.assertIn('checksum mismatch', self.err.getvalue())

    def test_remove_keeps_a_build_in_use_and_trashes_a_free_one(self):
        used = {'GE-Proton10-1': ['Default for new games', 'Nexus: Hades'],
                'GE-Proton10-2': ['Default for new games']}
        self.use(patch_cli('proton_usage', lambda c: used, home='protoncmds'))
        self.run_cmd(PC.cmd_proton_remove, 'GE-Proton10-1', False, {}, code=1)
        self.assertIn('Nexus: Hades', self.err.getvalue())
        self.run_cmd(PC.cmd_proton_remove, 'nope', False, {}, code=1)
        self.assertEqual(self.trashed, [])
        self.run_cmd(PC.cmd_proton_remove, 'GE-Proton10-2', False, {})
        self.run_cmd(PC.cmd_proton_remove, 'GE-Proton10-1', True, {})
        self.assertEqual([p.name for p in self.trashed], ['GE-Proton10-2', 'GE-Proton10-1'])
        self.user = False
        self.run_cmd(PC.cmd_proton_remove, 'GE-Proton10-1', True, {}, code=1)
        self.assertEqual(len(self.trashed), 2)

    def migrate(self, running=False):
        """Move 10-1 to 10-2 with one game of each kind on each build."""
        old, new = self.builds['GE-Proton10-1'], self.builds['GE-Proton10-2']
        self.games = {'pinned': {'launch': {'proton': 'GE-Proton10-1', 'args': '-x'}},
                      'recorded': {'proton': 'GE-Proton10-1'},
                      'other': {'proton': 'GE-Proton10-2'}}
        self.applied, self.snapped, self.tools = [], [], {}
        gc = self.t / 'heroic' / 'GamesConfig'
        gc.mkdir(parents=True)
        for app, p in (('a', old), ('b', new)):
            (gc / f'{app}.json').write_text(json.dumps(
                {app: {'wineVersion': {'type': 'proton', 'bin': str(p)}, 'keep': 1}}))
        common._BACKED_UP.clear()
        self.use(patch_cli('load_registry', lambda: {'games': self.games}, home='registry'),
                 patch_cli('update_registry_entry',
                           lambda s, **kw: self.games[s].update(kw), home='registry'),
                 patch_cli('auto_snapshot', lambda s, *a: self.snapped.append(s), home='snapshots'),
                 patch_cli('cmd_apply', lambda s, c: self.applied.append(s), home='apply'),
                 patch_cli('_read_compat_mapping', lambda: {
                     '10': 'tool-GE-Proton10-1', '20': 'tool-GE-Proton10-2'}, home='steam'),
                 patch_cli('steam_is_running', lambda: running, home='steam'),
                 patch_cli('set_steam_compat_tool', self.tools.__setitem__, home='steam'),
                 patch_cli('find_heroic_config', lambda: self.t / 'heroic', home='heroic'))
        self.run_cmd(PC.cmd_proton_migrate, 'GE-Proton10-1', 'GE-Proton10-2', {})
        return {p.stem: json.loads(p.read_text())[p.stem] for p in gc.glob('*.json')}

    def test_migrate_moves_every_user_of_the_old_build(self):
        heroic = self.migrate()
        self.assertEqual(self.games['pinned']['launch'], {'proton': 'GE-Proton10-2', 'args': '-x'})
        self.assertEqual(self.games['recorded']['proton'], 'GE-Proton10-2')
        self.assertEqual(self.applied, ['pinned', 'recorded'])      # not the one already there
        self.assertEqual(self.snapped, ['pinned', 'recorded'])
        self.assertEqual(self.tools, {10: 'tool-GE-Proton10-2'})
        self.assertEqual(heroic['a']['wineVersion']['bin'], str(self.builds['GE-Proton10-2']))
        self.assertEqual(heroic['a']['keep'], 1)
        self.assertTrue(list((self.t / 'heroic' / 'GamesConfig').glob('a.json.*bak*')))

    def test_migrate_leaves_steam_alone_while_it_runs(self):
        self.migrate(running=True)
        self.assertEqual(self.tools, {})
        self.assertIn("Quit Steam and run this again", self.out.getvalue())

    def test_migrate_needs_both_builds(self):
        self.run_cmd(PC.cmd_proton_migrate, 'GE-Proton10-1', 'gone', {}, code=1)


class Convert(_Case):
    """--snapshots-enable: a plain folder becomes a subvolume, or stays as it was."""

    def setUp(self):
        super().setUp()
        self.game = self.t / 'g'
        (self.game / 'pfx').mkdir(parents=True)
        (self.game / 'pfx' / 'save.dat').write_text('mine')
        entry = {'slug': 'g', 'display_name': 'G', 'compatdata': str(self.game)}
        self.busy, self.cp = [], self.copy
        self.use(mock.patch.object(SN, '_game', lambda s, b: (entry, self.game)),
                 mock.patch.object(SN, 'is_subvolume', lambda p: False),
                 mock.patch.object(SN, 'btrfs_ready', lambda p: True),
                 mock.patch.object(SN, '_nocow', lambda p: False),
                 mock.patch.object(SN, '_btrfs', lambda *a: Path(a[-1]).mkdir()),
                 mock.patch.object(SN, 'prefix_processes', lambda m: self.busy),
                 mock.patch.object(SN.subprocess, 'run', lambda cmd, **k: self.cp(cmd)))

    def copy(self, cmd):
        self.assertIn('--reflink=always', cmd)
        shutil.copytree(self.game, cmd[-1], dirs_exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, '', '')

    def assert_untouched(self):
        self.assertEqual((self.game / 'pfx' / 'save.dat').read_text(), 'mine')
        self.assertEqual([p.name for p in self.t.iterdir()], ['g'])

    def test_swaps_the_copy_in_and_leaves_nothing_behind(self):
        (self.t / 'g.nexus-new').mkdir()                # an interrupted earlier try
        SN.convert('g', self.t)
        self.assert_untouched()

    def test_a_failed_copy_changes_nothing(self):
        self.cp = lambda cmd: subprocess.CompletedProcess(cmd, 1, '', 'not supported')
        with self.assertRaisesRegex(SN.SnapshotError, "nothing changed"):
            SN.convert('g', self.t)
        self.assert_untouched()

    def test_a_copy_that_differs_changes_nothing(self):
        def short(cmd):
            self.copy(cmd)
            (Path(cmd[-1]) / 'pfx' / 'save.dat').unlink()
            return subprocess.CompletedProcess(cmd, 0, '', '')
        self.cp = short
        with self.assertRaisesRegex(SN.SnapshotError, "didn't match"):
            SN.convert('g', self.t)
        self.assert_untouched()

    def test_a_running_game_is_left_alone(self):
        self.busy = [1]
        with self.assertRaisesRegex(SN.SnapshotError, "running"):
            SN.convert('g', self.t)
        self.assert_untouched()


class Reindex(_Case):
    def test_adds_only_what_the_registry_lacks(self):
        for slug in ('known', 'new-game'):
            (self.t / slug).mkdir()
            (self.t / slug / 'launch.sh').write_text('#!/bin/sh\n# Game: The New Game\n')
        launchers = self.t / 'launchers'
        launchers.mkdir()
        (launchers / 'outside.sh').write_text('#!/bin/sh\n')
        added = {}
        self.use(patch_cli('_installed_games', lambda b: [(s, self.t / s) for s in
                                                          ('known', 'new-game')], home='gamecmds'),
                 patch_cli('registry_get', lambda s: {'slug': s} if s == 'known' else None,
                           home='registry'),
                 patch_cli('register_game', lambda **kw: added.__setitem__(kw['slug'], kw),
                           home='registry'),
                 mock.patch.object(gamecmds, '_steam_appnames', list),
                 mock.patch.object(gamecmds, 'find_game_exe', lambda d: None),
                 mock.patch.object(gamecmds, 'LAUNCHERS_DIR', launchers))
        self.run_cmd(gamecmds.cmd_reindex, self.t)
        self.assertEqual(sorted(added), ['new-game', 'outside'])
        self.assertEqual(added['new-game']['display_name'], 'The New Game')
        self.assertEqual((added['new-game']['source'], added['outside']['source']),
                         ('install', 'add-steam'))
        self.assertIsNone(added['outside']['compatdata'])           # never a folder to delete
        self.assertIn("2 game(s) added", self.out.getvalue())


class Orphans(_Case):
    """--clean-orphan-compatdata moves one listed folder aside, and back."""

    def setUp(self):
        super().setUp()
        self.lib = self.t / 'steam'
        self.dir = self.lib / 'steamapps' / 'compatdata' / '3000000000'
        self.dir.mkdir(parents=True)
        (self.dir / 'save').write_text('x')
        row = {'path': self.dir, 'appid': 3000000000, 'reason': 'no shortcut',
               'library': str(self.lib), 'size_bytes': 1, 'has_savedata': True}
        self.use(mock.patch.object(doctor, 'find_orphan_compatdata', lambda b: [row]),
                 mock.patch.object(doctor, '_steam_libraries', lambda: [self.lib]))

    def clean(self, target, yes=False, code=0):
        self.run_cmd(doctor.cmd_clean_orphan_compatdata, self.t, target, yes, code=code)

    def test_only_a_listed_folder_and_only_after_yes(self):
        self.clean('12345', yes=True, code=1)
        for answer in ({'return_value': ''}, {'side_effect': EOFError}):
            with mock.patch('builtins.input', **answer):
                self.clean('3000000000')
            self.assertTrue(self.dir.is_dir())
        self.assertIn("SAVE DATA", self.out.getvalue())

    def test_moves_it_aside_and_remembers_where_from(self):
        self.clean('3000000000', yes=True)
        self.assertFalse(self.dir.exists())
        kept, = doctor.quarantined()
        self.assertEqual((Path(kept['path']) / 'save').read_text(), 'x')
        self.assertEqual(kept['origin'], str(self.dir))


@linux_only
class Deps(_Case):
    def setUp(self):
        super().setUp()
        self.ran = []
        self.use(mock.patch.object(runner, 'run', lambda cmd, extra_env=None, **k:
                                   self.ran.append((cmd, extra_env)) or 0))

    def deps(self, spec, **kw):
        self.ran.clear()
        self.run_cmd(lambda: runner.install_deps(self.t, {'A': '1'}, spec, **kw))
        return [cmd[-1] for cmd, _env in self.ran]

    def test_what_a_spec_installs(self):
        self.assertEqual(self.deps('none'), [])
        self.assertEqual(self.deps(''), [])
        self.assertEqual(self.deps(' VCRUN2022, ,corefonts'), ['vcrun2022', 'corefonts'])
        self.assertEqual(self.deps('all'), [name for name, _ in runner.COMMON_DEPS])

    def test_proton_uses_its_own_wine_and_umu_its_own_command(self):
        wine = self.t / 'ge' / 'files' / 'bin' / 'wine'
        wine.parent.mkdir(parents=True)
        wine.write_text('')
        proton = self.t / 'ge' / 'proton'
        self.deps('corefonts', runner='proton', proton=proton)
        cmd, env = self.ran[0]
        self.assertEqual((cmd[0], env['WINE'], env['A']), ('winetricks', str(wine), '1'))
        self.deps('corefonts', runner='umu', proton=proton)
        self.assertEqual(self.ran[0][0][:2], ['umu-run', 'winetricks'])


class ImportCommand(_Case):
    """--import-settings: what it prints and how it exits (test_backup has
    what an import may touch)."""
    PLAN = {'replace': ['/x/config.toml'], 'keep_secrets': ['torrent.password'],
            'games_added': ['a'], 'games_here': [], 'sessions_added': 2, 'art': 0,
            'games_missing': [{'slug': 'b', 'name': 'Tin Harbour', 'was': '/old/b'}]}

    def test_says_what_it_did_or_would_do(self):
        with mock.patch.object(backup, 'import_settings', return_value=self.PLAN):
            self.run_cmd(backup.cmd_import_settings, 'f', False, False)
            did = self.out.getvalue()
            self.run_cmd(backup.cmd_import_settings, 'f', True, False)
            would = self.out.getvalue()
            self.run_cmd(backup.cmd_import_settings, 'f', False, True)
        self.assertIn("Replaced /x/config.toml", did)
        self.assertIn("Tin Harbour: was at /old/b", did)
        self.assertIn("Would replace", would)
        self.assertTrue(json.loads(self.out.getvalue())['ok'])

    def test_a_file_that_is_not_one_exits_1(self):
        bad = self.t / 'x.tar.gz'
        bad.write_text('no')
        self.run_cmd(backup.cmd_import_settings, str(bad), False, True, code=1)
        self.assertFalse(json.loads(self.out.getvalue())['ok'])


if __name__ == '__main__':
    unittest.main()
