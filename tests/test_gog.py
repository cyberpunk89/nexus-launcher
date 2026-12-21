"""GOG without Heroic (w-201): sign-in by pasted code, the owned list from
GOG's API (faked here: no network), installed games from the registry
(a fake reader), and the merge with Heroic's GOG rows. Every id, code and
token here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import io
import json
import logging
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from nexus import net, paths, platform
from nexus.sources import gog
from tests.oskind import is_private, linux_only

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'sources' / 'gog'
CODE = 'fakeCODE-1234_abcd'
REDIRECT_URL = f'https://embed.gog.com/on_login_success?origin=client&code={CODE}'
FRESH = {'access_token': 'fake-access-NEW-1111', 'refresh_token': 'fake-refresh-NEW-1111',
         'expires_in': 3600, 'user_id': '4800000000000001', 'token_type': 'bearer'}


def fixture(name):
    return (FIXTURES / name).read_bytes()


class FakeGet:
    """net.get's stand-in: answers by URL path, remembers every call."""

    def __init__(self, routes=None, fail=None):
        self.routes = routes or {}
        self.fail = fail                  # (path, status): that path raises NetError
        self.calls = []

    def __call__(self, url, timeout=20, headers=None, limit=32 << 20, secret=False):
        self.calls.append((url, dict(headers or {})))
        parts = urlsplit(url)
        q = parse_qs(parts.query)
        if self.fail and parts.path == self.fail[0]:
            # net.get's own message carries the URL, code and secrets included.
            raise net.NetError(f"{url}: HTTP Error {self.fail[1]}", self.fail[1])
        key = parts.path + ('?page=' + q['page'][0] if 'page' in q else '')
        if key not in self.routes:
            raise AssertionError(f"unexpected request {parts.path}")
        body = self.routes[key]
        return body if isinstance(body, bytes) else json.dumps(body).encode()


class Home(unittest.TestCase):
    """Each test gets its own config and cache folders."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix='nexus-gog-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, sub in (('CONFIG_DIR', 'config'), ('CACHE_DIR', 'cache')):
            p = mock.patch.object(paths, name, tmp / sub)
            p.start()
            self.addCleanup(p.stop)
        self.tmp = tmp

    def store(self, token):
        path = gog.token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(token), encoding='utf-8')


class Auth(Home):
    def test_code_or_redirect_url_is_accepted(self):
        self.assertEqual(gog.parse_code(CODE), CODE)
        self.assertEqual(gog.parse_code(f'  {REDIRECT_URL}\n'), CODE)
        self.assertIsNone(gog.parse_code(''))
        url = urlsplit(gog.auth_url())
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'auth.gog.com', '/auth'))
        q = parse_qs(url.query)
        self.assertEqual(q['client_id'], [gog.CLIENT_ID])
        self.assertEqual(q['redirect_uri'], [gog.REDIRECT])
        self.assertEqual(q['response_type'], ['code'])

    def test_tokens_stored_0600(self):
        get = FakeGet({'/token': FRESH})
        with mock.patch.object(time, 'time', return_value=5000.0):
            gog.sign_in(REDIRECT_URL, get=get)
        q = parse_qs(urlsplit(get.calls[0][0]).query)
        self.assertEqual(q['grant_type'], ['authorization_code'])
        self.assertEqual(q['code'], [CODE])
        saved = json.loads(gog.token_path().read_text(encoding='utf-8'))
        self.assertEqual(saved, {'access_token': 'fake-access-NEW-1111',
                                 'refresh_token': 'fake-refresh-NEW-1111',
                                 'expires_at': 8600.0, 'user_id': '4800000000000001'})
        self.assertTrue(is_private(gog.token_path()))
        self.assertTrue(gog.status()['signed_in'])

    def test_expired_token_refreshes(self):
        self.store(json.loads(fixture('token_expired.json')))
        get = FakeGet({'/token': FRESH})
        with mock.patch.object(time, 'time', return_value=5000.0):
            self.assertEqual(gog._access(get), 'fake-access-NEW-1111')
        q = parse_qs(urlsplit(get.calls[0][0]).query)
        self.assertEqual(q['grant_type'], ['refresh_token'])
        self.assertEqual(q['refresh_token'], ['fake-refresh-OLD-0000'])
        self.assertEqual(json.loads(gog.token_path().read_text())['refresh_token'],
                         'fake-refresh-NEW-1111')
        get = FakeGet()                            # fresh now: no request
        with mock.patch.object(time, 'time', return_value=5000.0):
            self.assertEqual(gog._access(get), 'fake-access-NEW-1111')
        self.assertEqual(get.calls, [])

    def test_sign_out_deletes_tokens_and_cache(self):
        self.store(json.loads(fixture('token_expired.json')))
        net.write_private(gog.owned_path(), {'synced_at': 1, 'games': [], 'error': None})
        gog.sign_out()
        self.assertFalse(gog.token_path().exists())
        self.assertFalse(gog.owned_path().exists())
        self.assertFalse(gog.status()['signed_in'])
        gog.sign_out()                             # twice is fine

    def test_errors_never_carry_code_or_token(self):
        logs = io.StringIO()
        handler = logging.StreamHandler(logs)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, old)
        self.addCleanup(root.removeHandler, handler)
        with self.assertRaises(gog.GogError) as cm:
            gog.sign_in(CODE, get=FakeGet(fail=('/token', 400)))
        self.assertEqual(str(cm.exception), "GOG sign-in failed (HTTP 400)")
        self.assertIsNone(cm.exception.__cause__)
        self.assertTrue(cm.exception.__suppress_context__)    # raised `from None`
        self.store(json.loads(fixture('token_expired.json')))
        with self.assertRaises(gog.GogError) as cm:
            gog._access(FakeGet(fail=('/token', 401)))
        for text in (str(cm.exception), logs.getvalue()):
            for secret in (CODE, 'fake-refresh-OLD-0000', 'fake-access-OLD-0000',
                           gog.CLIENT_SECRET):
                self.assertNotIn(secret, text)

    def test_new_account_drops_the_old_owned_list(self):
        old = json.loads(fixture('token_expired.json'))
        for stored, kept in ((dict(old, user_id='4800000000000009'), False),   # another account
                             (None, False),                                     # none stored
                             (old, True)):                                      # the same one
            with self.subTest(stored=bool(stored), kept=kept):
                gog.token_path().unlink(missing_ok=True)
                if stored:
                    self.store(stored)
                net.write_private(gog.owned_path(), {'synced_at': 1, 'error': None,
                                                     'games': [{'id': '1', 'title': 'A'}]})
                gog.sign_in(CODE, get=FakeGet({'/token': FRESH}))
                self.assertEqual(gog.owned_path().exists(), kept)

    def test_unsavable_token_is_a_clean_error(self):
        with mock.patch.object(net, 'write_private', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(gog.GogError) as cm:
                gog.sign_in(CODE, get=FakeGet({'/token': FRESH}))
            self.assertEqual(str(cm.exception), "Couldn't save the GOG sign-in")
            self.store(json.loads(fixture('token_expired.json')))
            with self.assertRaises(gog.GogError):
                gog._access(FakeGet({'/token': FRESH}))

    def test_bad_paste_is_refused_without_network(self):
        get = FakeGet()
        for bad in ('', 'hello world', 'https://evil.example/?code=abc',
                    'https://embed.gog.com/on_login_success?origin=client'):
            with self.subTest(bad=bad), self.assertRaises(gog.GogError):
                gog.sign_in(bad, get=get)
        self.assertEqual(get.calls, [])
        self.assertFalse(gog.token_path().exists())


PRODUCTS = '/account/getFilteredProducts'


def signed_in(test):
    test.store({'access_token': 'fake-access-LIVE-2222', 'refresh_token': 'fake-refresh-LIVE-2222',
                'expires_at': time.time() + 3600, 'user_id': '4800000000000001'})


class Sync(Home):
    def test_pages_are_merged(self):
        signed_in(self)
        get = FakeGet({f'{PRODUCTS}?page=1': fixture('products_p1.json'),
                       f'{PRODUCTS}?page=2': fixture('products_p2.json')})
        out = gog.sync(get=get)
        self.assertEqual([g['id'] for g in out['games']], ['1000001', '1000002', '1000003'])
        self.assertEqual(out['games'][0], {'id': '1000001', 'title': 'Sample Lantern',
                                           'slug': 'sample_lantern',
                                           'url': 'https://www.gog.com/en/game/sample_lantern',
                                           'image': 'https://images-1.gog-statics.com/aaa111'})
        # An image off GOG's image hosts is dropped.
        self.assertIsNone(out['games'][2]['image'])
        self.assertIsNone(out['error'])
        for url, headers in get.calls:
            q = parse_qs(urlsplit(url).query)
            if urlsplit(url).path != '/user/data/games':      # the owned id list (w-245)
                self.assertEqual(q['mediaType'], ['1'])
            self.assertTrue(url.startswith('https://embed.gog.com/'))
            self.assertEqual(headers['Authorization'], 'Bearer fake-access-LIVE-2222')
        self.assertTrue(is_private(gog.owned_path()))
        self.assertEqual(json.loads(gog.owned_path().read_text()), out)

    def test_auth_failure_keeps_old_games(self):
        signed_in(self)
        gog.sync(get=FakeGet({f'{PRODUCTS}?page=1': fixture('products_p1.json'),
                              f'{PRODUCTS}?page=2': fixture('products_p2.json')}))
        out = gog.sync(get=FakeGet(fail=(PRODUCTS, 401)))
        self.assertEqual(len(out['games']), 3)
        self.assertEqual(out['error']['kind'], 'auth')
        self.assertNotIn('fake-access', json.dumps(out))
        h = gog.Gog(reader=lambda path: {}).health()
        self.assertFalse(h['ok'])
        self.assertEqual(h['message'], "Sign in to GOG again")
        out = gog.sync(get=FakeGet(fail=(PRODUCTS, 503)))
        self.assertEqual((len(out['games']), out['error']['kind']), (3, 'network'))

    def test_status_reads_no_network(self):
        self.assertEqual(gog.status(), {'signed_in': False, 'synced_at': None, 'count': 0,
                                        'error': None})
        signed_in(self)
        net.write_private(gog.owned_path(), {'synced_at': 1700000000.0, 'error': None,
                                             'games': [{'id': '1', 'title': 'A', 'slug': 'a',
                                                        'url': 'https://www.gog.com/en/game/a'}]})
        with mock.patch.object(net, 'get', side_effect=AssertionError('network')):
            self.assertEqual(gog.status(), {'signed_in': True, 'synced_at': 1700000000.0,
                                            'count': 1, 'error': None})


GAMES_KEY = r'SOFTWARE\WOW6432Node\GOG.com\Games'
GOG_KEY = r'SOFTWARE\WOW6432Node\GOG.com'


def reader(galaxy=True, games=True):
    """A fake platform.reg_subkeys over registry.json, its INSTALL pointing
    at the fixture install folder."""
    text = (FIXTURES / 'registry.json').read_text(encoding='utf-8')
    text = text.replace('INSTALL', str(FIXTURES / 'install').replace('\\', '\\\\'))
    reg = json.loads(text)
    if not galaxy:
        reg[GOG_KEY].pop('GalaxyClient')
    if not games:
        reg.pop(GAMES_KEY)
    return lambda path: reg.get(path, {})


def cache(games, token=True):
    net.write_private(gog.owned_path(), {'synced_at': 1.0, 'error': None, 'games': games})
    if token:
        net.write_private(gog.token_path(), {'access_token': 'fake-access-LIVE-2222',
                                             'refresh_token': 'fake-refresh-LIVE-2222',
                                             'expires_at': time.time() + 3600})


OWNED = [{'id': '1000001', 'title': 'Sample Lantern', 'slug': 'sample_lantern',
          'url': 'https://www.gog.com/en/game/sample_lantern',
          'image': 'https://images-1.gog-statics.com/aaa111'},
         {'id': '1000002', 'title': 'Quiet Harbour', 'slug': 'quiet_harbour',
          'url': 'https://www.gog.com/en/game/quiet_harbour'}]


class Rows(Home):
    def test_registry_and_info_give_installed_rows(self):
        src = gog.Gog(reader=reader())
        self.assertTrue(src.available())
        rows = {g['slug']: g for g in src.installed()}
        self.assertEqual(sorted(rows), ['gog-1000001', 'gog-1000004'])
        lantern = rows['gog-1000001']
        here = FIXTURES / 'install'
        self.assertEqual((lantern['source'], lantern['app_name'], lantern['display_name'],
                          lantern['store_name'], lantern['installed']),
                         ('gog', '1000001', 'Sample Lantern', 'Sample Lantern', True))
        # the primary play task from goggame-<id>.info, relative to the folder
        self.assertEqual(Path(lantern['exe']), here / 'bin' / 'Lantern.exe')
        self.assertEqual(lantern['launcher'], lantern['exe'])
        self.assertEqual(lantern['launch_args'], ['-windowed', 'two words'])
        self.assertEqual(Path(lantern['working_dir']), here / 'bin')
        self.assertEqual(Path(lantern['install_dir']), here)
        # no .info file: the registry's exe
        self.assertTrue(rows['gog-1000004']['exe'].endswith('relay.exe'))
        self.assertEqual(rows['gog-1000004']['launch_args'], [])
        self.assertEqual(src.health(), {'name': 'gog', 'label': 'GOG', 'ok': True,
                                        'games': 2, 'message': None})
        with mock.patch.object(platform, 'spawn_detached') as spawn:
            src.launch(lantern)
        spawn.assert_called_once_with([lantern['exe'], '-windowed', 'two words'],
                                      cwd=lantern['working_dir'])

    def test_info_paths_stay_in_the_game_folder(self):
        here = FIXTURES / 'install'
        self.assertEqual(Path(gog._under(str(here), 'bin\\Lantern.exe')), here / 'bin' / 'Lantern.exe')
        for bad in ('..\\..\\Windows\\evil.exe', 'bin/../../x.exe', '../x.exe'):
            with self.subTest(bad=bad):
                self.assertIsNone(gog._under(str(here), bad))

    def test_registry_read_once_per_instance(self):
        reads = []
        inner = reader()

        def counting(path):
            reads.append(path)
            return inner(path)
        cache(OWNED)
        src = gog.Gog(reader=counting)
        src.available()
        src.installed()
        src.owned()
        src.owned()
        self.assertEqual(sorted(reads), sorted([GAMES_KEY, GOG_KEY]))

    def test_key_whose_folder_is_gone_is_skipped(self):
        """w-236: a game removed without GOG's uninstaller leaves its key;
        no phantom installed row for it."""
        inner = reader()
        gone = str(FIXTURES / 'removed-game')

        def with_stale(path):
            keys = dict(inner(path))
            if path == GAMES_KEY:
                keys['1000005'] = {'gameID': '1000005', 'gameName': 'Gone', 'path': gone,
                                   'exe': gone + '\\gone.exe', 'dependsOn': ''}
            return keys
        src = gog.Gog(reader=with_stale)
        slugs = [g['slug'] for g in src.installed()]
        self.assertEqual(slugs, ['gog-1000001', 'gog-1000004'])
        self.assertEqual(src.count, 2)

    def test_folder_gone_only_on_a_reachable_drive(self):
        """w-236 review: an unplugged drive or a network share keeps its
        rows; only a folder missing from a drive that is there is gone. A
        UNC path is never probed (a dead share can stall)."""
        asked = []

        def isdir(path):
            asked.append(path)
            return path in {'C:\\', 'C:\\Games\\Here'}
        self.assertFalse(gog._folder_gone(r'C:\Games\Here', isdir=isdir))
        self.assertTrue(gog._folder_gone(r'C:\Games\Gone', isdir=isdir))
        self.assertFalse(gog._folder_gone(r'E:\Games\Away', isdir=isdir))   # drive unplugged
        self.assertNotIn(r'E:\Games\Away', asked)
        asked.clear()
        for unc in (r'\\nas\games\Lantern', '//nas/games/Lantern', r'\\?\UNC\nas\g\x'):
            self.assertFalse(gog._folder_gone(unc, isdir=isdir))
        self.assertEqual(asked, [])

    def test_keys_of_a_nexus_install(self):
        """w-236: which keys removing a Nexus store install may delete: the
        game's id (and its DLC) whose path is that folder, nothing else."""
        folder = r'D:\Games\sample-bento'
        keys = {'1000002': {'gameID': '1000002', 'path': folder + '\\', 'dependsOn': ''},
                '1000003': {'gameID': '1000003', 'path': 'd:/games/SAMPLE-BENTO', 'dependsOn': '1000002'},
                '1000007': {'gameID': '1000007', 'path': folder, 'dependsOn': ''},
                '1000008': {'gameID': '1000008', 'path': r'D:\Other', 'dependsOn': '1000002'}}
        got = gog.install_keys('1000002', folder, reader=lambda path: keys if path == GAMES_KEY
                               else {})
        self.assertEqual(got, [GAMES_KEY + '\\1000002', GAMES_KEY + '\\1000003'])
        # same id, another folder (GOG Galaxy's own copy): never touched
        self.assertEqual(gog.install_keys('1000002', r'D:\Games\elsewhere',
                                          reader=lambda path: keys), [])
        self.assertEqual(gog.install_keys('', folder, reader=lambda path: keys), [])

        def broken(path):
            raise OSError('no')
        self.assertEqual(gog.install_keys('1000002', folder, reader=broken), [])

    def test_dlc_entries_skipped(self):
        slugs = [g['slug'] for g in gog.Gog(reader=reader()).installed()]
        self.assertNotIn('gog-1000009', slugs)

    def test_owned_rows_from_cache(self):
        cache(OWNED)
        with mock.patch.object(net, 'get', side_effect=AssertionError('network')):
            rows = gog.Gog(reader=reader(games=False)).owned()
        self.assertEqual([g['slug'] for g in rows], ['gog-1000001', 'gog-1000002'])
        self.assertEqual({g['installed'] for g in rows}, {False})
        self.assertEqual(rows[1]['display_name'], 'Quiet Harbour')
        self.assertEqual(rows[1]['source'], 'gog')

    def test_owned_rows_carry_gog_box_art(self):
        cache(OWNED)
        rows = gog.Gog(reader=reader(games=False)).owned()
        base = 'https://images-1.gog-statics.com/aaa111'
        self.assertEqual(rows[0]['cover_url'], base + '_glx_vertical_cover.jpg')
        self.assertEqual(rows[0]['wide_url'], base + '_product_card_v2_mobile_slider_639.jpg')
        self.assertIsNone(rows[1]['cover_url'])  # cached before images were kept

    def test_install_url_galaxy_or_web(self):
        cache(OWNED)
        rows = gog.Gog(reader=reader(galaxy=True, games=False)).owned()
        self.assertEqual(rows[1]['install_url'], 'goggalaxy://openGameView/1000002')
        rows = gog.Gog(reader=reader(galaxy=False, games=False)).owned()
        self.assertEqual(rows[1]['install_url'], 'https://www.gog.com/en/game/quiet_harbour')

    def test_no_owned_rows_when_signed_out(self):
        # a sync that ended after Sign out may have written the list back
        cache(OWNED, token=False)
        self.assertEqual(gog.Gog(reader=reader(games=False)).owned(), [])

    def test_unavailable_when_signed_out_and_nothing_installed(self):
        self.assertFalse(gog.Gog(reader=lambda path: {}).available())
        self.assertEqual(gog.Gog(reader=lambda path: {}).owned(), [])
        signed_in(self)
        self.assertTrue(gog.Gog(reader=lambda path: {}).available())


def heroic_row(app, installed, title='Sample Lantern'):
    return {'slug': f'heroic-gog-{app}', 'source': 'heroic', 'runner': 'gog', 'app_name': app,
            'installed': installed, 'display_name': title,
            'install_url': f'heroic://launch/gog/{app}'}


class Merge(Home):
    """cli.manage.owned_games: GOG's owned rows next to Heroic's GOG rows."""

    def owned(self, heroic, installed=()):
        from nexus import gamedb, steamlib, sources
        from nexus.cli import manage
        src = gog.Gog(reader=lambda path: {}, galaxy=False)
        with mock.patch.object(steamlib, 'heroic_store_games', return_value=heroic), \
                mock.patch.object(steamlib, 'play_stats', return_value={}), \
                mock.patch.object(gamedb, 'owned_library', return_value=[]), \
                mock.patch.object(sources, '_all', return_value=[src]), \
                mock.patch.object(net, 'get', side_effect=AssertionError('network')):
            return manage.owned_games([], Path('/nowhere'), list(installed))

    def test_heroic_gog_owned_not_shown_twice(self):
        signed_in(self)
        cache(OWNED)
        rows = self.owned([heroic_row('1000001', False)])
        slugs = sorted(g['slug'] for g in rows)
        # GOG's own row wins (Nexus installs it from GOG); Heroic's goes
        self.assertEqual(slugs, ['gog-1000001', 'gog-1000002'])
        # not signed in to GOG: Heroic's row is the only way to install it
        gog.owned_path().unlink()
        self.assertEqual([g['slug'] for g in self.owned([heroic_row('1000001', False)])
                          if g['source'] != 'gog'], ['heroic-gog-1000001'])

    def test_nexus_installed_gog_hides_owned_rows(self):
        signed_in(self)
        cache(OWNED)
        mine = {'slug': 'sample-lantern', 'source': 'nexus', 'installed': True,
                'store': 'gog', 'store_id': '1000001', 'display_name': 'Sample Lantern'}
        rows = self.owned([heroic_row('1000001', False)], installed=[mine])
        self.assertEqual([g['slug'] for g in rows], ['gog-1000002'])
        # GOG not signed in: Heroic's not-installed row goes too
        gog.owned_path().unlink()
        rows = self.owned([heroic_row('1000001', False)], installed=[mine])
        self.assertEqual([g['slug'] for g in rows if g['source'] != 'gog'], [])

    def test_incomplete_store_install_hides_owned_row(self):
        signed_in(self)
        cache(OWNED)
        half = {'slug': 'sample-lantern', 'source': 'nexus', 'installed': True,
                'incomplete': {'argv': [], 'source': 'gog:1000001', 'started': None}}
        rows = self.owned([], installed=[half])
        self.assertEqual([g['slug'] for g in rows], ['gog-1000002'])     # Resume / Discard
        other = {**half, 'incomplete': {'source': '/some/repack'}}
        self.assertEqual(len(self.owned([], installed=[other])), 2)

    def test_gog_ids(self):
        from nexus.cli import manage
        rows = [heroic_row('1', True), gog._row('2', 'B', installed=True),
                {'source': 'nexus', 'store': 'gog', 'store_id': 3},
                {'source': 'nexus', 'incomplete': {'source': 'gog:4'}},
                {'source': 'heroic', 'runner': 'legendary', 'app_name': 'x'},
                {'source': 'nexus', 'store': 'epic', 'store_id': '5'},
                {'source': 'nexus', 'incomplete': {'source': None}}]
        self.assertEqual(manage._gog_ids(rows), {'1', '2', '3', '4'})

    def test_installed_heroic_gog_hides_owned_row(self):
        signed_in(self)
        cache(OWNED)
        rows = self.owned([heroic_row('1000001', True)])
        self.assertEqual([g['slug'] for g in rows], ['gog-1000002'])
        # installed from the registry (Windows) hides it too
        registry = gog._row('1000002', 'Quiet Harbour', installed=True)
        rows = self.owned([], installed=[registry])
        self.assertEqual([g['slug'] for g in rows], ['gog-1000001'])

    def test_owned_read_is_offline(self):
        signed_in(self)
        cache(OWNED)
        rows = self.owned([])                      # net.get raises if touched
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['install_url'], 'https://www.gog.com/en/game/sample_lantern')


class Cli(Home):
    """--store-* gog in process: the code comes on stdin, never as an argument."""

    def run_cli(self, *argv, stdin=''):
        import contextlib
        import sys
        from nexus.cli import entry
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, 'argv', ['nexus-cli', *argv]), \
                mock.patch.object(sys, 'stdin', io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch('signal.signal'), \
                mock.patch.object(entry, 'watch_gui_cancel', lambda: None):
            try:
                entry._main()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue(), err.getvalue()

    def test_sign_in_reads_stdin_not_argv(self):
        from nexus.cli import entry
        flag = next(a for a in entry.build_parser()._actions
                    if '--store-sign-in' in a.option_strings)
        self.assertEqual(flag.choices, sorted(entry.STORES))  # a store's name, never the code
        get = FakeGet()
        with mock.patch.object(net, 'get', get):              # a code on argv isn't read
            code, out, err = self.run_cli('--store-sign-in', 'gog', '--json', CODE)
        self.assertEqual((code, get.calls), (2, []))
        get = FakeGet({'/token': FRESH})
        with mock.patch.object(net, 'get', get):
            code, out, err = self.run_cli('--store-sign-in', 'gog', '--json', stdin=REDIRECT_URL + '\n')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {'signed_in': True, 'user_id': '4800000000000001'})
        self.assertTrue(gog.token_path().exists())
        with mock.patch.object(net, 'get', FakeGet(fail=('/token', 400))):
            code, out, err = self.run_cli('--store-sign-in', 'gog', '--json', stdin=CODE)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error'], {'kind': 'auth',
                                                    'message': 'GOG sign-in failed (HTTP 400)'})
        for text in (out, err):
            self.assertNotIn(CODE, text)
            self.assertNotIn('fake-access', text)
        code, out, err = self.run_cli('--store-sign-in', 'gog', '--json', stdin='nonsense here')
        self.assertEqual((code, json.loads(out)['error']['kind']), (2, 'input'))
        with mock.patch.object(net, 'get', FakeGet({'/token': FRESH})), \
                mock.patch.object(net, 'write_private', side_effect=OSError(28, 'full')):
            code, out, err = self.run_cli('--store-sign-in', 'gog', '--json', stdin=CODE)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error']['message'], "Couldn't save the GOG sign-in")
        self.assertNotIn('Traceback', err)

    def test_status_json_shape(self):
        code, out, _ = self.run_cli('--store-status', 'gog', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'signed_in': False, 'synced_at': None,
                                                       'count': 0, 'error': None}))
        signed_in(self)
        get = FakeGet({f'{PRODUCTS}?page=1': fixture('products_p1.json'),
                       f'{PRODUCTS}?page=2': fixture('products_p2.json')})
        with mock.patch.object(net, 'get', get):
            code, out, err = self.run_cli('--store-sync', 'gog', '--json')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['count'], 3)
        code, out, _ = self.run_cli('--store-status', 'gog', '--json')
        st = json.loads(out)
        self.assertEqual((st['signed_in'], st['count']), (True, 3))
        code, out, _ = self.run_cli('--store-sign-out', 'gog', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'signed_in': False}))
        self.assertFalse(gog.token_path().exists())


class Registry(unittest.TestCase):
    @linux_only
    def test_linux_reader_is_empty(self):
        self.assertEqual(platform.reg_subkeys(r'SOFTWARE\WOW6432Node\GOG.com\Games'), {})


if __name__ == '__main__':
    unittest.main()
