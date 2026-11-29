"""Tests for nexus/steamlib.py against a fake Steam/Heroic layout."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import steamlib  # noqa: E402

try:
    import vdf
except ImportError:
    vdf = None


def acf(appid, name, flags=4, size=1000, last=0, installdir=None):
    return vdf.dumps({'AppState': {
        'appid': str(appid), 'name': name, 'StateFlags': str(flags),
        'installdir': installdir or name, 'SizeOnDisk': str(size),
        'LastPlayed': str(last), 'LastUpdated': '1700000000'}}, pretty=True)


@unittest.skipIf(vdf is None, "python-vdf not installed")
class Counts(unittest.TestCase):
    def test_library_count_skips_tools_and_partial(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'Steam'
            lib2 = Path(d) / 'lib2'
            for lib in (root, lib2):
                (lib / 'steamapps').mkdir(parents=True)
            (root / 'steamapps' / 'libraryfolders.vdf').write_text(vdf.dumps(
                {'libraryfolders': {'0': {'path': str(root)}, '1': {'path': str(lib2)}}}))
            (root / 'steamapps' / 'appmanifest_10.acf').write_text(acf(10, 'Game A'))
            (root / 'steamapps' / 'appmanifest_11.acf').write_text(acf(11, 'Game B'))
            (root / 'steamapps' / 'appmanifest_12.acf').write_text(acf(12, 'Half', flags=2))
            (root / 'steamapps' / 'appmanifest_228980.acf').write_text(acf(228980, 'Redist'))
            (lib2 / 'steamapps' / 'appmanifest_20.acf').write_text(acf(20, 'Game C'))
            self.assertEqual({str(lib): steamlib.library_count(lib)
                              for lib in steamlib.library_folders(root)},
                             {str(root): 2, str(lib2): 1})


@unittest.skipIf(vdf is None, "python-vdf not installed")
class PlayStatsCache(unittest.TestCase):
    def test_parsed_once_until_the_file_changes(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'Steam'
            cfg = root / 'userdata' / '1' / 'config'
            cfg.mkdir(parents=True)
            lc = cfg / 'localconfig.vdf'

            def write(minutes):
                lc.write_text(vdf.dumps({'UserLocalConfigStore': {'Software': {'Valve': {
                    'Steam': {'apps': {'10': {'Playtime': str(minutes)}}}}}}}))
            write(5)
            cache = Path(d) / 'cache.json'
            calls = []
            real = steamlib._parse_play_stats
            with mock.patch.object(steamlib, '_parse_play_stats',
                                   lambda files: calls.append(1) or real(files)):
                self.assertEqual(steamlib.play_stats(root, cache)[10]['minutes'], 5)
                self.assertEqual(steamlib.play_stats(root, cache)[10]['minutes'], 5)
                self.assertEqual(len(calls), 1)                 # the second came from disk
                write(12345)                                    # Steam rewrote it
                self.assertEqual(steamlib.play_stats(root, cache)[10]['minutes'], 12345)
                self.assertEqual(len(calls), 2)


class OwnedEntry(unittest.TestCase):
    def test_local_play_time_fills_what_game_db_lacks(self):
        root = Path('/nonexistent-steam')
        stats = {20: {'last': 1_700_000_000, 'minutes': 7200}}
        # Private game details: Game-db says nothing, Steam still has the hours.
        g = steamlib.steam_owned_entry(root, {'appid': 20, 'title': 'PoE 2'}, stats)
        self.assertEqual(g['playtime_minutes'], 7200)
        self.assertTrue(g['last_played'])
        # The larger of the two wins either way; no stats keeps Game-db's.
        item = {'appid': 20, 'title': 'PoE 2', 'playtimeMinutes': 9000}
        self.assertEqual(steamlib.steam_owned_entry(root, item, stats)['playtime_minutes'], 9000)
        self.assertEqual(steamlib.steam_owned_entry(root, item)['playtime_minutes'], 9000)
        self.assertEqual(steamlib.steam_owned_entry(root, {'appid': 30})['playtime_minutes'], 0)


@unittest.skipIf(vdf is None, "python-vdf not installed")
class SteamScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from unittest import mock                 # never the real play-stats cache
        p = mock.patch.object(steamlib, '_play_cache',
                              lambda: Path(self.tmp.name) / 'playstats.json')
        p.start()
        self.addCleanup(p.stop)
        root = self.root = Path(self.tmp.name) / 'Steam'
        lib2 = self.lib2 = Path(self.tmp.name) / 'SteamLibrary'
        for d in (root / 'steamapps', lib2 / 'steamapps'):
            d.mkdir(parents=True)
        (root / 'steamapps' / 'libraryfolders.vdf').write_text(vdf.dumps({'libraryfolders': {
            '0': {'path': str(root), 'apps': {}}, '1': {'path': str(lib2), 'apps': {}},
            '2': {'path': '/does/not/exist'}}}, pretty=True))
        (root / 'steamapps' / 'appmanifest_1493710.acf').write_text(acf(1493710, 'Proton Experimental'))
        (root / 'steamapps' / 'appmanifest_1628350.acf').write_text(
            acf(1628350, 'Steam Linux Runtime 3.0 (sniper)'))
        (lib2 / 'steamapps' / 'appmanifest_100.acf').write_text(
            acf(100, 'Game A', size=5_000, last=1_700_000_100))
        (lib2 / 'steamapps' / 'appmanifest_200.acf').write_text(acf(200, 'Game B', flags=6))
        (lib2 / 'steamapps' / 'appmanifest_300.acf').write_text(acf(300, 'Downloading', flags=1026))
        cfg = root / 'userdata' / '42' / 'config'
        cfg.mkdir(parents=True)
        (cfg / 'localconfig.vdf').write_text(vdf.dumps({'UserLocalConfigStore': {'Software': {
            'Valve': {'Steam': {'apps': {
                '100': {'LastPlayed': '1700000000', 'Playtime': '90'},
                '200': {'LastPlayed': '1700000500'}}}}}}}, pretty=True))
        art = root / 'appcache' / 'librarycache' / '100' / 'abc123'
        art.mkdir(parents=True)
        for f in ('library_capsule.jpg', 'library_hero.jpg', 'logo.png'):
            (art / f).write_bytes(b'x')

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_filters_tools_and_merges_stats(self):
        games = {g['appid']: g for g in steamlib.scan(self.root, {'100': 'GE-Proton10-1'})}
        self.assertEqual(set(games), {100, 200})          # tools + not-installed dropped
        a, b = games[100], games[200]
        self.assertEqual(a['playtime_minutes'], 90)
        self.assertTrue(a['last_played'].startswith('2023-11-14'))   # acf wins (later)
        self.assertEqual(a['proton'], 'GE-Proton10-1')
        self.assertTrue(a['cover'].endswith('library_capsule.jpg'))
        self.assertTrue(a['hero'].endswith('library_hero.jpg'))
        self.assertIsNone(a['cover_url'])
        self.assertTrue(b['update_pending'])
        self.assertIn('library_600x900', b['cover_url'])  # no local art -> CDN fallback
        self.assertEqual(a['launcher'], 'steam://rungameid/100')
        # Wide/logo art falls back to the CDN, and every game has an install date.
        self.assertIn('header.jpg', b['wide_url'])
        self.assertIn('logo.png', b['logo_url'])
        self.assertTrue(a['installed_at'] and b['installed_at'])

    def test_downloads_reads_only_manifests(self):
        heroic = Path(self.tmp.name) / 'heroic'
        (heroic / 'store').mkdir(parents=True)
        (heroic / 'store' / 'download-manager.json').write_text(json.dumps(
            {'queue': [{'params': {'appName': 'Epic1'}}]}))
        d = steamlib.downloads(self.root, heroic)
        self.assertEqual(d['steam'], {300: {'done': 0, 'total': 0, 'paused': False}})
        self.assertIn(100, d['steam_installed'])
        self.assertIn(200, d['steam_installed'])
        self.assertEqual(d['heroic'], ['Epic1'])
        self.assertEqual(steamlib.downloads(self.root)['heroic'], [])

    def test_birth_time(self):
        t = steamlib.birth_time(self.root)
        self.assertTrue(t is None or t > 0)              # fs-dependent, never raises
        self.assertIsNone(steamlib.birth_time(self.root / 'nope'))

    def test_library_folders_skips_missing(self):
        self.assertEqual(steamlib.library_folders(self.root), [self.root, self.lib2])


# libraryfolders.vdf as Steam writes it on Windows: tabs, backslashes escaped.
WIN_LIBRARYFOLDERS = r'''"libraryfolders"
{
	"0"
	{
		"path"		"C:\\Program Files (x86)\\Steam"
		"label"		""
		"contentid"		"1111111111111111111"
		"apps"
		{
			"228980"		"1000"
		}
	}
	"1"
	{
		"path"		"D:\\SteamLibrary"
		"label"		""
		"apps"
		{
			"400"		"7200000000"
		}
	}
}
'''


@unittest.skipIf(vdf is None, "python-vdf not installed")
class SteamScanWindowsShaped(unittest.TestCase):
    """A Windows Steam layout (synthetic ids and paths): the drive-letter
    paths in libraryfolders.vdf map onto temp dirs, the rest of the files
    are the same as on Linux."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(steamlib, '_play_cache',
                              lambda: Path(self.tmp.name) / 'playstats.json')
        p.start()
        self.addCleanup(p.stop)
        root = self.root = Path(self.tmp.name) / 'Program Files (x86)' / 'Steam'
        lib = self.lib = Path(self.tmp.name) / 'D' / 'SteamLibrary'
        for d in (root / 'steamapps', lib / 'steamapps' / 'common' / 'Synthetic Game'):
            d.mkdir(parents=True)
        drives = {'C:\\Program Files (x86)\\Steam': root, 'D:\\SteamLibrary': lib}
        p = mock.patch.object(steamlib, 'Path', lambda s: drives.get(s) or Path(s))
        p.start()
        self.addCleanup(p.stop)
        (root / 'steamapps' / 'libraryfolders.vdf').write_text(WIN_LIBRARYFOLDERS)
        (root / 'steamapps' / 'appmanifest_228980.acf').write_text(
            acf(228980, 'Steamworks Common Redistributables'))
        (lib / 'steamapps' / 'appmanifest_400.acf').write_text(
            acf(400, 'Synthetic Game', size=7_200_000_000))
        cfg = root / 'userdata' / '12345' / 'config'
        cfg.mkdir(parents=True)
        (cfg / 'localconfig.vdf').write_text(vdf.dumps({'UserLocalConfigStore': {'Software': {
            'valve': {'Steam': {'Apps': {'400': {'LastPlayed': '1700000000',
                                                 'Playtime': '42'}}}}}}}, pretty=True))
        art = root / 'appcache' / 'librarycache'
        (art / '400' / 'f00d').mkdir(parents=True)
        (art / '400' / 'f00d' / 'library_600x900.jpg').write_bytes(b'x')
        (art / '400_logo.png').write_bytes(b'x')

    def tearDown(self):
        self.tmp.cleanup()

    def test_escaped_paths_unescape(self):
        data = steamlib._load_vdf(self.root / 'steamapps' / 'libraryfolders.vdf')
        self.assertEqual(data['libraryfolders']['1']['path'], 'D:\\SteamLibrary')
        self.assertEqual(data['libraryfolders']['0']['path'],
                         'C:\\Program Files (x86)\\Steam')

    def test_library_folders(self):
        self.assertEqual(steamlib.library_folders(self.root), [self.root, self.lib])

    def test_scan(self):
        games = steamlib.scan(self.root)
        self.assertEqual([g['appid'] for g in games], [400])   # redistributables dropped
        g = games[0]
        self.assertEqual(g['display_name'], 'Synthetic Game')
        self.assertEqual(g['library'], str(self.lib))
        self.assertEqual(g['install_dir'], str(self.lib / 'steamapps' / 'common' / 'Synthetic Game'))
        self.assertEqual(g['disk_bytes'], 7_200_000_000)
        self.assertEqual(g['playtime_minutes'], 42)
        self.assertTrue(g['last_played'].startswith('2023-11-1'))
        self.assertTrue(g['cover'].endswith('library_600x900.jpg'))
        self.assertTrue(g['logo'].endswith('400_logo.png'))
        self.assertEqual(g['install_url'], 'steam://install/400')
        self.assertEqual(steamlib.manifest_appids(self.root), {228980, 400})


class ArtLookup(unittest.TestCase):
    def test_one_listing_of_the_cache_finds_both_layouts(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cache = root / 'appcache' / 'librarycache'
            (cache / '10' / 'aa' / 'bb').mkdir(parents=True)
            (cache / '10' / 'aa' / 'library_capsule.jpg').write_bytes(b'x')
            (cache / '10' / 'aa' / 'bb' / 'library_hero.jpg').write_bytes(b'x')
            (cache / '20_library_600x900.jpg').write_bytes(b'x')
            (cache / '20_header.jpg').write_bytes(b'x')
            (cache / '30').write_bytes(b'')            # a file named like an appid
            steamlib._ART_INDEX.clear()
            with mock.patch.object(steamlib, '_files_under',
                                   wraps=steamlib._files_under) as walk:
                a10, a20, a30, a99 = (steamlib.art(root, a) for a in (10, 20, 30, 99))
            # Only 10 has a folder (walked with its two subfolders); no stat
            # or listing for the rest.
            self.assertEqual({Path(c.args[0]).relative_to(cache).parts[0]
                              for c in walk.call_args_list}, {'10'})
            self.assertTrue(a10['cover'].endswith('library_capsule.jpg'))
            self.assertTrue(a10['hero'].endswith('library_hero.jpg'))
            self.assertTrue(a20['cover'].endswith('20_library_600x900.jpg'))
            self.assertTrue(a20['header'].endswith('20_header.jpg'))
            self.assertEqual((a30, a99), ({}, {}))
            # A game whose art arrives later is found: the folder's mtime moved.
            (cache / '99' / 'cc').mkdir(parents=True)
            (cache / '99' / 'cc' / 'logo.png').write_bytes(b'x')
            st = cache.stat()
            os.utime(cache, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            self.assertTrue(steamlib.art(root, 99)['logo'].endswith('logo.png'))


class HeroicStore(unittest.TestCase):
    def test_installed_store_games(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            (cfg / 'store_cache').mkdir()
            (cfg / 'store').mkdir()
            (cfg / 'store_cache' / 'legendary_library.json').write_text(json.dumps({'library': [
                {'app_name': 'Snowdrop', 'title': 'Jackbox 4', 'is_installed': True,
                 'art_square': 'https://x/tall.jpg',
                 'install': {'install_path': '/g/j', 'install_size': '1003.83 MiB'}},
                {'app_name': 'Other', 'title': 'Not installed', 'is_installed': False}]}))
            (cfg / 'store_cache' / 'gog_library.json').write_text(json.dumps({'games': [
                {'app_name': 'gog-redist_x', 'is_installed': True, 'install': {}}]}))
            (cfg / 'store' / 'timestamp.json').write_text(json.dumps(
                {'Snowdrop': {'lastPlayed': '2026-08-19T19:17:58.804Z', 'totalPlayed': 73}}))
            games = steamlib.heroic_store_games(cfg)
            self.assertEqual([g['app_name'] for g in games], ['Snowdrop'])
            g = games[0]
            self.assertEqual(g['playtime_minutes'], 73)
            self.assertEqual(g['launcher'], 'heroic://launch/legendary/Snowdrop')
            self.assertEqual(g['cover_url'], 'https://x/tall.jpg')
            self.assertIsNotNone(g['last_played'])


    def test_gog_install_state_comes_from_gog_store(self):
        # Heroic never sets is_installed for GOG in gog_library.json; the
        # install lives in gog_store/installed.json (seen with 1207658747).
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            (cfg / 'store_cache').mkdir()
            (cfg / 'gog_store').mkdir()
            (cfg / 'store_cache' / 'gog_library.json').write_text(json.dumps({'games': [
                {'app_name': '1207658747', 'title': 'Sands of Time', 'is_installed': False,
                 'install': {'is_dlc': False}},
                {'app_name': '1207659091', 'title': 'Two Thrones', 'is_installed': False,
                 'install': {'is_dlc': False}}]}))
            (cfg / 'gog_store' / 'installed.json').write_text(json.dumps({'installed': [
                {'appName': '1207658747', 'install_path': '/g/pop', 'install_size': '1.23 GiB',
                 'platform': 'windows', 'version': '181 GOG v2'}]}))
            self.assertEqual([g['app_name'] for g in steamlib.heroic_store_games(cfg)],
                             ['1207658747'])
            rows = {g['app_name']: g for g in steamlib.heroic_store_games(cfg, owned=True)}
            pop = rows['1207658747']
            self.assertTrue(pop['installed'])
            self.assertEqual(pop['install_dir'], '/g/pop')
            self.assertEqual(pop['install_size'], '1.23 GiB')
            self.assertFalse(rows['1207659091']['installed'])

    def test_installed_file_wins_over_a_stale_cache_flag(self):
        # Uninstalled in Heroic, cache still says installed: the installed
        # file is the truth when it can be read.
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            (cfg / 'store_cache').mkdir()
            leg = cfg / 'legendaryConfig' / 'legendary'
            leg.mkdir(parents=True)
            (cfg / 'store_cache' / 'legendary_library.json').write_text(json.dumps({'library': [
                {'app_name': 'Gone', 'title': 'Gone', 'is_installed': True,
                 'install': {'install_path': '/g/gone'}},
                {'app_name': 'Here', 'title': 'Here', 'is_installed': False, 'install': {}}]}))
            (leg / 'installed.json').write_text(json.dumps(
                {'Here': {'app_name': 'Here', 'install_path': '/g/here'}}))
            games = steamlib.heroic_store_games(cfg)
            self.assertEqual([(g['app_name'], g['install_dir']) for g in games],
                             [('Here', '/g/here')])

if __name__ == '__main__':
    unittest.main()
