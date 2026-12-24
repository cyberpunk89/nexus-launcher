"""Moving a game, adding any Windows game, btrfs snapshots and the one-run
Proton try. The CLI runs against a throwaway HOME (the Sandbox of
test_nexus_cli); btrfs is a stand-in that copies folders, unless
NEXUS_TEST_BTRFS names a writable folder on a real btrfs volume."""

import errno
from contextlib import redirect_stdout
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests.patching import linux_features  # noqa: E402
from tests.oskind import linux_only  # noqa: E402
from tests.patching import patch_cli  # noqa: E402
from tests import test_nexus_cli as T  # noqa: E402
from nexus import cli  # noqa: E402
from nexus.cli import move as MV, snapshots as SN, importgame as IG  # noqa: E402


@linux_only                     # Windows: test_install_win.WindowsMove/WindowsImport
class MoveCli(T.Sandbox):
    def test_move_rewires_everything_and_keeps_heroic_entry(self):
        if T.steam_running():
            self.skipTest("Steam is running")
        self.cli('--heroic', 'test-game')
        app = self.registry()['heroic_app_name']
        dest_base = self.home / 'Other Drive'
        r = self.cli('--move', 'test-game', str(dest_base), '--json')
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(out['ok'] and out['renamed'], out)
        new = dest_base / 'test-game'
        e = self.registry()
        self.assertEqual(e['compatdata'], str(new))
        self.assertEqual(e['wine_prefix'], str(new / 'pfx'))
        self.assertTrue(e['exe'].startswith(str(new) + '/'))
        self.assertEqual(e['install_base'], str(dest_base))
        self.assertFalse(self.game_dir.exists())
        self.assertIn(str(new / 'pfx'), (new / 'launch.sh').read_text())
        lib = json.loads((self.heroic / 'sideload_apps/library.json').read_text())['games']
        mine = [g for g in lib if g['app_name'] == app]
        self.assertEqual(len(mine), 1)                          # updated, not duplicated
        self.assertEqual(mine[0]['install']['executable'], e['exe'])
        gc = json.loads((self.heroic / 'GamesConfig' / f'{app}.json').read_text())
        self.assertEqual(gc[app]['winePrefix'], str(new / 'pfx'))

    def test_move_refuses_a_taken_place(self):
        dest_base = self.home / 'Other'
        (dest_base / 'test-game').mkdir(parents=True)
        r = self.cli('--move', 'test-game', str(dest_base), check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('already exists', r.stderr)
        self.assertTrue(self.game_dir.exists())

    def test_import_a_game_folder(self):
        src = self.home / 'Downloads' / 'Some_Game'
        (src / 'bin').mkdir(parents=True)
        (src / 'bin' / 'Game.exe').write_bytes(b'\0' * 700_000)
        r = self.cli('--import', str(src), '--yes', '--no-steam', '--no-heroic',
                     '--no-artwork', '--no-desktop')
        reg = json.loads((tests.sandbox.data_dir(self.home) / 'games.json').read_text())['games']
        e = reg['some-game']
        self.assertEqual(e['display_name'], 'Some Game')
        self.assertIs(e['local'], True)
        self.assertTrue(Path(e['exe']).is_file(), r.stdout)
        self.assertIn('/pfx/drive_c/Games/some-game/bin/Game.exe', e['exe'])
        self.assertTrue(src.exists())                           # copied, not taken
        again = self.cli('--import', str(src), '--yes', check=False)
        self.assertEqual(again.returncode, 1)                   # never over an existing one

    def _games(self):
        return json.loads((tests.sandbox.data_dir(self.home) / 'games.json').read_text())['games']

    def test_add_exe_keeps_the_game_where_it_is(self):
        # A game another launcher installed: added by its .exe, nothing copied,
        # and uninstalling it from Nexus leaves the game alone (w-22).
        exe = self.home / 'Other Launcher' / 'Far Game' / 'FarGame.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'MZ' + b'\0' * 1000)
        self.cli('--add-exe', str(exe), '--name', 'Far Game', '--yes', '--no-steam',
                 '--no-heroic', '--no-artwork', '--no-desktop')
        e = self._games()['far-game']
        self.assertEqual(e['exe'], str(exe))
        self.assertTrue(e['local'] and e['added_exe'])
        self.assertIn(str(exe), Path(e['launcher']).read_text())
        self.assertFalse(Path(e['wine_prefix']).is_symlink())     # a prefix of its own
        self.cli('--uninstall', 'far-game', '--yes')
        self.assertTrue(exe.is_file())
        self.assertNotIn('far-game', self._games())

    def test_add_exe_in_its_own_prefix_links_it_and_never_deletes_it(self):
        theirs = self.home / 'Games' / 'lutris-thing'
        exe = theirs / 'drive_c' / 'Program Files' / 'Thing' / 'Thing.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'MZ' + b'\0' * 1000)
        self.cli('--add-exe', str(exe), '--name', 'Thing', '--in-prefix', '--yes', '--no-steam',
                 '--no-heroic', '--no-artwork', '--no-desktop')
        e = self._games()['thing']
        pfx = Path(e['wine_prefix'])
        self.assertTrue(pfx.is_symlink())
        self.assertEqual(pfx.resolve(), theirs.resolve())
        self.cli('--uninstall', 'thing', '--yes')
        self.assertTrue(exe.is_file() and (theirs / 'drive_c').is_dir())

    def test_add_exe_refuses_what_it_cannot_add(self):
        loose = self.home / 'Loose' / 'x.exe'
        loose.parent.mkdir(parents=True)
        loose.write_bytes(b'MZ')
        r = self.cli('--add-exe', str(loose), '--in-prefix', '--yes', check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Wine prefix', r.stderr)
        r = self.cli('--add-exe', str(self.home / 'nope.txt'), '--yes', check=False)
        self.assertEqual(r.returncode, 1)


# Only these tests: not every Sandbox test once more.
for _name in dir(T.Sandbox):
    if _name.startswith('test_') and _name not in MoveCli.__dict__:
        setattr(MoveCli, _name, None)


@linux_only                     # a Wine prefix; Windows: test_install_win.WindowsMove
class MoveCopy(unittest.TestCase):
    """Across drives: a copy, checked file by file, the old one set aside."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.base, self.dest = t / 'A', t / 'B'
        self.game = self.base / 'g'
        (self.game / 'pfx/drive_c/G').mkdir(parents=True)
        (self.game / 'pfx/drive_c/G/g.exe').write_bytes(b'x' * 1000)
        os.symlink('.', self.game / 'pfx' / 'pfx')
        self.entry = {'slug': 'g', 'display_name': 'G', 'exe': str(self.game / 'pfx/drive_c/G/g.exe'),
                      'compatdata': str(self.game), 'wine_prefix': str(self.game / 'pfx'),
                      'launcher': str(self.game / 'launch.sh'), 'source': 'install',
                      'install_base': str(self.base)}
        self.updates = {}

    def _move(self, corrupt=False):
        real_rename = os.rename

        def rename(a, b):
            if Path(a) == self.game and Path(b).parent == self.dest:
                raise OSError(errno.EXDEV, "cross-device")
            return real_rename(a, b)
        real_copy = MV._copy

        def copy(src, dest, total):
            real_copy(src, dest, total)
            if corrupt:
                (dest / 'pfx/drive_c/G/g.exe').write_bytes(b'x')
        with mock.patch.object(MV.os, 'rename', rename), \
                mock.patch.object(MV, '_copy', copy), \
                patch_cli('registry_get', side_effect=lambda s: dict(self.entry)), \
                patch_cli('update_registry_entry',
                          side_effect=lambda s, **kw: self.updates.update(kw)), \
                patch_cli('update_registry_size'), patch_cli('cmd_apply'), \
                patch_cli('prefix_processes', return_value=[]), \
                patch_cli('steam_is_running', return_value=False), \
                patch_cli('make_game_dir', side_effect=lambda p: p.mkdir() or False), \
                patch_cli('emit_event'), mock.patch('sys.stdout'):
            return MV.cmd_move(self.base, 'g', str(self.dest), as_json=True)

    def test_copies_checks_and_keeps_the_old_copy(self):
        self.assertEqual(self._move(), 0)
        self.assertTrue((self.dest / 'g/pfx/drive_c/G/g.exe').is_file())
        self.assertTrue(os.path.islink(self.dest / 'g/pfx/pfx'))
        self.assertEqual(self.updates['wine_prefix'], str(self.dest / 'g/pfx'))
        self.assertFalse(self.game.exists())
        self.assertEqual(len(list(self.base.glob('g.old-*'))), 1)

    def snapshot(self):
        s = self.base / '.nexus-snapshots' / 'g' / '20261020-120000-update'
        s.mkdir(parents=True)
        (s / 'save.dat').write_text('old')
        return s

    def test_snapshots_move_along(self):
        s = self.snapshot()
        self.assertEqual(self._move(), 0)
        new = self.dest / '.nexus-snapshots' / 'g' / s.name / 'save.dat'
        self.assertEqual(new.read_text(), 'old')
        self.assertFalse(s.parent.exists())

    def test_snapshots_that_cant_follow_stay_and_storage_offers_them(self):
        from nexus.cli import doctor
        s = self.snapshot()
        real = os.rename

        def rename(a, b):
            if Path(a) == s:
                raise OSError(errno.EXDEV, "cross-device")
            return real(a, b)
        with mock.patch.object(SN.os, 'rename', rename):
            self.assertEqual(SN.move_snapshots([s], self.dest / '.nexus-snapshots' / 'g'), [s])
        self.assertEqual((s / 'save.dat').read_text(), 'old')
        self.assertFalse((self.dest / '.nexus-snapshots').exists())
        found = doctor.snapshot_candidates({self.base}, {'g': {**self.entry,
                                                              'install_base': str(self.dest)}})
        self.assertEqual([(c['path'], c['reason'], c['preselect']) for c in found],
                         [(str(s), "the game moved to another drive", False)])

    def test_a_bad_copy_changes_nothing(self):
        self.assertEqual(self._move(corrupt=True), 1)
        self.assertTrue(self.game.is_dir())
        self.assertFalse((self.dest / 'g').exists())
        self.assertEqual(self.updates, {})

    def test_rebase_only_touches_paths_inside(self):
        e = {'compatdata': '/a/g', 'wine_prefix': '/a/g/pfx', 'exe': '/a/gx/other.exe',
             'launcher': '/a/g/launch.sh'}
        r = MV.rebase(e, Path('/a/g'), Path('/b/g'))
        self.assertEqual(r, {'compatdata': '/b/g', 'wine_prefix': '/b/g/pfx',
                             'launcher': '/b/g/launch.sh', 'install_base': '/b'})


class UninstallAdopted(unittest.TestCase):
    """Uninstall deletes only <base>/<slug>, and never anything of another
    launcher's that an adopted game points at."""

    def owned(self, entry, base='/b', slug='g'):
        from nexus.cli import uninstall as U
        return U._owned_game_dir({'install_base': base, **entry}, Path('/elsewhere'), slug)

    def test_owned_dir_equal_to_install_dir_is_not_owned(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t) / 'games'
            (base / 'g' / 'sub').mkdir(parents=True)
            far = Path(t) / 'heroic' / 'Game'
            far.mkdir(parents=True)
            adopted = {'adopted': 'heroic', 'install_base': str(base)}
            for theirs in ({'install_dir': str(base / 'g')},               # the same folder
                           {'install_dir': str(base / 'g' / 'sub')},       # inside it
                           {'exe': str(base / 'g' / 'sub' / 'x.exe')},
                           {'install_dir': str(base)},                     # it holds ours
                           {'install_dir': str(far), 'exe': str(base / 'g' / 'x.exe')}):
                with self.subTest(theirs=theirs):
                    self.assertIsNone(self.owned({**adopted, **theirs}, str(base)))
            self.assertEqual(self.owned({**adopted, 'install_dir': str(far),
                                         'exe': str(far / 'x.exe')}, str(base)), base / 'g')
            # not adopted: nothing changes
            self.assertEqual(self.owned({'install_dir': str(base / 'g')}, str(base)), base / 'g')

    def test_egl_folder_equal_to_base_slug_untouched(self):
        """Windows paths: an Epic Games Launcher folder that is, holds or sits
        in <base>\\<slug> (any case, either slash) is never Nexus's to delete."""
        base = 'C:\\Games'
        egl = {'adopted': 'egl', 'platform': 'windows', 'install_base': base}
        for theirs in ({'install_dir': 'c:/games/G'}, {'install_dir': 'C:\\GAMES\\g\\sub'},
                       {'exe': 'C:\\Games\\g\\Bin\\x.exe'}, {'install_dir': 'C:\\Games'}):
            with self.subTest(theirs=theirs):
                self.assertIsNone(self.owned({**egl, **theirs}, base, slug='g'))

    def test_move_refuses_an_adopted_game(self):
        said = io.StringIO()
        with patch_cli('registry_get', side_effect=lambda s: {
                'slug': 'g', 'adopted': 'heroic', 'install_base': '/b', 'display_name': 'G'}), \
                redirect_stdout(said):
            self.assertEqual(MV.cmd_move(Path('/b'), 'g', '/elsewhere', as_json=True), 1)
        self.assertIn('Heroic keeps', said.getvalue())

    def test_path_within_on_windows_paths(self):
        import ntpath
        from nexus.cli.common import path_within
        self.assertTrue(path_within('C:\\Games\\Heroic\\Demo', 'c:/games/heroic', ntpath))
        self.assertTrue(path_within('C:\\Games\\Demo', 'C:\\games\\demo\\', ntpath))
        self.assertFalse(path_within('C:\\Games\\DemoTwo', 'C:\\Games\\Demo', ntpath))
        self.assertFalse(path_within('D:\\Games\\Demo', 'C:\\Games\\Demo', ntpath))


class FakeBtrfs:
    """Subvolumes as plain folders, snapshots as copies."""

    def __call__(self, *args):
        if args[:2] == ('subvolume', 'create'):
            Path(args[2]).mkdir()
        elif args[:2] == ('subvolume', 'snapshot'):
            shutil.copytree(args[2], args[3], symlinks=True)
        else:
            raise AssertionError(args)


class SnapshotsKeepDefault(unittest.TestCase):
    """[snapshots] keep: the newest one per game unless set (docs say so too)."""

    def test_default_is_one_and_the_setting_is_clamped(self):
        from nexus.cli import config as C
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'config.toml'
            with mock.patch.object(C, 'CONFIG_PATH', path):
                path.write_text('[install]\n')
                self.assertEqual(C.load_config()['snapshots_keep'], 1)
                path.write_text('[snapshots]\nkeep = 3\n')
                self.assertEqual(C.load_config()['snapshots_keep'], 3)
                path.write_text('[snapshots]\nkeep = 99\n')
                self.assertEqual(C.load_config()['snapshots_keep'], 20)


class Snapshots(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.game = self.base / 'g'
        self.game.mkdir()
        (self.game / 'save.dat').write_text('v1')
        self.entry = {'slug': 'g', 'display_name': 'G', 'compatdata': str(self.game),
                      'wine_prefix': str(self.game / 'pfx'), 'source': 'install',
                      'install_base': str(self.base)}
        for p in (mock.patch.object(SN, '_btrfs', FakeBtrfs()),
                  mock.patch.object(SN, 'is_subvolume', lambda p: True),
                  mock.patch.object(SN.shutil, 'which', lambda n: '/usr/bin/' + n),
                  patch_cli('registry_get', side_effect=lambda s: dict(self.entry)),
                  patch_cli('prefix_processes', return_value=[]),
                  patch_cli('load_config', return_value={'snapshots_keep': 2})):
            p.start()
            self.addCleanup(p.stop)
        self.n = 0
        real_dt = SN.datetime

        class Clock(real_dt):                          # a new second for every snapshot
            @classmethod
            def now(cls, tz=None):
                self.n += 1
                return real_dt(2026, 10, 20, 12, 0, self.n)
        p = mock.patch.object(SN, 'datetime', Clock)
        p.start()
        self.addCleanup(p.stop)

    def test_take_keeps_the_newest_and_lists_newest_first(self):
        for reason in ('manual', 'update', 'proton'):
            SN.take('g', reason, self.base)
        snaps = SN.list_snapshots(self.entry, 'g')
        self.assertEqual([s['reason'] for s in snaps], ['proton', 'update'])
        self.assertEqual(snaps[0]['label'], "Before a Proton change")
        self.assertTrue((self.base / '.nexus-snapshots' / 'g').is_dir())

    def test_rollback_restores_and_can_itself_be_undone(self):
        snap = SN.take('g', 'update', self.base)
        (self.game / 'save.dat').write_text('v2')
        SN.rollback('g', snap.name, self.base)
        self.assertEqual((self.game / 'save.dat').read_text(), 'v1')
        before = [s for s in SN.list_snapshots(self.entry, 'g') if s['reason'] == 'before-rollback']
        self.assertEqual(len(before), 1)
        self.assertEqual((Path(before[0]['path']) / 'save.dat').read_text(), 'v2')
        self.assertEqual([p.name for p in self.base.iterdir() if 'rollback-' in p.name], [])

    def test_rollback_after_a_move_keeps_the_launcher_of_the_new_place(self):
        sh = self.game / 'launch.sh'
        sh.write_text('cd /old/place/g')
        snap = SN.take('g', 'update', self.base)
        sh.write_text(f'cd {self.game}  # now')
        SN.rollback('g', snap.name, self.base)
        self.assertEqual(sh.read_text(), f'cd {self.game}  # now')
        snap = SN.take('g', 'update', self.base)            # same place: as it was then
        sh.write_text(f'cd {self.game}  # later')
        SN.rollback('g', snap.name, self.base)
        self.assertEqual(sh.read_text(), f'cd {self.game}  # now')

    def test_rollback_is_refused_when_the_current_state_cant_be_kept(self):
        # A game reinstalled as a plain folder still has the snapshots of the
        # old one: rolling back would delete its saves with no way back.
        snap = SN.take('g', 'update', self.base)
        (self.game / 'save.dat').write_text('v2')
        with mock.patch.object(SN, 'is_subvolume', lambda p: False), \
                mock.patch.object(SN, 'fs_type', lambda p: 'btrfs'):
            with self.assertRaisesRegex(SN.SnapshotError, "enable them first"):
                SN.rollback('g', snap.name, self.base)
        self.assertEqual((self.game / 'save.dat').read_text(), 'v2')
        self.assertEqual([p.name for p in self.base.iterdir() if 'rollback-' in p.name], [])
        self.assertTrue(snap.is_dir())
        SN.rollback('g', snap.name, self.base)          # snapshots on again: it works
        self.assertEqual((self.game / 'save.dat').read_text(), 'v1')

    def test_bad_names_and_a_running_game_are_refused(self):
        with self.assertRaises(SN.SnapshotError):
            SN.rollback('g', '../../etc', self.base)
        snap = SN.take('g', 'manual', self.base)
        with patch_cli('prefix_processes', return_value=[42]):
            with self.assertRaises(SN.SnapshotError):
                SN.rollback('g', snap.name, self.base)
        with self.assertRaises(SN.SnapshotError):
            SN.take('g', 'Bad Reason', self.base)

    def test_not_a_subvolume_means_no_snapshot_not_an_error(self):
        with mock.patch.object(SN, 'is_subvolume', lambda p: False):
            self.assertIsNone(SN.take('g', 'update', self.base))

    def test_retrying_an_unfinished_update_keeps_the_good_snapshot(self):
        with patch_cli('load_config', return_value={'snapshots_keep': 1}):
            SN.auto_snapshot('g', 'update', self.base)
            (self.game / 'save.dat').write_text('half updated')
            (self.game / '.nexus-incomplete').write_text('{}')   # the update failed
            SN.auto_snapshot('g', 'update', self.base)
            SN.auto_snapshot('g', 'update', self.base)
            kept = [(Path(s['path']) / 'save.dat').read_text()
                    for s in SN.list_snapshots(self.entry, 'g')]
            self.assertEqual(kept, ['half updated', 'half updated', 'v1'])
            (self.game / '.nexus-incomplete').unlink()           # finished: back to `keep`
            SN.auto_snapshot('g', 'update', self.base)
            self.assertEqual(len(SN.list_snapshots(self.entry, 'g')), 1)

    def test_delete_removes_one(self):
        snap = SN.take('g', 'manual', self.base)
        SN.delete('g', snap.name, self.base)
        self.assertEqual(SN.list_snapshots(self.entry, 'g'), [])


@linux_only
class FsType(unittest.TestCase):
    def test_reads_mountinfo_longest_match(self):
        info = ("22 1 0:21 / / rw - ext4 /dev/a rw\n"
                "40 22 0:35 /@games /home/u/Games rw,noatime - btrfs /dev/b rw\n")
        with mock.patch.object(SN.Path, 'read_text', lambda self, **kw: info), \
                mock.patch.object(SN, 'existing_ancestor', lambda p: p), \
                mock.patch.object(SN.os.path, 'realpath', lambda p: str(p)):
            self.assertEqual(SN.fs_type(Path('/home/u/Games/FitGirl/x')), 'btrfs')
            self.assertEqual(SN.fs_type(Path('/home/u/other')), 'ext4')


@unittest.skipUnless(os.environ.get('NEXUS_TEST_BTRFS'), "set NEXUS_TEST_BTRFS=<dir on btrfs>")
class RealBtrfs(unittest.TestCase):
    def test_subvolume_snapshot_rollback_delete(self):
        base = Path(os.environ['NEXUS_TEST_BTRFS']) / f'nexus-test-{os.getpid()}'
        base.mkdir()
        self.addCleanup(lambda: SN.remove_game_dir(base))
        game = base / 'g'
        self.assertTrue(SN.make_game_dir(game, {'subvolumes': True}))
        self.assertTrue(SN.is_subvolume(game))
        (game / 'f').write_text('one')
        entry = {'slug': 'g', 'display_name': 'G', 'compatdata': str(game),
                 'source': 'install', 'install_base': str(base)}
        with patch_cli('registry_get', return_value=entry), \
                patch_cli('prefix_processes', return_value=[]):
            snap = SN.take('g', 'manual', base, keep=3)
            (game / 'f').write_text('two')
            SN.rollback('g', snap.name, base)
            self.assertEqual((game / 'f').read_text(), 'one')
            self.assertTrue(SN.is_subvolume(game))
            for s in SN.list_snapshots(entry, 'g'):
                SN.delete('g', s['name'], base)
        self.assertEqual(SN.remove_game_dir(game), [])

    def test_a_plain_folder_rolls_back_only_once_snapshots_are_on(self):
        base = Path(os.environ['NEXUS_TEST_BTRFS']) / f'nexus-test-{os.getpid()}'
        base.mkdir()
        self.addCleanup(lambda: SN.remove_game_dir(base))
        game = base / 'g'
        entry = {'slug': 'g', 'display_name': 'G', 'compatdata': str(game),
                 'source': 'install', 'install_base': str(base)}
        with patch_cli('registry_get', return_value=entry), \
                patch_cli('prefix_processes', return_value=[]):
            SN.make_game_dir(game, {'subvolumes': True})
            (game / 'f').write_text('one')
            snap = SN.take('g', 'manual', base, keep=3)
            SN.remove_game_dir(game)                        # uninstalled: the snapshot stays
            SN.make_game_dir(game, {'subvolumes': False})
            (game / 'f').write_text('two')
            with self.assertRaises(SN.SnapshotError):
                SN.rollback('g', snap.name, base)
            self.assertEqual((game / 'f').read_text(), 'two')
            SN.convert('g', base)
            SN.rollback('g', snap.name, base)
            self.assertEqual((game / 'f').read_text(), 'one')
            kept = [s['path'] for s in SN.list_snapshots(entry, 'g')
                    if s['reason'] == 'before-rollback']
            self.assertEqual([(Path(k) / 'f').read_text() for k in kept], ['two'])
            for s in SN.list_snapshots(entry, 'g'):
                SN.delete('g', s['name'], base)
        self.assertEqual(SN.remove_game_dir(game), [])


class Names(unittest.TestCase):
    def test_guess_name(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, 'setup_hollow_knight_1.5.78.11833_(64bit)_(43546).exe')
            f.write_bytes(b'MZ')
            with patch_cli('setup_product_name', return_value=None):
                self.assertEqual(IG.guess_name(f), 'Hollow knight')
            with patch_cli('setup_product_name', return_value='Hollow Knight'):
                self.assertEqual(IG.guess_name(f), 'Hollow Knight')
            folder = Path(d, 'Celeste_v1.4')
            folder.mkdir()
            self.assertTrue(IG.guess_name(folder).startswith('Celeste'))


@linux_only
class GalaxyStub(unittest.TestCase):
    """GOG's GOG_Galaxy_<Name>.exe only downloads the game through Galaxy:
    importing it would leave an empty prefix and a stuck incomplete card."""
    def _args(self, path):
        return mock.Mock(import_path=str(path))

    def test_galaxy_stub_by_name_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'GOG_Galaxy_Prince_of_Persia_The_Sands_of_Time.exe'
            f.write_bytes(b'MZ' + b'\0' * 64)
            err = io.StringIO()
            with mock.patch('sys.stderr', err), self.assertRaises(SystemExit):
                IG.import_source(self._args(f))
            self.assertIn('offline installer', err.getvalue())

    def test_galaxy_stub_by_version_info_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'renamed.exe'
            f.write_bytes(b'MZ' + 'GOG Galaxy - Game Installer.exe'.encode('utf-16-le'))
            with mock.patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                IG.import_source(self._args(f))

    def test_offline_installer_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'setup_prince_of_persia_181_gog_v2_(92028).exe'
            f.write_bytes(b'MZ' + b'\0' * 64)
            self.assertEqual(IG.import_source(self._args(f)), (f.resolve(), True))


@linux_only                     # --try-proton is Linux only (has('proton'))
class TryProton(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.launcher = Path(self.tmp.name, 'launch.sh')
        self.proton = Path(self.tmp.name, 'GE-Proton11-9', 'proton')
        self.proton.parent.mkdir()
        self.proton.write_text('')

    def _launch(self, text):
        self.launcher.write_text(text)
        started = []
        entry = {'slug': 'g', 'launcher': str(self.launcher)}
        with patch_cli('registry_get', return_value=entry), \
                patch_cli('prefix_processes', return_value=[]), \
                patch_cli('proton_by_name', return_value=self.proton), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': set()}), \
                mock.patch.object(cli.sunshine.subprocess, 'Popen',
                                  side_effect=lambda cmd, **k: started.append(k.get('env'))
                                  or mock.Mock(wait=mock.Mock(side_effect=cli.sunshine.subprocess.TimeoutExpired('x', 3)))), \
                mock.patch('sys.stdout'), mock.patch('sys.stderr'):
            try:
                cli.cmd_launch(Path(self.tmp.name), 'g', try_proton='GE-Proton11-9')
            except SystemExit as e:
                return started, e.code
        return started, 0

    def test_umu_launcher_gets_protonpath_for_one_run(self):
        started, code = self._launch('DEFAULT_PROTONPATH=/x\nexport PROTONPATH=...\n')
        self.assertEqual(code, 0)
        self.assertEqual(started[0]['PROTONPATH'], str(self.proton.parent))

    def test_other_runners_say_how_to_pin_it_instead(self):
        started, code = self._launch('"/x/proton" run game.exe\n')
        self.assertEqual((started, code), ([], 1))



@linux_only
class TryLaunchOverrides(unittest.TestCase):
    """--launch with --try-env/--try-unset/--try-wrapper: the run goes through
    a temporary launcher built from the profile plus the overrides; games.json
    and the game's own launch.sh are left alone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.launcher = d / 'launch.sh'
        self.launcher.write_text('#!/bin/bash\nexec wine game.exe\n')
        exe = d / 'pfx/drive_c/Game/game.exe'
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b'MZ')
        self.entry = {'slug': 'g', 'display_name': 'G', 'launcher': str(self.launcher),
                      'exe': str(exe), 'wine_prefix': str(d / 'pfx'),
                      'launch_via': 'steam', 'steam_appid': 0x80000001,
                      'launch': {'proton': None, 'env': [['DXVK_HUD', 'fps']],
                                 'wrappers': ['mangohud'], 'args': []}}
        self.cache = d / 'cache'

    def _launch(self, wait=False, game_rc=0, **kw):
        started, saved = [], []
        tracker = mock.Mock()
        tracker.wait = mock.Mock(side_effect=[cli.sunshine.subprocess.TimeoutExpired('x', 3),
                                              game_rc])
        out = io.StringIO()
        with patch_cli('registry_get', return_value=self.entry), \
                patch_cli('prefix_processes', return_value=[]), \
                patch_cli('update_registry_entry', side_effect=lambda *a, **k: saved.append(a)), \
                patch_cli('resolve_game_proton', return_value=None), \
                patch_cli('load_config', return_value={'runner': 'wine'}), \
                mock.patch.object(cli.sunshine, 'TRY_LAUNCH_DIR', self.cache), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': set()}), \
                mock.patch('nexus.steamlib.open_url') as steam_open, \
                mock.patch.object(cli.sunshine.subprocess, 'Popen',
                                  side_effect=lambda cmd, **k: started.append(cmd) or tracker), \
                mock.patch('sys.stdout', out), mock.patch('sys.stderr'):
            try:
                cli.cmd_launch(Path(self.tmp.name), 'g', wait=wait, **kw)
                code = 0
            except SystemExit as e:
                code = e.code
        self.assertFalse(steam_open.called, 'a try run never goes through Steam')
        return started, code, out.getvalue(), saved

    def test_the_run_uses_a_temporary_launcher_with_the_overrides(self):
        before = self.launcher.read_text()
        started, code, _, saved = self._launch(try_env=['PROTON_LOG=1'],
                                               try_unset=['DXVK_HUD'],
                                               try_wrapper=['gamemoderun'])
        self.assertEqual(code, 0)
        script = Path(started[0][-1])
        self.assertEqual(script.parent, self.cache)
        text = script.read_text()
        self.assertIn('export PROTON_LOG=1', text)
        self.assertNotIn('DXVK_HUD', text)
        self.assertIn('exec gamemoderun mangohud wine', text)
        self.assertEqual(self.launcher.read_text(), before)        # real launcher untouched
        self.assertEqual(self.entry['launch']['env'], [['DXVK_HUD', 'fps']])
        self.assertEqual(saved, [])                                  # nothing written

    def test_wait_json_reports_exit_duration_and_log(self):
        started, code, out, _ = self._launch(wait=True, game_rc=3, as_json=True,
                                             try_env=['PROTON_LOG=1'])
        self.assertEqual(code, 3)
        res = json.loads(out.strip().splitlines()[-1])
        self.assertEqual((res['slug'], res['exit']), ('g', 3))
        self.assertTrue(res['log'].endswith('g-last-launch.log'))
        self.assertIsInstance(res['duration_s'], (int, float))
        self.assertEqual(res['try']['env'], [['PROTON_LOG', '1']])
        self.assertEqual(res['profile']['env'], [['DXVK_HUD', 'fps'], ['PROTON_LOG', '1']])
        self.assertEqual(Path(res['launcher']).parent, self.cache)

    def test_a_reserved_name_is_refused_before_anything_starts(self):
        started, code, _, _ = self._launch(try_env=['WINEPREFIX=/elsewhere'])
        self.assertEqual((started, code), ([], 2))

    def test_wait_json_without_overrides_runs_from_nexus_not_steam(self):
        started, code, out, _ = self._launch(wait=True, game_rc=0, as_json=True)
        self.assertEqual(code, 0)
        self.assertEqual(started[0][-1], str(self.launcher))      # the real launch.sh
        self.assertEqual(json.loads(out.strip().splitlines()[-1])['exit'], 0)

    def test_without_overrides_launch_through_steam_is_unchanged(self):
        with mock.patch('nexus.steamlib.open_url', return_value=True) as steam_open, \
                patch_cli('registry_get', return_value=self.entry), \
                patch_cli('prefix_processes', return_value=[]), \
                patch_cli('touch_last_played'), \
                mock.patch('nexus.steamlib.running', return_value={'slugs': set()}), \
                mock.patch('sys.stdout'):
            cli.cmd_launch(Path(self.tmp.name), 'g')
        self.assertTrue(steam_open.called)


class KeepTry(unittest.TestCase):
    """--keep-try SLUG --try-…: the same merge a try run uses, saved as the
    game's profile (protongen's Keep), with the Proton pin kept."""

    def _keep(self, launch, **kw):
        saved, applied = [], []
        entry = {'slug': 'g', 'launch': launch}
        with patch_cli('registry_get', return_value=entry), \
                patch_cli('update_registry_entry', side_effect=lambda slug, **k: saved.append(k)), \
                patch_cli('cmd_apply', side_effect=lambda slug, cfg: applied.append(slug)), \
                mock.patch('sys.stdout'), mock.patch('sys.stderr'):
            try:
                cli.cmd_keep_try('g', {}, **kw)
                code = 0
            except SystemExit as e:
                code = e.code
        return saved, applied, code

    def test_the_merged_profile_is_saved_and_applied(self):
        launch = {'proton': 'GE-Proton11-9', 'env': [['DXVK_HUD', 'fps'], ['A', '1']],
                  'wrappers': ['game-performance', 'mangohud'], 'args': ['-dx12']}
        saved, applied, code = self._keep(launch, try_env=['PROTON_LOG=1'],
                                          try_unset=['DXVK_HUD', 'mangohud'],
                                          try_wrapper=['gamemoderun'])
        self.assertEqual((code, applied), (0, ['g']))
        prof = saved[0]['launch']
        self.assertEqual(prof['env'], [['A', '1'], ['PROTON_LOG', '1']])
        self.assertEqual(prof['wrappers'], ['game-performance', 'gamemoderun'])
        self.assertEqual((prof['args'], prof['proton']), (['-dx12'], 'GE-Proton11-9'))
        self.assertEqual(prof['source'], 'protongen bench')

    def test_a_refused_name_saves_nothing(self):
        saved, applied, code = self._keep({'env': []}, try_env=['WINEPREFIX=/x'])
        self.assertEqual((saved, applied, code), ([], [], 2))

    def test_nothing_to_keep_is_refused(self):
        saved, applied, code = self._keep({'env': []})
        self.assertEqual((saved, applied, code), ([], [], 2))

class StoreLibraryRows(unittest.TestCase):
    """--library tells the window which store games have an update (offline,
    from the daily check's cache) and the STORE:ID its commands take."""

    def rows(self, entries, cached):
        from nexus import sources, steamlib, storeupdates
        from nexus.cli import manage
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = io.StringIO()
        with mock.patch.object(storeupdates, 'cache_path', lambda: Path(tmp.name) / 'b.json'), \
                mock.patch.object(steamlib, 'scan', return_value=[]), \
                mock.patch.object(steamlib, 'heroic_store_games', return_value=[]), \
                mock.patch.object(sources, 'installed_games', return_value=[]), \
                patch_cli('managed_entries', return_value=entries), \
                patch_cli('incomplete_installs', return_value=[]), \
                patch_cli('load_config', return_value={'ledger': False,
                                                       'import_steam_log': False}), \
                mock.patch('nexus.net.get', side_effect=AssertionError('no network')), \
                redirect_stdout(out):
            storeupdates.check(entries, latest=lambda e: cached.get(e['store_id']), now=1e9)
            manage.cmd_library(Path(tmp.name), as_json=True)
        return {g['slug']: g for g in json.loads(out.getvalue())['games']}

    def test_cmd_library_store_update_and_spec_on_store_rows(self):
        new = {'build': '4444', 'version': '2.54'}
        got = self.rows([
            {'slug': 'a', 'display_name': 'A', 'store': 'gog', 'store_id': '1',
             'store_build': '3333'},
            {'slug': 'b', 'display_name': 'B', 'store': 'gog', 'store_id': '2',
             'store_build': '4444'},
            {'slug': 'c', 'display_name': 'C', 'store': 'gog', 'store_id': '3',
             'store_build': '3333', 'store_updating': '4444'},
            {'slug': 'd', 'display_name': 'D'}], {'1': new, '2': new})
        self.assertEqual((got['a']['store_spec'], got['a']['store_update']), ('gog:1', new))
        self.assertEqual((got['b']['store_spec'], got['b']['store_update']), ('gog:2', None))
        self.assertEqual(got['c']['store_update']['build'], '4444')       # cut update: pending
        self.assertNotIn('store_spec', got['d'])
        self.assertIsNone(got['d'].get('store_update'))


class RunningStoreGames(unittest.TestCase):
    def test_a_running_epic_game_is_playing(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from nexus import sources, steamlib
        from nexus.cli import manage
        snap = {'appids': set(), 'slugs': set(), 'exes': set(),
                'paths': ['C:\\Games\\Fable\\Fable.exe --flag']}
        epic = [{'slug': 'epic-Fable', 'source': 'epic', 'install_dir': 'C:\\Games\\Fable'},
                {'slug': 'epic-Fab', 'source': 'epic', 'install_dir': 'C:\\Games\\Fab'}]
        out = StringIO()
        with mock.patch.object(steamlib, 'running', return_value=snap), \
                mock.patch.object(sources, 'installed_games', return_value=epic), \
                patch_cli('managed_entries', return_value=[]), \
                mock.patch.object(steamlib, 'heroic_store_games', return_value=[]), \
                redirect_stdout(out):
            manage.cmd_running(Path('/nowhere'), as_json=True)
        self.assertEqual(json.loads(out.getvalue())['playing'], ['epic-Fable'])


@linux_only
@linux_features
class ImportUnpack(unittest.TestCase):
    """--import with a GOG installer: --unpack / [install] unpack pick between
    unpacking with innoextract and running the installer; the game's exe comes
    from goggame-<id>.info when it names one."""

    GOG = '1207658747'

    def setUp(self):
        from tests import installer_bytes as B
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.src = B.write(self.d, 'setup_some_game_1.0.exe', B.inno_exe('5.6.2', B.GOG_HEADER, False))
        self.base = self.d / 'games'
        self.base.mkdir()
        self.target = self.base / 'some-game' / 'pfx' / 'drive_c' / 'Games' / 'some-game'

    def go(self, flag, config, outcome, cands=None, during=None):
        from nexus.cli.unpack import Outcome
        runs, seen, finished = [], [], []
        shutil.rmtree(self.base / 'some-game', ignore_errors=True)
        pfx = mock.Mock(runner='wine', proton=None, env={})
        args = mock.Mock(import_path=str(self.src), interactive=False, log=False,
                         debug=False, clamav=False, unpack=flag)
        args.name = 'Some Game'

        def fake_install(src, info, **kw):
            if during and outcome[1]:
                during()
            return Outcome(*outcome)

        def fake_choose(info, mode, tool):
            seen.append(mode)
            return ('extract', '') if outcome[0] == 'extract' else ('run', 'x')

        def fake_finish(*a, **kw):
            finished.append(kw['game_exe'])
            return {'steam_pending': False, 'launch': 'x'}
        with mock.patch.object(IG, 'prepare_prefix', return_value=pfx), \
                mock.patch.object(IG, 'make_game_dir', return_value=False), \
                mock.patch.object(IG, 'write_incomplete_marker'), \
                mock.patch.object(IG, 'browser_muted'), \
                mock.patch.object(IG, 'emit_event'), \
                mock.patch.object(IG, 'load_config', return_value={'install_unpack': config}), \
                mock.patch.object(IG, '_finish_install', side_effect=fake_finish), \
                mock.patch.object(IG, 'exe_candidates',
                                  return_value=cands or [(900_000, self.target / 'Game.exe')]), \
                mock.patch('nexus.cli.importgame.unpack.install', side_effect=fake_install), \
                mock.patch('nexus.cli.importgame.unpack.choose', side_effect=fake_choose), \
                mock.patch.object(IG, 'run_installer',
                                  side_effect=lambda e, a, **kw: (runs.append((e, a)), during and during(), 0)[2]):
            IG.cmd_import(args, self.base)
        return seen, runs, finished

    def test_cli_flag_overrides_config(self):
        self.assertEqual(self.go(None, 'extract', ('extract', True))[0], ['extract'])
        self.assertEqual(self.go(None, 'run', ('run', False))[0], ['run'])
        self.assertEqual(self.go('run', 'extract', ('run', False))[0], ['run'])
        self.assertEqual(self.go('extract', 'run', ('extract', True))[0], ['extract'])

    def test_extracted_game_skips_the_installer_and_failed_unpack_runs_it(self):
        _, runs, _ = self.go('extract', 'run', ('extract', True))
        self.assertEqual(runs, [])
        _, runs, _ = self.go('extract', 'run', ('run', False, 'it exited with code 2'))
        self.assertEqual(len(runs), 1)

    def test_play_task_exe_preferred(self):
        play = self.target / 'bin' / 'play.exe'

        def during():
            play.parent.mkdir(parents=True, exist_ok=True)
            play.write_bytes(b'MZ')
            (self.target / f'goggame-{self.GOG}.info').write_text(json.dumps({'playTasks': [
                {'isPrimary': True, 'type': 'FileTask', 'path': 'bin\\play.exe',
                 'category': 'game'}]}))
        for outcome in (('extract', True), ('run', False)):
            _, _, finished = self.go('extract', 'run', outcome, during=during)
            self.assertEqual(Path(finished[-1]), play)

    def test_no_play_task_uses_largest_candidate(self):
        _, _, finished = self.go('extract', 'run', ('extract', True))
        self.assertEqual(Path(finished[-1]), self.target / 'Game.exe')


if __name__ == '__main__':
    unittest.main()
