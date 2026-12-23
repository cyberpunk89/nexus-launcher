"""w-248: Linux saves through the Ludusavi index. A prefix game (and a Steam
game's compatdata prefix) maps the manifest's Windows placeholders into its
Wine prefix, a native game maps the Linux ones onto the real home, both back
up and restore through files.json, and a game the index doesn't know keeps
the old prefix scan. Synthetic index, fake prefixes, no network."""

import contextlib
import io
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
from nexus import saves, steamlib  # noqa: E402
from nexus.cli import entry, savedata  # noqa: E402
from tests.patching import linux_features  # noqa: E402
from tests.oskind import linux_only  # noqa: E402

MANIFEST = '''---
Prefix Quest:
  files:
    "<winProgramData>/PrefixQuest/save.dat":
      tags:
        - save
    "<base>/saves":
      tags:
        - save
    "<winAppData>/PrefixQuest/profile.sav": {}
    "<xdgData>/PrefixQuest":
      when:
        - os: linux
  steam:
    id: 5001
Native Quest:
  files:
    "<xdgData>/NativeQuest":
      tags:
        - save
      when:
        - os: linux
    "<xdgConfig>/NativeQuest/conf.ini":
      tags:
        - save
      when:
        - os: linux
    "<base>/slots":
      tags:
        - save
      when:
        - os: linux
    "<winAppData>/NativeQuest":
      tags:
        - save
      when:
        - os: windows
    "<home>/.nativequest/keys.bin":
      when:
        - os: linux
  steam:
    id: 5002
Mac Only:
  files:
    "<home>/Library/MacOnly":
      when:
        - os: mac
'''
IDX = saves.build_index(MANIFEST.splitlines())


def put(path: Path, data='x') -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        self.home = self.t / 'home'
        self.home.mkdir()
        for p in (mock.patch.object(savedata, 'SAVES_DIR', self.t / 'saves'),
                  mock.patch.dict(os.environ, {'HOME': str(self.home)}),
                  mock.patch.object(saves, 'load_index', lambda *a, **k: IDX)):
            p.start()
            self.addCleanup(p.stop)

    def prefix_game(self, name='pq', root=None):
        """A registry entry for a prefix game; the prefix is <root>/<name>/pfx."""
        root = root or self.t / 'Games'
        pfx = root / name / 'pfx'
        (pfx / 'drive_c').mkdir(parents=True, exist_ok=True)
        exe = pfx / 'drive_c' / 'Games' / name / 'bin' / f'{name}.exe'
        put(exe, 'exe')
        return {'slug': name, 'display_name': 'Prefix Quest', 'wine_prefix': str(pfx),
                'exe': str(exe)}, pfx

    def steam(self, appid=5001, name='Prefix Quest', installdir='PrefixQuest', proton=True):
        root = self.t / 'Steam'
        (root / 'steamapps' / 'common' / installdir).mkdir(parents=True, exist_ok=True)
        (root / 'steamapps' / ('appmanifest_%d.acf' % appid)).write_text(
            '"AppState"\n{\n\t"appid"\t"%d"\n\t"name"\t"%s"\n\t"installdir"\t"%s"\n'
            '\t"StateFlags"\t"4"\n}\n' % (appid, name, installdir))
        pfx = root / 'steamapps' / 'compatdata' / str(appid) / 'pfx'
        if proton:
            (pfx / 'drive_c').mkdir(parents=True)
        return root, pfx


class Index(unittest.TestCase):
    def test_keeps_linux_and_windows_paths_but_not_other_systems(self):
        g = IDX['games']
        self.assertEqual(IDX['version'], saves.INDEX_VERSION)
        self.assertGreaterEqual(saves.INDEX_VERSION, 2)
        self.assertIn(['<xdgData>/NativeQuest', ['linux']], g['Native Quest'])
        self.assertIn(['<winAppData>/NativeQuest', ['windows']], g['Native Quest'])
        self.assertNotIn('Mac Only', g)

    def test_an_index_of_an_older_version_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'index.json'
            p.write_text(json.dumps({'version': 1, 'games': {}}))
            with mock.patch.object(saves, 'INDEX_PATH', p):
                self.assertIsNone(saves._read_index())

    def test_the_test_home_index_matches_the_current_version(self):
        seeded = json.loads((tests.sandbox.cache_dir(os.environ['NEXUS_TEST_HOME'])
                             / 'ludusavi' / 'index.json').read_text())
        self.assertEqual(seeded['version'], saves.INDEX_VERSION)

    def test_resolve_picks_paths_for_its_system(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            put(d / 'win' / 'NativeQuest' / 'a.sav')
            put(d / 'data' / 'NativeQuest' / 'b.sav')
            folders = {'<winAppData>': str(d / 'win'), '<xdgData>': str(d / 'data')}
            entry_ = IDX['games']['Native Quest']
            win = saves.resolve(entry_, d / 'base', folders)
            lin = saves.resolve(entry_, d / 'base', folders, system='linux')
            self.assertEqual([f.name for f, _ in win], ['a.sav'])
            self.assertEqual([f.name for f, _ in lin], ['b.sav'])


@linux_only                     # POSIX paths, XDG folders, a real home
class Folders(unittest.TestCase):
    def test_prefix_folders_sit_inside_the_prefix(self):
        f = saves.prefix_folders(Path('/g/pfx'))
        self.assertEqual(f['<home>'], '/g/pfx/drive_c/users/steamuser')
        self.assertEqual(f['<winAppData>'], '/g/pfx/drive_c/users/steamuser/AppData/Roaming')
        self.assertEqual(f['<winLocalAppData>'], '/g/pfx/drive_c/users/steamuser/AppData/Local')
        self.assertEqual(f['<winDocuments>'], '/g/pfx/drive_c/users/steamuser/Documents')
        self.assertEqual(f['<winPublic>'], '/g/pfx/drive_c/users/Public')
        self.assertEqual(f['<winProgramData>'], '/g/pfx/drive_c/ProgramData')

    def test_linux_folders_follow_the_xdg_variables(self):
        f = saves.linux_folders(Path('/h'))
        self.assertEqual((f['<home>'], f['<xdgData>'], f['<xdgConfig>']),
                         ('/h', '/h/.local/share', '/h/.config'))
        with mock.patch.dict(os.environ, {'HOME': '/h', 'XDG_DATA_HOME': '/x/data',
                                          'XDG_CONFIG_HOME': '/x/cfg'}):
            f = saves.linux_folders()
        self.assertEqual((f['<xdgData>'], f['<xdgConfig>']), ('/x/data', '/x/cfg'))


class PrefixGame(Fixture):
    def test_programdata_and_install_folder_saves_back_up_and_restore(self):
        e, pfx = self.prefix_game()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'program data')
        b = put(pfx / 'drive_c/Games/pq/saves/slot1.sav', 'install folder')
        c = put(pfx / 'drive_c/users/steamuser/AppData/Roaming/PrefixQuest/profile.sav', 'roaming')
        src = savedata.save_source(e)
        self.assertEqual(src.kind, 'manifest')
        self.assertEqual(src.base, pfx / 'drive_c/Games/pq')       # the game's folder, not the prefix
        self.assertEqual(sorted(savedata.source_files(src)), sorted([a, b, c]))
        dest, n, failed = savedata.backup_source('pq', src)
        self.assertEqual((n, failed), (3, []))
        for f in (a, b, c):
            f.unlink()
        self.assertEqual(savedata.restore_manifest_saves('pq', src.folders, src.base), (3, []))
        self.assertEqual((a.read_text(), b.read_text(), c.read_text()),
                         ('program data', 'install folder', 'roaming'))

    def test_a_game_that_moved_restores_into_its_new_place(self):
        e, pfx = self.prefix_game()
        put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'one')
        put(pfx / 'drive_c/Games/pq/saves/slot1.sav', 'two')
        savedata.backup_source('pq', savedata.save_source(e))
        new_root = self.t / 'Elsewhere'
        new_root.mkdir()
        (self.t / 'Games' / 'pq').rename(new_root / 'pq')
        moved = {**e, 'wine_prefix': str(new_root / 'pq' / 'pfx'),
                 'exe': e['exe'].replace(str(self.t / 'Games'), str(new_root))}
        src = savedata.save_source(moved)
        # a reinstall in the new place: nothing of the old saves there
        for f in (new_root / 'pq' / 'pfx' / 'drive_c').rglob('*.dat'):
            f.unlink()
        for f in (new_root / 'pq' / 'pfx' / 'drive_c').rglob('*.sav'):
            f.unlink()
        self.assertEqual(savedata.restore_manifest_saves('pq', src.folders, src.base), (2, []))
        self.assertEqual((new_root / 'pq/pfx/drive_c/ProgramData/PrefixQuest/save.dat').read_text(), 'one')
        self.assertEqual((new_root / 'pq/pfx/drive_c/Games/pq/saves/slot1.sav').read_text(), 'two')
        self.assertFalse((self.t / 'Games' / 'pq').exists())     # nothing written to the old place

    def test_an_old_backup_without_placeholders_still_restores_to_absolute_paths(self):
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        d = self.t / 'saves' / 'pq' / '20260101-000000'
        put(d / '0' / 'save.dat', 'old')
        (d / savedata.SAVE_FILES_MAP).write_text(json.dumps({'0/save.dat': str(f)}))
        f.unlink()
        src = savedata.save_source(e)
        self.assertEqual(savedata.restore_manifest_saves('pq', src.folders, src.base), (1, []))
        self.assertEqual(f.read_text(), 'old')

    def test_an_unknown_game_keeps_the_prefix_scan(self):
        e, pfx = self.prefix_game()
        e['display_name'] = 'No Such Game'
        s = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/slot.sav', 'scan')
        put(pfx / 'drive_c/ProgramData/Other/save.dat')            # not in the old scan
        src = savedata.save_source(e)
        self.assertEqual(src.kind, 'prefix')
        self.assertEqual(savedata.source_files(src), [s])
        dest, n, _ = savedata.backup_source('pq', src)
        self.assertEqual(n, 1)
        self.assertFalse(savedata.is_manifest_backup(dest))
        s.unlink()
        self.assertEqual(savedata.restore_prefix_saves('pq', pfx), (1, []))
        self.assertEqual(s.read_text(), 'scan')

    def test_the_scan_covers_locallow_too(self):
        e, pfx = self.prefix_game()
        e['display_name'] = 'No Such Game'
        s = put(pfx / 'drive_c/users/steamuser/AppData/LocalLow/Studio/Game/save1.json')
        self.assertEqual(savedata.source_files(savedata.save_source(e)), [s])

    def test_no_index_means_the_scan(self):
        e, pfx = self.prefix_game()
        s = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/slot.sav')
        put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat')
        src = savedata.save_source(e, index=None)
        self.assertEqual((src.kind, savedata.source_files(src)), ('prefix', [s]))

    def test_a_known_game_with_nothing_at_the_known_places_still_gets_the_scan(self):
        e, pfx = self.prefix_game()
        s = put(pfx / 'drive_c/users/steamuser/Documents/My Games/PQ/slot.sav')
        src = savedata.save_source(e)
        self.assertEqual((src.kind, savedata.source_files(src)), ('manifest', [s]))
        self.assertIsNotNone(src.entry)        # the scan's files ride along with the index's

    def test_a_manifest_backup_never_goes_through_the_prefix_mirror_restore(self):
        e, pfx = self.prefix_game()
        put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat')
        dest, _, _ = savedata.backup_source('pq', savedata.save_source(e))
        self.assertTrue(savedata.is_manifest_backup(dest))
        self.assertTrue((dest / '0').is_dir())          # numbered roots, no drive_c mirror
        self.assertFalse((dest / 'drive_c').exists())


@linux_only                     # POSIX paths, XDG folders, a real home
class NativeGame(Fixture):
    def native(self):
        base = self.home / 'Games' / 'nq'
        base.mkdir(parents=True)
        return {'slug': 'nq', 'display_name': 'Native Quest', 'platform': 'linux',
                'install_dir': str(base)}, base

    def test_saves_in_xdg_home_and_install_folders_are_found_and_restored(self):
        e, base = self.native()
        a = put(self.home / '.local/share/NativeQuest/slot1.sav', 'data')
        b = put(self.home / '.config/NativeQuest/conf.ini', 'config')
        c = put(base / 'slots' / 'one.sav', 'install')
        d = put(self.home / '.nativequest/keys.bin', 'home')
        put(self.home / '.config/NativeQuest/other.ini')            # not listed
        src = savedata.save_source(e)
        self.assertEqual((src.kind, src.system), ('manifest', 'linux'))
        self.assertEqual(sorted(savedata.source_files(src)), sorted([a, b, c, d]))
        savedata.backup_source('nq', src)
        for f in (a, b, c, d):
            f.unlink()
        self.assertEqual(savedata.restore_manifest_saves('nq', src.folders, src.base), (4, []))
        self.assertEqual([f.read_text() for f in (a, b, c, d)], ['data', 'config', 'install', 'home'])

    def test_the_windows_paths_of_the_game_are_not_looked_at(self):
        e, base = self.native()
        put(self.home / '.local/share/NativeQuest/slot1.sav')
        put(self.home / 'AppData/Roaming/NativeQuest/w.sav')
        files = savedata.source_files(savedata.save_source(e))
        self.assertEqual([f.name for f in files], ['slot1.sav'])

    def test_a_game_the_index_does_not_know_is_unknown(self):
        e, base = self.native()
        e['display_name'] = 'Nobody Knows'
        src = savedata.save_source(e)
        self.assertIsNone(src.kind)
        self.assertIn(savedata.NO_SAVE_PATHS, src.why)

    def test_noise_is_dropped_below_a_save_folder(self):
        e, base = self.native()
        s = put(self.home / '.local/share/NativeQuest/slot1.sav')
        put(self.home / '.local/share/NativeQuest/logs/today.txt')
        put(self.home / '.local/share/NativeQuest/shader.cache')
        self.assertEqual(savedata.source_files(savedata.save_source(e)), [s])

    def test_an_entry_with_neither_prefix_nor_platform_has_no_source(self):
        self.assertIsNone(savedata.save_source({'slug': 'x'}))


@linux_only                     # POSIX paths, XDG folders, a real home
class SteamGame(Fixture):
    def test_a_steam_game_is_found_by_its_appid(self):
        root, _ = self.steam()
        app = steamlib.installed_app(root, 5001)
        self.assertEqual((app['name'], app['appid']), ('Prefix Quest', 5001))
        self.assertEqual(app['install_dir'], str(root / 'steamapps/common/PrefixQuest'))
        self.assertEqual(app['compatdata'], str(root / 'steamapps/compatdata/5001'))
        self.assertIsNone(steamlib.installed_app(root, 9))

    def test_proton_saves_back_up_and_restore(self):
        root, pfx = self.steam()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'pd')
        b = put(root / 'steamapps/common/PrefixQuest/saves/s.sav', 'install')
        src = savedata.steam_save_source(5001, steam_root=root)
        self.assertEqual(src.kind, 'manifest')
        self.assertEqual(sorted(savedata.source_files(src)), sorted([a, b]))
        savedata.backup_source('steam-5001', src)
        a.unlink()
        b.unlink()
        self.assertEqual(savedata.restore_manifest_saves('steam-5001', src.folders, src.base), (2, []))
        self.assertEqual((a.read_text(), b.read_text()), ('pd', 'install'))

    def test_no_index_match_scans_the_compatdata_prefix(self):
        root, pfx = self.steam(5999, 'Mystery', 'Mystery')
        s = put(pfx / 'drive_c/users/steamuser/AppData/Local/Mystery/save.bin')
        src = savedata.steam_save_source(5999, steam_root=root)
        self.assertEqual((src.kind, savedata.source_files(src)), ('prefix', [s]))
        dest, n, _ = savedata.backup_source('steam-5999', src)
        self.assertEqual((n, dest.parent), (1, self.t / 'saves' / 'steam-5999'))
        s.unlink()
        self.assertEqual(savedata.restore_prefix_saves('steam-5999', src.pfx), (1, []))
        self.assertTrue(s.is_file())

    def test_a_native_steam_game_uses_the_linux_places(self):
        root, _ = self.steam(5002, 'Native Quest', 'NativeQuest', proton=False)
        a = put(self.home / '.local/share/NativeQuest/slot.sav')
        src = savedata.steam_save_source(5002, steam_root=root)
        self.assertEqual((src.kind, src.system), ('manifest', 'linux'))
        self.assertEqual(savedata.source_files(src), [a])

    def test_a_game_that_is_not_installed_has_no_source(self):
        root, _ = self.steam()
        self.assertIsNone(savedata.steam_save_source(777, steam_root=root))


class Cli(Fixture):
    def run_cmd(self, fn, *argv, registry=None):
        args = entry.build_parser().parse_args(list(argv))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(entry, 'registry_get', lambda s: (registry or {}).get(s)), \
                self.assertRaises(SystemExit) as cm:
            fn(args, self.t / 'Games')
        return cm.exception.code or 0, out.getvalue()

    def test_backup_then_restore_keeps_the_current_saves_first(self):
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        reg = {'pq': e}
        code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'pq', registry=reg)
        self.assertEqual(code, 0, out)
        f.write_text('newer')
        code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'pq', registry=reg)
        self.assertEqual(code, 0, out)
        self.assertEqual(f.read_text(), 'old')
        kept = [d for d in (self.t / 'saves' / 'pq').iterdir()
                if d.name.endswith(savedata.PRE_RESTORE)]
        self.assertEqual(len(kept), 1)
        self.assertEqual(next(kept[0].rglob('save.dat')).read_text(), 'newer')

    def _dirs(self, *names, slug='pq'):
        for n in names:
            put(self.t / 'saves' / slug / n / 'drive_c/x.sav', n)

    def test_an_older_backup_can_be_chosen_and_undone(self):
        """w-293: --save-backups lists them, --from restores that one, and the
        copy kept before a restore is itself on the list."""
        import json
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'good')
        reg = {'pq': e}
        backup = lambda: self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'pq',   # noqa: E731
                                      registry=reg)
        listed = lambda: json.loads(self.run_cmd(     # noqa: E731
            entry._cmd_save_backups, '--save-backups', 'pq', '--json')[1])['backups']
        restore = lambda name: self.run_cmd(entry._cmd_restore_saves, '--restore-saves',  # noqa: E731
                                            'pq', '--from', name, registry=reg)
        backup()
        f.write_text('broken')
        backup()
        rows = listed()
        self.assertEqual([r['kind'] for r in rows], ['manual', 'manual'])
        self.assertEqual((rows[0]['files'], rows[0]['size']), (1, 6))
        code, out = restore(rows[1]['name'])
        self.assertEqual(code, 0, out)
        self.assertIn(rows[1]['name'], out)
        self.assertEqual(f.read_text(), 'good')
        undo = [r for r in listed() if r['kind'] == 'before-restore']
        self.assertEqual(len(undo), 1)
        self.assertEqual(restore(undo[0]['name'])[0], 0)
        self.assertEqual(f.read_text(), 'broken')

    def test_an_older_prefix_mirror_can_be_chosen(self):
        e, pfx = self.prefix_game()
        e['display_name'] = 'No Such Game'
        s = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/slot.sav', 'v1')
        reg = {'pq': e}
        for text in ('v1', 'v2'):
            s.write_text(text)
            self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'pq', registry=reg)
        code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'pq', '--from',
                                 savedata.save_backups('pq')[1]['name'], registry=reg)
        self.assertEqual(code, 0, out)
        self.assertEqual(s.read_text(), 'v1')

    def test_only_a_listed_backup_can_be_named(self):
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'mine')
        self._dirs('20260101-000000')
        self._dirs('20260101-000000', slug='other')
        for name in ('', '..', '../other/20260101-000000', '20260101',
                     str(self.t / 'saves' / 'other' / '20260101-000000')):
            code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'pq',
                                     f'--from={name}', registry={'pq': e})
            self.assertEqual(code, 1, name)
            self.assertIn('No save backup found', out)
        self.assertEqual(f.read_text(), 'mine')

    def test_automatic_backups_keep_older_ones_too(self):
        """w-293: an evening of bad sessions leaves yesterday's and last week's."""
        # 2026-12-23 is a Wednesday
        self._dirs('20261223-200000-auto', '20261223-190000-auto', '20261223-180000-auto',
                   '20261223-170000-auto', '20261222-220000-auto', '20261222-210000-auto',
                   '20261221-200000-auto', '20261219-200000-auto', '20261218-200000-auto',
                   '20261120-200000-auto', '20261119-200000-auto', '20261001-200000-auto',
                   'odd-auto', '20261001-100000', '20261001-110000-before-restore')
        savedata.prune_auto_backups('pq')
        left = {d.name for d in (self.t / 'saves' / 'pq').iterdir()}
        self.assertEqual(left, {
            '20261223-200000-auto', '20261223-190000-auto', '20261223-180000-auto',
            '20261222-220000-auto', '20261219-200000-auto', '20261120-200000-auto',
            'odd-auto', '20261001-100000', '20261001-110000-before-restore'})
        self.assertEqual(savedata.prune_auto_backups('pq'), [])        # settled

    def test_a_backup_a_day_never_piles_up_and_always_reaches_back(self):
        from datetime import datetime, timedelta
        day = datetime(2026, 11, 1, 20)
        for n in range(60):
            for hour in range(4):
                self._dirs(f"{day + timedelta(days=n, hours=hour - 3):%Y%m%d-%H%M%S}-auto")
                savedata.prune_auto_backups('pq')
        left = sorted(d.name for d in (self.t / 'saves' / 'pq').iterdir())
        self.assertLessEqual(len(left), 6)
        last = day + timedelta(days=59)
        self.assertLess(datetime.strptime(left[0][:8], '%Y%m%d'), last - timedelta(days=7))

    def test_a_restore_that_cannot_keep_the_current_saves_overwrites_nothing(self):
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        reg = {'pq': e}
        self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'pq', registry=reg)
        f.write_text('newer')
        real = savedata.shutil.copy2

        def boom(src, dst, *a, **k):
            if savedata.PRE_RESTORE in str(dst):
                raise OSError("disk full")
            return real(src, dst, *a, **k)
        with mock.patch.object(savedata.shutil, 'copy2', boom):
            code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'pq',
                                     registry=reg)
        self.assertEqual(code, 1)
        self.assertEqual(f.read_text(), 'newer')

    def test_a_prefix_mirror_backup_made_before_still_restores(self):
        e, pfx = self.prefix_game()
        e['display_name'] = 'No Such Game'
        s = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/slot.sav', 'v1')
        reg = {'pq': e}
        self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'pq', registry=reg)
        s.write_text('v2')
        code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'pq', registry=reg)
        self.assertEqual(code, 0, out)
        self.assertEqual(s.read_text(), 'v1')

    @linux_only                 # a native Linux game: XDG folders on a POSIX home
    def test_native_game_backup_restore_and_auto(self):
        base = self.home / 'Games' / 'nq'
        base.mkdir(parents=True)
        reg = {'nq': {'slug': 'nq', 'display_name': 'Native Quest', 'platform': 'linux',
                      'install_dir': str(base)}}
        f = put(self.home / '.local/share/NativeQuest/slot1.sav', 'one')
        with mock.patch.object(entry, 'load_config', lambda: {'auto_save_backup': True}):
            code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'nq', '--auto',
                                     registry=reg)
            self.assertEqual(code, 0, out)
            self.assertTrue(savedata.latest_save_backup('nq').name.endswith(savedata.AUTO))
            code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'nq', '--auto',
                                     registry=reg)
            self.assertIn('unchanged', out)
        f.write_text('two')
        code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'nq', registry=reg)
        self.assertEqual(code, 0, out)
        self.assertEqual(f.read_text(), 'one')

    def test_an_unknown_native_game_says_so_and_changes_nothing(self):
        reg = {'nq': {'slug': 'nq', 'display_name': 'Nobody Knows', 'platform': 'linux',
                      'install_dir': str(self.home)}}
        code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'nq', registry=reg)
        self.assertEqual(code, 1)
        self.assertIn(savedata.NO_SAVE_PATHS, out)
        code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'nq', registry=reg)
        self.assertEqual(code, 1)

    @linux_features                 # Steam's compatdata: Linux only
    def test_a_steam_id_backs_up_and_restores(self):
        root, pfx = self.steam()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        with mock.patch.object(savedata, 'STEAM_ROOT', root):
            code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'steam-5001')
            self.assertEqual(code, 0, out)
            f.write_text('newer')
            code, out = self.run_cmd(entry._cmd_restore_saves, '--restore-saves', 'steam-5001')
        self.assertEqual(code, 0, out)
        self.assertEqual(f.read_text(), 'old')
        self.assertTrue((self.t / 'saves' / 'steam-5001').is_dir())

    def test_a_steam_id_that_is_not_installed_is_refused(self):
        code, out = self.run_cmd(entry._cmd_backup_saves, '--backup-saves', 'steam-4242')
        self.assertEqual(code, 1)


@linux_only                     # POSIX paths, XDG folders, a real home
class Uninstall(Fixture):
    def test_state_for_a_prefix_game_and_a_native_game(self):
        from nexus.cli import uninstall
        e, pfx = self.prefix_game()
        self.assertEqual(uninstall.saves_state(e, pfx.parent)[0], 'none')
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat')
        with mock.patch.object(saves, '_read_index', lambda *a, **k: IDX):   # the cached one
            state, hits = uninstall.saves_state(e, pfx.parent)
        self.assertEqual((state, [Path(h) for h in hits]), ('found', [f]))
        base = self.home / 'Games' / 'nq'
        base.mkdir(parents=True)
        n = {'slug': 'nq', 'display_name': 'Native Quest', 'platform': 'linux',
             'install_dir': str(base)}
        with mock.patch.object(saves, '_read_index', lambda *a, **k: IDX):
            self.assertEqual(uninstall.saves_state(n, base)[0], 'none')
            put(self.home / '.local/share/NativeQuest/a.sav')
            self.assertEqual(uninstall.saves_state(n, base)[0], 'found')
            n['display_name'] = 'Nobody Knows'
            self.assertEqual(uninstall.saves_state(n, base)[0], 'unknown')


class Union(Fixture):
    def test_an_index_hit_never_hides_what_the_scan_finds(self):
        e, pfx = self.prefix_game()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'pd')
        b = put(pfx / 'drive_c/users/steamuser/AppData/LocalLow/Studio/PQ/s.json', 'low')
        c = put(pfx / 'drive_c/users/Public/Documents/PQ/p.sav', 'public')
        d = put(pfx / 'drive_c/users/steamuser/AppData/Roaming/PrefixQuest/profile.sav', 'both')
        src = savedata.save_source(e)
        files = savedata.source_files(src)
        self.assertEqual(sorted(files), sorted([a, b, c, d]))       # each file once
        dest, n, failed = savedata.backup_source('pq', src)
        self.assertEqual((n, failed), (4, []))
        rels = {v['rel'][0] for v in json.loads((dest / 'files.json').read_text()).values()}
        self.assertLessEqual({'<home>', '<winPublic>'}, rels)
        for f in (a, b, c, d):
            f.unlink()
        # moved to another folder: restored through the placeholders
        new = self.t / 'Elsewhere'
        new.mkdir()
        (self.t / 'Games' / 'pq').rename(new / 'pq')
        moved = {**e, 'wine_prefix': str(new / 'pq' / 'pfx'),
                 'exe': e['exe'].replace(str(self.t / 'Games'), str(new))}
        s2 = savedata.save_source(moved)
        self.assertEqual(savedata.restore_manifest_saves('pq', s2.folders, s2.base), (4, []))
        self.assertEqual((new / 'pq/pfx/drive_c/users/steamuser/AppData/LocalLow/Studio/PQ/s.json')
                         .read_text(), 'low')
        self.assertEqual((new / 'pq/pfx/drive_c/users/Public/Documents/PQ/p.sav').read_text(),
                         'public')


class NoNetwork(Fixture):
    def setUp(self):
        super().setUp()
        mock.patch.stopall()          # the fixture's load_index patch: this one fetches nothing
        self.addCleanup(mock.patch.stopall)
        for p in (mock.patch.object(savedata, 'SAVES_DIR', self.t / 'saves'),
                  mock.patch.dict(os.environ, {'HOME': str(self.home)}),
                  mock.patch.object(saves, 'load_index',
                                    side_effect=AssertionError("fetched the index")),
                  mock.patch.object(saves, '_fetch', side_effect=AssertionError("fetched"))):
            p.start()

    def test_a_linux_games_saves_state_uses_the_cached_index_only(self):
        from nexus.cli import uninstall
        e, pfx = self.prefix_game()
        f = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat')
        with mock.patch.object(saves, '_read_index', lambda *a, **k: IDX):
            self.assertEqual(uninstall.saves_state(e, pfx.parent)[1], [f])
        scan = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/s.sav')
        with mock.patch.object(saves, '_read_index', lambda *a, **k: None):   # nothing cached
            self.assertEqual(uninstall.saves_state(e, pfx.parent)[1], [scan])


class OldIndex(unittest.TestCase):
    def test_a_cached_v1_index_still_serves_windows_offline(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'index.json'
            p.write_text(json.dumps({'version': 1, 'games': {'G': [['<winAppData>/g', []]]},
                                     'steam': {}, 'titles': {}}))
            with mock.patch.object(saves, 'INDEX_PATH', p), \
                    mock.patch.object(saves, '_fetch', side_effect=saves.net.NetError('offline')):
                idx = saves.load_index()
            self.assertIn('G', idx['games'])


class Restore(Fixture):
    def test_a_manifest_backup_restores_without_the_index_and_keeps_the_scan_first(self):
        e, pfx = self.prefix_game()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        savedata.backup_source('pq', savedata.save_source(e))
        a.write_text('newer')
        extra = put(pfx / 'drive_c/users/steamuser/Documents/My Games/X/s.sav', 'scanned')
        reg = {'pq': e}
        with mock.patch.object(saves, 'load_index', lambda *a, **k: None):
            code, out = Cli.run_cmd(self, entry._cmd_restore_saves, '--restore-saves', 'pq',
                                    registry=reg)
        self.assertEqual(code, 0, out)
        self.assertEqual(a.read_text(), 'old')
        kept = [d for d in (self.t / 'saves' / 'pq').iterdir()
                if d.name.endswith(savedata.PRE_RESTORE)]
        self.assertEqual(sorted(f.read_text() for d in kept for f in d.rglob('*')
                                if f.is_file() and f.name != 'files.json'),
                         ['newer', 'scanned'])          # the scan's copy, and the guard's for the rest

    def test_no_unprotected_overwrite(self):
        e, pfx = self.prefix_game()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        savedata.backup_source('pq', savedata.save_source(e))
        a.write_text('newer')
        src = savedata.save_source(e)
        self.assertEqual(savedata.restore_manifest_saves('pq', src.folders, src.base, kept=set()),
                         (1, []))
        self.assertEqual(a.read_text(), 'old')
        extra = [d for d in (self.t / 'saves' / 'pq').iterdir()
                 if d.name.endswith(savedata.PRE_RESTORE)]
        self.assertEqual([f.read_text() for d in extra for f in d.rglob('*')
                          if f.is_file() and f.name != 'files.json'], ['newer'])

    def test_an_overwrite_that_cannot_be_kept_is_refused(self):
        e, pfx = self.prefix_game()
        a = put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat', 'old')
        savedata.backup_source('pq', savedata.save_source(e))
        a.write_text('newer')
        src = savedata.save_source(e)
        real = savedata.shutil.copy2

        def boom(s_, d_, *a_, **k):
            if savedata.PRE_RESTORE in str(d_):
                raise OSError('full')
            return real(s_, d_, *a_, **k)
        with mock.patch.object(savedata.shutil, 'copy2', boom):
            n, failed = savedata.restore_manifest_saves('pq', src.folders, src.base, kept=set())
        self.assertEqual((n, len(failed)), (0, 1))
        self.assertEqual(a.read_text(), 'newer')


class OneSystem(Fixture):
    def test_a_windows_game_with_only_linux_paths_is_unknown(self):
        e = {'slug': 'x', 'display_name': 'Anyway Linux', 'platform': 'windows', 'exe': 'C:\\x.exe'}
        idx = saves.build_index(['Anyway Linux:', '  files:', '    "<xdgData>/anyway":',
                                 '      tags:', '        - save', '      when:',
                                 '        - os: linux'])
        src = savedata.save_source(e, index=idx)
        self.assertIsNone(src.kind)
        self.assertIn(savedata.NO_SAVE_PATHS, src.why)

    def test_only_ascii_digits_make_a_steam_id(self):
        self.assertIsNone(entry._saves_source('steam-\u0661\u0662'))


class LinuxUninstallWording(Fixture):
    def test_a_prefix_game_in_the_index_is_asked_as_before(self):
        from nexus.cli import uninstall
        e, pfx = self.prefix_game()
        put(pfx / 'drive_c/ProgramData/PrefixQuest/save.dat')
        prompts = []

        def ask(prompt=''):
            prompts.append(prompt)
            return 'n'
        out = io.StringIO()
        with mock.patch.object(uninstall, 'registry_get', lambda s: e), \
                mock.patch.object(uninstall, 'game_processes', lambda e_: []), \
                mock.patch.object(uninstall, 'game_has_steam_shortcut', lambda s: False), \
                mock.patch.object(uninstall, '_owned_game_dir', lambda *a: pfx.parent), \
                mock.patch.object(saves, '_read_index', lambda *a, **k: IDX), \
                mock.patch('builtins.input', ask), contextlib.redirect_stdout(out):
            uninstall.cmd_uninstall(self.t / 'Games', 'pq')
        self.assertIn("Found what looks like save data", out.getvalue())
        self.assertTrue(prompts[0].strip().startswith("Back it up before removing?"), prompts)


class AfterSession(unittest.TestCase):
    def test_a_native_game_gets_the_automatic_backup_too(self):
        from nexus.cli import sunshine
        spawned = []
        with mock.patch.object(sunshine, 'load_config', lambda: {'auto_save_backup': True}), \
                mock.patch('nexus.platform.spawn_detached', lambda cmd, **kw: spawned.append(cmd)):
            sunshine.backup_saves_after('g', {'slug': 'g', 'platform': 'linux'}, True)
        self.assertEqual(spawned[0][-3:], ['--backup-saves', 'g', '--auto'])


if __name__ == '__main__':
    unittest.main()
