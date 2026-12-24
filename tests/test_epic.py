"""Epic without Heroic (w-228): sign-in by pasted code, the owned list from
Epic's APIs (faked here: no network), the rows it makes, and the merge with
Heroic's and the launcher's rows. Every id, code and token here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import contextlib
import io
import json
import logging
import os
import shutil
import tempfile
import threading
import sys
import time
import unittest
from base64 import b64decode
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from nexus import net, paths
from nexus.sources import account, epic
from tests.oskind import is_private

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'sources' / 'epic' / 'api'
CODE = 'c0de' * 8                                   # 32 hex, as Epic's codes are
ACCESS = 'fake-access-SECRET-1'
REFRESH = 'fake-refresh-SECRET-1'
ACCOUNT = 'acc0unt' + '0' * 25


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


class Home(unittest.TestCase):
    """Each test gets its own config and cache folders and an unset [epic]."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix='nexus-epic-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, sub in (('CONFIG_DIR', 'config'), ('CACHE_DIR', 'cache')):
            p = mock.patch.object(paths, name, tmp / sub)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(epic, '_cfg', return_value={})
        p.start()
        self.addCleanup(p.stop)


class Auth(Home):
    def test_parse_code_json_quoted_bare(self):
        page = json.dumps({"redirectUrl": "https://localhost/launcher/authorized?code=" + CODE,
                           "authorizationCode": CODE, "sid": None}, indent=2)
        for text in (page, f'"{CODE}"', f'  {CODE}\n', f'{{"authorizationCode":"{CODE}"}}',
                     f'authorizationCode: "{CODE}"', CODE.upper()):
            self.assertEqual(epic.parse_code(text), text_code(text), text)
        for text in ('', None, 'hello', CODE[:-1], CODE + 'a', '{"sid": null}',
                     f'https://evil.invalid/?code={CODE}',
                     '{"authorizationCode": null}', '{"authorizationCode": "short"}'):
            self.assertIsNone(epic.parse_code(text), text)
        url = epic.auth_url()
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.hostname, parts.path),
                         ('https', 'www.epicgames.com', '/id/login'))
        inner = urlsplit(parse_qs(parts.query)['redirectUrl'][0])
        self.assertEqual((inner.hostname, inner.path), ('www.epicgames.com', '/id/api/redirect'))
        self.assertEqual(parse_qs(inner.query), {'clientId': [epic.CLIENT_ID],
                                                 'responseType': ['code']})

    def test_client_constants_and_config_override(self):
        self.assertEqual(epic.client(),
                         {'client_id': epic.CLIENT_ID, 'client_secret': epic.CLIENT_SECRET,
                          'user_agent': epic.USER_AGENT, 'label': epic.LABEL})
        self.assertNotIn('legendary.gl', json.dumps(epic.client()))
        with mock.patch.object(epic, '_cfg', return_value={
                'epic_client_id': ' newid ', 'epic_user_agent': 'UA/1', 'epic_client_secret': '',
                'epic_label': None}):
            c = epic.client()
            self.assertEqual((c['client_id'], c['user_agent'], c['client_secret'], c['label']),
                             ('newid', 'UA/1', epic.CLIENT_SECRET, epic.LABEL))
            self.assertIn('newid', epic.auth_url())


TOKEN_HOST = 'account-public-service-prod03.ol.epicgames.com'


def token_reply(n='', **kw):
    return {'access_token': f'{ACCESS}{n}', 'refresh_token': f'{REFRESH}{n}',
            'expires_in': 14400, 'refresh_expires': 1987200, 'token_type': 'bearer',
            'account_id': ACCOUNT, 'displayName': 'Sample Player', 'client_id': 'x', **kw}


class FakeGet:
    """net.get and net.post in one: answers by URL path (a callable or a
    body), remembers every call, and fails a path with a NetError whose
    text carries the URL and the request's secrets, as net's own does."""

    def __init__(self, routes=None, fail=None):
        self.routes = routes or {}
        self.fail = dict(fail or {})        # path -> (status, body)
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, url, timeout=20, headers=None, data=None, limit=0, secret=False):
        parts = urlsplit(url)
        with self.lock:
            self.calls.append({'method': 'POST' if data is not None else 'GET', 'url': url,
                               'path': parts.path, 'query': parse_qs(parts.query),
                               'headers': dict(headers or {}),
                               'form': parse_qs((data or b'').decode()) if data is not None
                               else None})
            call = self.calls[-1]
        if parts.path in self.fail:
            status, body = self.fail[parts.path]
            if isinstance(status, list):                # a failure that clears
                status = status.pop(0) if status else None
            if status is not None:                      # 0: no connection
                err = net.NetError(f"{url}: HTTP Error {status} {data!r}", status or None)
                err.body = body if isinstance(body, bytes) else json.dumps(body).encode()
                raise err
        body = self.routes.get(parts.path)
        if body is None:
            raise AssertionError(f"unexpected request {parts.path}")
        body = body(call) if callable(body) else body
        return body if isinstance(body, bytes) else json.dumps(body).encode()

    def of(self, path):
        return [c for c in self.calls if c['path'] == path]


TOKEN_PATH = '/account/api/oauth/token'


def put_token(**kw):
    token = {'access_token': ACCESS, 'refresh_token': REFRESH, 'expires_at': time.time() + 3600,
             'refresh_expires_at': time.time() + 86400, 'account_id': ACCOUNT,
             'display_name': 'Sample Player'}
    net.write_private(account.token_path('epic'), {**token, **kw})


def basic(call):
    kind, _, b64 = call['headers']['Authorization'].partition(' ')
    return kind, b64decode(b64).decode()


class Tokens(Home):
    def test_tokens_0600_and_refresh_at_10_min(self):
        get = FakeGet({TOKEN_PATH: lambda c: token_reply('-' + c['form']['grant_type'][0])})
        page = json.dumps({'authorizationCode': CODE, 'sid': None})
        before = time.time()
        res = account.sign_in(epic.ADAPTER, page, get)
        self.assertEqual(res, {'signed_in': True, 'user_id': ACCOUNT})
        [call] = get.calls
        self.assertEqual((call['method'], urlsplit(call['url']).hostname), ('POST', TOKEN_HOST))
        self.assertEqual(basic(call), ('Basic', f'{epic.CLIENT_ID}:{epic.CLIENT_SECRET}'))
        self.assertEqual(call['headers']['User-Agent'], epic.USER_AGENT)
        self.assertEqual(call['form'], {'grant_type': ['authorization_code'], 'code': [CODE],
                                        'token_type': ['eg1']})
        self.assertNotIn(CODE, call['url'])
        saved = json.loads(account.token_path('epic').read_text(encoding='utf-8'))
        self.assertEqual(saved['access_token'], ACCESS + '-authorization_code')
        self.assertEqual((saved['account_id'], saved['display_name']),
                         (ACCOUNT, 'Sample Player'))
        self.assertAlmostEqual(saved['expires_at'], before + 14400, delta=30)
        self.assertAlmostEqual(saved['refresh_expires_at'], before + 1987200, delta=30)
        self.assertTrue(is_private(account.token_path('epic')))
        # 11 minutes left: used as is. 9 minutes left: renewed first.
        put_token(expires_at=time.time() + 660)
        get.calls.clear()
        self.assertEqual(account.access(epic.ADAPTER, get), ACCESS)
        self.assertEqual(get.calls, [])
        put_token(expires_at=time.time() + 540)
        self.assertEqual(account.access(epic.ADAPTER, get), ACCESS + '-refresh_token')
        [call] = get.calls
        self.assertEqual(call['form'], {'grant_type': ['refresh_token'], 'refresh_token': [REFRESH],
                                        'token_type': ['eg1']})
        self.assertEqual(basic(call)[0], 'Basic')
        again = json.loads(account.token_path('epic').read_text(encoding='utf-8'))
        self.assertEqual(again['refresh_token'], REFRESH + '-refresh_token')
        self.assertEqual(again['account_id'], ACCOUNT)
        self.assertTrue(is_private(account.token_path('epic')))

    def test_refresh_keeps_name_and_a_spent_refresh_token_asks_again(self):
        get = FakeGet({TOKEN_PATH: token_reply(displayName=None, account_id=None)})
        put_token(expires_at=0)
        account.access(epic.ADAPTER, get)
        kept = json.loads(account.token_path('epic').read_text(encoding='utf-8'))
        self.assertEqual((kept['account_id'], kept['display_name']), (ACCOUNT, 'Sample Player'))
        put_token(expires_at=0, refresh_expires_at=time.time() - 1)
        get.calls.clear()
        with self.assertRaises(epic.EpicError) as cm:
            account.access(epic.ADAPTER, get)
        self.assertEqual((str(cm.exception), cm.exception.kind),
                         ("Sign in to Epic Games again", 'auth'))
        self.assertEqual(get.calls, [])


CONTINUE = 'https://www.epicgames.com/id/continue?token=SECRET-CONTINUATION'
ERRORS = (          # (HTTP status, Epic's errorCode, the kind it maps to)
    (400, 'errors.com.epicgames.account.oauth.authorization_code_not_found', 'auth'),
    (400, 'errors.com.epicgames.account.oauth.exchange_code_not_found', 'auth'),
    (400, 'errors.com.epicgames.account.auth_token.invalid_refresh_token', 'auth'),
    (400, 'errors.com.epicgames.account.invalid_account_credentials', 'auth'),
    (400, 'errors.com.epicgames.oauth.some_new_error', 'auth'),         # token call: refused
    (401, 'errors.com.epicgames.common.authentication.token_verification_failed', 'auth'),
    (403, '', 'auth'),
    (500, '', 'network'),
    (503, 'errors.com.epicgames.common.server_error', 'network'),
    (0, '', 'network'),
)
CORRECTIVE = "Finish the step Epic asks for on epicgames.com, then sign in again"


class Errors(Home):
    def test_error_codes_map_to_kinds(self):
        texts = []
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger('nexus').debug('start')
            for status, code, kind in ERRORS:
                body = {'errorCode': code, 'errorMessage': f'bad {CODE}', 'continuation': CONTINUE}
                get = FakeGet({TOKEN_PATH: token_reply()}, fail={TOKEN_PATH: (status, body)})
                with self.assertRaises(epic.EpicError) as cm:
                    account.sign_in(epic.ADAPTER, CODE, get)
                self.assertEqual(cm.exception.kind, kind, (status, code))
                self.assertTrue(cm.exception.__suppress_context__)
                texts.append(str(cm.exception))
                put_token(expires_at=0)
                with self.assertRaises(epic.EpicError) as cm:
                    account.access(epic.ADAPTER, get)
                self.assertEqual(cm.exception.kind, kind, (status, code))
                texts.append(str(cm.exception))
            # corrective action: its own message, never the continuation address
            body = {'errorCode': 'errors.com.epicgames.oauth.corrective_action_required',
                    'errorMessage': 'Corrective action', 'continuation': CONTINUE}
            get = FakeGet({}, fail={TOKEN_PATH: (400, body)})
            with self.assertRaises(epic.EpicError) as cm:
                account.sign_in(epic.ADAPTER, CODE, get)
            self.assertEqual((str(cm.exception), cm.exception.kind), (CORRECTIVE, 'auth'))
            put_token(expires_at=0)
            with self.assertRaises(epic.EpicError) as cm:
                account.access(epic.ADAPTER, get)
            self.assertEqual(str(cm.exception), CORRECTIVE)
            texts.append(CORRECTIVE)
            # an unreadable answer and one with no token
            for raw in (b'<html>', json.dumps({'access_token': ACCESS}).encode()):
                with self.assertRaises(epic.EpicError) as cm:
                    account.sign_in(epic.ADAPTER, CODE, FakeGet({TOKEN_PATH: raw}))
                texts.append(str(cm.exception))
            with mock.patch.object(net, 'write_private', side_effect=OSError(28, 'full')):
                with self.assertRaises(epic.EpicError) as cm:
                    account.sign_in(epic.ADAPTER, CODE, FakeGet({TOKEN_PATH: token_reply()}))
                self.assertEqual(cm.exception.kind, 'save')
                texts.append(str(cm.exception))
        texts += logs.output
        self.assertGreater(len(texts), 20)
        for text in texts:
            for secret in (CODE, ACCESS, REFRESH, '://', '?', 'CONTINUATION', 'SECRET'):
                self.assertNotIn(secret, text)

    def test_http_429_backs_off_then_gives_up(self):
        throttled = {'errorCode': 'errors.com.epicgames.common.throttled'}
        waits = []
        with mock.patch.object(epic, '_sleep', waits.append):
            get = FakeGet({TOKEN_PATH: token_reply()}, fail={TOKEN_PATH: ([429, 429], throttled)})
            account.sign_in(epic.ADAPTER, CODE, get)            # the third try goes through
            self.assertEqual((len(get.calls), len(waits)), (3, 2))
            self.assertLess(waits[0], waits[1])
            waits.clear()
            get = FakeGet({}, fail={TOKEN_PATH: (429, throttled)})
            with self.assertRaises(epic.EpicError) as cm:
                account.sign_in(epic.ADAPTER, CODE, get)
            self.assertEqual(cm.exception.kind, 'network')
            self.assertIn("busy", str(cm.exception))
            self.assertEqual((len(get.calls), len(waits)), (4, 3))
            self.assertLessEqual(sum(waits), 30)


ASSETS = '/launcher/api/public/assets/Windows'
BULK = '/catalog/api/shared/namespace/{}/bulk/items'


def world(assets=None, catalog=None, routes=None, **kw):
    """Epic's API: the assets list and the catalog's bulk items, from the
    fixtures (or the given lists)."""
    assets = fixture('assets.json') if assets is None else assets
    catalog = fixture('catalog.json') if catalog is None else catalog

    def bulk(call):
        item = call['query']['id'][0]
        return {item: catalog[item]} if item in catalog else {}
    routes = {ASSETS: assets, **(routes or {})}
    for item in list(catalog) + ['itemnew']:
        ns = (catalog.get(item) or {}).get('namespace') or 'nsnew'
        routes[BULK.format(ns)] = bulk
    return FakeGet(routes, **kw)


def signed_in():
    put_token()


def bulk_calls(get):
    return [c for c in get.calls if c['path'].endswith('/bulk/items')]


class Sync(Home):
    def test_assets_catalog_to_owned_cache(self):
        signed_in()
        get = world()
        out = account.sync(epic.ADAPTER, get)
        self.assertIsNone(out['error'])
        self.assertEqual([g['id'] for g in out['games']], ['Kestrel', 'Shipyard'])
        kestrel, ship = out['games']
        self.assertEqual(kestrel, {
            'id': 'Kestrel', 'title': 'Kestrel Run', 'app': 'Kestrel', 'ns': 'nskestrel',
            'item': 'itemkestrel', 'build': '1.2.0-Windows', 'folder': 'KestrelRun',
            'offline': True, 'ot': False, 'third_party': '',
            'cover': 'https://cdn1.epicgames.com/nskestrel/tall.jpg',
            'wide': 'https://cdn1.epicgames.com/nskestrel/wide.jpg'})
        self.assertEqual((ship['third_party'], ship['ot'], ship['offline'], ship['cover'],
                          ship['wide']),
                         ('Origin', True, False, 'https://cdn1.epicgames.com/nsshipyard/tall.jpg',
                          None))
        # one assets call with the sign-in in a header; the namespace 'ue' (Unreal
        # Marketplace), DLC, mods, a bad AppName and a half entry cost no catalog call
        [assets] = get.of(ASSETS)
        self.assertEqual(assets['headers']['Authorization'], f'Bearer {ACCESS}')
        self.assertEqual(assets['query'], {'label': ['Live']})
        self.assertNotIn(ACCESS, assets['url'])
        self.assertEqual(sorted(c['query']['id'][0] for c in bulk_calls(get)),
                         ['itemfoundry', 'itemkestrel', 'itemshipyard', 'itemsoundtrack'])
        q = bulk_calls(get)[0]['query']
        self.assertEqual((q['includeDLCDetails'], q['includeMainGameDetails']),
                         (['true'], ['true']))
        self.assertTrue(is_private(account.owned_path('epic')))
        self.assertEqual(len(list((paths.CACHE_DIR / 'epic' / 'catalog').glob('*.json'))), 4)
        # a second sync reads only what is new
        get.calls.clear()
        account.sync(epic.ADAPTER, get)
        self.assertEqual((len(get.of(ASSETS)), bulk_calls(get)), (1, []))
        new = {'appName': 'Newcomer', 'namespace': 'nsnew', 'catalogItemId': 'itemnew',
               'buildVersion': '1.0', 'labelName': 'Live-Windows'}
        catalog = fixture('catalog.json')
        catalog['itemnew'] = {'id': 'itemnew', 'namespace': 'nsnew', 'title': 'Newcomer',
                              'categories': [{'path': 'games'}], 'customAttributes': {}}
        get = world(assets=[*fixture('assets.json'), new], catalog=catalog)
        out = account.sync(epic.ADAPTER, get)
        self.assertEqual([c['query']['id'][0] for c in bulk_calls(get)], ['itemnew'])
        self.assertEqual([g['id'] for g in out['games']], ['Kestrel', 'Shipyard', 'Newcomer'])

    def test_failures_keep_the_list_and_missing_items_are_remembered(self):
        signed_in()
        out = account.sync(epic.ADAPTER, world())
        # the catalog knows no such item: remembered, so asked once; not a game
        gone = {'appName': 'Ghost', 'namespace': 'nsghost', 'catalogItemId': 'itemghost',
                'buildVersion': '1', 'labelName': 'Live-Windows'}
        get = world(assets=[*fixture('assets.json'), gone])
        get.routes[BULK.format('nsghost')] = {}
        self.assertEqual(len(account.sync(epic.ADAPTER, get)['games']), 2)
        get.calls.clear()
        account.sync(epic.ADAPTER, get)
        self.assertEqual(bulk_calls(get), [])
        # Epic refuses the token / the catalog is down: the games stay, the error is recorded
        for path, status, kind in ((ASSETS, 401, 'auth'), (ASSETS, 503, 'network')):
            get = world(fail={path: (status, {})})
            res = account.sync(epic.ADAPTER, get)
            self.assertEqual((res['error']['kind'], len(res['games'])), (kind, 2))
        (paths.CACHE_DIR / 'epic' / 'catalog' / 'itemkestrel.json').unlink()
        get = world(fail={BULK.format('nskestrel'): (500, {})})
        res = account.sync(epic.ADAPTER, get)
        self.assertEqual((res['error']['kind'], len(res['games'])), ('network', 2))
        self.assertNotIn('?', res['error']['message'])
        self.assertNotIn('://', res['error']['message'])
        self.assertEqual(account.owned_cache(epic.ADAPTER)['games'], out['games'])


    def test_a_busy_epic_stops_the_whole_sync_at_once(self):
        signed_in()
        assets = [{'appName': f'App{i}', 'namespace': 'nsbulk', 'catalogItemId': f'item{i}',
                   'buildVersion': '1'} for i in range(50)]
        cached = fixture('catalog.json')['itemkestrel']
        net.save_json(paths.CACHE_DIR / 'epic' / 'catalog' / 'item0.json',
                      epic._catalog_record(cached))         # read before: stays
        throttled = {'errorCode': 'errors.com.epicgames.common.throttled'}
        get = FakeGet({ASSETS: assets}, fail={BULK.format('nsbulk'): (429, throttled)})
        get.routes[BULK.format('nsbulk')] = {}
        waits = []
        with mock.patch.object(epic, '_sleep', waits.append):
            res = account.sync(epic.ADAPTER, get)
        self.assertEqual(res['error']['kind'], 'network')
        self.assertIn('busy', res['error']['message'])
        # one assets call; the catalog calls are a few tries by the threads that had
        # started, not 49 items each backing off
        n = len(bulk_calls(get))
        self.assertLessEqual(n, epic.THREADS * (len(epic.BACKOFF) + 1))
        self.assertLess(n, 49)
        self.assertLessEqual(len(waits), epic.THREADS * len(epic.BACKOFF))
        self.assertTrue((paths.CACHE_DIR / 'epic' / 'catalog' / 'item0.json').exists())


class SyncSecrets(Home):
    def test_sync_errors_logs_and_cache_carry_no_secret(self):
        signed_in()
        texts = []
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger('nexus').debug('start')
            for path, status in ((ASSETS, 401), (ASSETS, 500), (ASSETS, 0),
                                 (BULK.format('nskestrel'), 503), (BULK.format('nskestrel'), 400)):
                get = world(fail={path: (status, {'errorCode': 'x', 'continuation': CONTINUE})})
                texts.append(json.dumps(account.sync(epic.ADAPTER, get)))
            texts.append(account.owned_path('epic').read_text(encoding='utf-8'))
            texts.append(json.dumps(account.status(epic.ADAPTER)))
        texts += logs.output
        self.assertGreater(len(texts), 8)
        for text in texts:
            for secret in (ACCESS, REFRESH, '://', 'CONTINUATION', 'SECRET'):
                self.assertNotIn(secret, text.replace('"cover": "https://', '').replace(
                    '"wide": "https://', ''))


EGL = Path(__file__).resolve().parent / 'fixtures' / 'sources' / 'epic' / 'normal' / 'Manifests'


def _raising():
    """Reading the library must never reach Epic."""
    err = AssertionError('network')
    return mock.patch.multiple(net, get=mock.Mock(side_effect=err), post=mock.Mock(side_effect=err))


class Rows(Home):
    def test_owned_rows_need_no_network(self):
        src = epic.Epic(Path('/nowhere'))
        self.assertFalse(src.available())
        self.assertEqual(src.owned(), [])
        signed_in()
        self.assertTrue(src.available())                # signed in is enough (Linux)
        self.assertEqual((src.installed(), src.error), ([], None))
        self.assertEqual(src.owned(), [])               # nothing read yet
        account.sync(epic.ADAPTER, world())
        with _raising():
            rows = src.owned()
            egl = epic.Epic(EGL).owned()
        kestrel, ship = rows
        self.assertEqual((kestrel['slug'], kestrel['source'], kestrel['app_name']),
                         ('epic-Kestrel', 'epic', 'Kestrel'))
        self.assertEqual((kestrel['display_name'], kestrel['store_name'], kestrel['installed']),
                         ('Kestrel Run', 'Kestrel Run', False))
        self.assertEqual((kestrel['cover_url'], kestrel['wide_url']),
                         ('https://cdn1.epicgames.com/nskestrel/tall.jpg',
                          'https://cdn1.epicgames.com/nskestrel/wide.jpg'))
        self.assertIsNone(kestrel['launcher'])
        self.assertEqual(kestrel['epic'], {'ns': 'nskestrel', 'item': 'itemkestrel',
                                           'app': 'Kestrel', 'folder': 'KestrelRun',
                                           'offline': True, 'ot': False, 'third_party': ''})
        self.assertEqual(ship['epic']['third_party'], 'Origin')
        # the page to open: Epic's store without the launcher, the launcher's own with it
        self.assertEqual(urlsplit(kestrel['install_url'])[:3],
                         ('https', 'store.epicgames.com', '/browse'))
        self.assertEqual(parse_qs(urlsplit(kestrel['install_url']).query), {'q': ['Kestrel Run']})
        self.assertEqual(egl[0]['install_url'],
                         'com.epicgames.launcher://apps/nskestrel%3Aitemkestrel%3AKestrel'
                         '?action=install')
        self.assertTrue(all(g['source'] == 'epic' and not g['installed'] for g in egl))
        # a damaged cache row is skipped, not fatal
        net.write_private(account.owned_path('epic'), {'games': [
            {'id': 'Kestrel'}, 'junk', {'id': '../x', 'title': 'X'},
            {'id': 'Ok', 'title': 'Okay', 'ns': 'n', 'item': 'i'}]})
        self.assertEqual([g['slug'] for g in src.owned()], ['epic-Ok'])

    def test_no_owned_rows_when_signed_out(self):
        signed_in()
        account.sync(epic.ADAPTER, world())
        account.token_path('epic').unlink()      # a sync that outlived Sign out
        self.assertEqual(epic.Epic(Path('/nowhere')).owned(), [])

    def test_health_reports_the_sign_in_error(self):
        src = epic.Epic(Path('/nowhere'))
        signed_in()
        self.assertEqual(src.health(), {'name': 'epic', 'label': 'Epic Games', 'ok': True,
                                        'games': 0, 'message': None})
        account.sync(epic.ADAPTER, world(fail={ASSETS: (401, {})}))
        h = src.health()
        self.assertEqual((h['ok'], h['message']), (False, "Sign in to Epic Games again"))


def heroic_row(app, installed, title='Kestrel Run'):
    return {'slug': f'heroic-epic-{app}', 'source': 'heroic', 'runner': 'legendary',
            'app_name': app, 'installed': installed, 'display_name': title,
            'install_url': f'heroic://launch/legendary/{app}'}


class Merge(Home):
    """cli.manage.owned_games: Epic's owned rows next to Heroic's (legendary)
    rows and the launcher's installed ones."""

    def owned(self, heroic, installed=()):
        from nexus import gamedb, steamlib, sources
        from nexus.cli import manage
        src = epic.Epic(Path('/nowhere'))
        with mock.patch.object(steamlib, 'heroic_store_games', return_value=heroic), \
                mock.patch.object(steamlib, 'play_stats', return_value={}), \
                mock.patch.object(gamedb, 'owned_library', return_value=[]), \
                mock.patch.object(sources, '_all', return_value=[src]), _raising():
            return manage.owned_games([], Path('/nowhere'), list(installed))

    def test_heroic_egl_registry_rows_hide_owned(self):
        signed_in()
        account.sync(epic.ADAPTER, world())
        # Epic's own row wins (Nexus installs it from Epic); Heroic's goes
        rows = self.owned([heroic_row('Kestrel', False)])
        self.assertEqual(sorted(g['slug'] for g in rows), ['epic-Kestrel', 'epic-Shipyard'])
        # Heroic's copy installed, the launcher's, a Nexus store install, a half one
        installed = {
            'heroic': heroic_row('Kestrel', True),
            'egl': epic._row({'id': 'Kestrel', 'title': 'Kestrel Run'}, installed=True),
            'nexus': {'slug': 'kestrel-run', 'source': 'nexus', 'installed': True,
                      'store': 'epic', 'store_id': 'Kestrel'},
            'half': {'slug': 'kestrel-run', 'source': 'nexus', 'installed': True,
                     'incomplete': {'argv': [], 'source': 'epic:Kestrel', 'started': None}}}
        for name, row in installed.items():
            heroic = [row] if name == 'heroic' else []
            more = [] if name == 'heroic' else [row]
            rows = self.owned(heroic, installed=more)
            self.assertEqual([g['slug'] for g in rows if g['source'] == 'epic'],
                             ['epic-Shipyard'], name)
        # another store's id doesn't count: a GOG game numbered like an Epic app stays
        gog_row = {'slug': 'x', 'source': 'nexus', 'installed': True, 'store': 'gog',
                   'store_id': 'Kestrel'}
        self.assertEqual(len(self.owned([], installed=[gog_row])), 2)
        # not signed in to Epic: Heroic's not-installed row is the only way to install it
        account.sign_out(epic.ADAPTER)
        rows = self.owned([heroic_row('Kestrel', False)])
        self.assertEqual([g['slug'] for g in rows], ['heroic-epic-Kestrel'])

    def test_adopted_heroic_game_shows_once(self):
        from nexus.cli import manage
        adopted = {'slug': 'kestrel-run', 'source': 'nexus', 'adopted': 'heroic',
                   'store': 'epic', 'store_id': 'Kestrel'}
        rows = [heroic_row('Kestrel', True), heroic_row('Shipyard', True),
                {**heroic_row('Kestrel', True), 'runner': 'gog'},           # another store's
                {'slug': 'h', 'source': 'heroic', 'runner': 'nile', 'app_name': 'Kestrel'}]
        got = manage.hide_adopted(rows, [adopted, {'slug': 'plain'}])
        self.assertEqual([(g['runner'], g['app_name']) for g in got],
                         [('legendary', 'Shipyard'), ('gog', 'Kestrel'), ('nile', 'Kestrel')])
        # no adopted games: every row stays
        self.assertEqual(manage.hide_adopted(rows, [{**adopted, 'adopted': None}]), rows)
        # and the store's own owned row is hidden by the adopted entry (store_id)
        signed_in()
        account.sync(epic.ADAPTER, world())
        slugs = [g['slug'] for g in self.owned([], installed=[adopted]) if g['source'] == 'epic']
        self.assertEqual(slugs, ['epic-Shipyard'])

    def test_store_ids(self):
        from nexus.cli import manage
        rows = [heroic_row('A', True), epic._row({'id': 'B', 'title': 'B'}, installed=True),
                {'source': 'nexus', 'store': 'epic', 'store_id': 'C'},
                {'source': 'nexus', 'incomplete': {'source': 'epic:D'}},
                {'source': 'heroic', 'runner': 'gog', 'app_name': '9'},
                {'source': 'nexus', 'store': 'gog', 'store_id': '8'},
                {'source': 'nexus', 'incomplete': {'source': None}}]
        self.assertEqual(manage._store_ids(rows, 'epic', 'legendary'), {'A', 'B', 'C', 'D'})
        self.assertEqual(manage._store_ids(rows, 'gog', 'gog'), {'9', '8'})
        self.assertEqual(manage._gog_ids(rows), {'9', '8'})

    def test_epic_row_beats_heroic_copy_of_the_same_game(self):
        from nexus import dupes
        mine = epic._row({'id': 'Kestrel', 'title': 'Kestrel Run'})
        theirs = {**heroic_row('Kestrel', False), 'store_name': 'Kestrel Run'}
        games = [theirs, mine]
        dupes.mark_duplicates(games)
        self.assertEqual((mine.get('dup_of'), theirs.get('dup_of')), (None, 'epic-Kestrel'))
        theirs['installed'] = True              # an installed copy still comes first
        dupes.mark_duplicates(games)
        self.assertEqual((theirs.get('dup_of'), mine.get('dup_of')), (None, 'heroic-epic-Kestrel'))


EXCHANGE = '/account/api/oauth/exchange'
XCODE = 'x' + 'c0ffee' * 5 + 'x'                   # a made-up exchange code
OVT = (f'/ecommerceintegration/api/public/platforms/EPIC/identities/{ACCOUNT}'
       '/ownershipToken')


class Launch(Home):
    """epic.launch_args (w-232): what the game's own command line gets when
    the session tracker starts it. Online with a fresh exchange code, offline
    when the game allows it, an ownership token in a 0600 file."""

    def entry(self, **epic_kw):
        pfx = Path(paths.CACHE_DIR).parent / 'pfx'
        return {'slug': 'kestrel-run', 'store': 'epic', 'store_id': 'Kestrel',
                'store_lang': 'en-US', 'wine_prefix': str(pfx),
                'epic': {'ns': 'nsk', 'item': 'itemk', 'args': ['-fast'], 'offline': False,
                         'ot': False, **epic_kw}}

    def get(self, **fail):
        return FakeGet({EXCHANGE: {'code': XCODE, 'expiresInSeconds': 300},
                        OVT: b'OVT-BYTES-SECRET'}, fail=fail)

    def test_sweep_keeps_other_games_fresh_tokens_in_a_shared_prefix(self):
        e = self.entry(ot=True)
        folder = Path(e['wine_prefix']) / 'drive_c/nexus/epic'
        folder.mkdir(parents=True)
        mine, other, stale = (folder / n for n in ('nskitemk.ovt', 'other.ovt', 'old.ovt'))
        for f in (mine, other, stale):
            f.write_bytes(b'x')
        long_ago = time.time() - epic.STALE_OVT_S - 60
        os.utime(stale, (long_ago, long_ago))
        epic._sweep_ovt(e)
        self.assertEqual((mine.exists(), other.exists(), stale.exists()), (False, True, False))

    def test_the_secret_file_is_private_from_the_first_byte_and_replaced_whole(self):
        path = Path(paths.CACHE_DIR) / 'run' / 'epic' / 'x.ovt'
        seen = []
        real = net.write_atomic
        with mock.patch.object(net, 'write_atomic',
                               lambda *a, **k: (seen.append(k), real(*a, **k))[1]), \
                mock.patch.object(epic.platform, 'keep_private') as kp:
            epic._write_secret(path, b'one')
            epic._write_secret(path, b'two')
        self.assertEqual([k.get('mode') for k in seen], [0o600, 0o600])
        self.assertGreaterEqual(kp.call_count, 2)
        self.assertEqual(path.read_bytes(), b'two')
        if os.name != 'nt':
            self.assertEqual((path.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777),
                             (0o600, 0o700))

    def test_args_online_offline_ownership_token(self):
        signed_in()
        get = self.get()
        args = epic.launch_args(self.entry(), get=get)
        self.assertEqual(args, [
            '-fast', '-AUTH_LOGIN=unused', f'-AUTH_PASSWORD={XCODE}', '-AUTH_TYPE=exchangecode',
            '-epicapp=Kestrel', '-epicenv=Prod', '-EpicPortal', '-epicusername=Sample Player',
            f'-epicuserid={ACCOUNT}', '-epiclocale=en-US', '-epicsandboxid=nsk'])
        [call] = get.of(EXCHANGE)
        self.assertEqual((call['method'], call['headers']['Authorization']),
                         ('GET', f'bearer {ACCESS}'))
        # offline: Epic can't be reached, the game runs without it
        offline = epic.launch_args(self.entry(offline=True), get=self.get(**{EXCHANGE: (0, b'')}))
        self.assertIn('-AUTH_PASSWORD=', offline)
        self.assertFalse(any(a.startswith('-AUTH_PASSWORD=') and a != '-AUTH_PASSWORD='
                             for a in offline))
        # ...and a game that needs Epic online doesn't start
        with self.assertRaises(epic.EpicError) as cm:
            epic.launch_args(self.entry(), get=self.get(**{EXCHANGE: (0, b'')}))
        self.assertEqual(cm.exception.kind, 'network')
        with self.assertRaises(epic.EpicError) as cm:
            epic.launch_args(self.entry(), get=self.get(**{EXCHANGE: (401, {})}))
        self.assertEqual((cm.exception.kind, str(cm.exception)),
                         ('auth', "Sign in to Epic Games again"))
        # signed out: an offline game still plays, the others say sign in
        account.sign_out(epic.ADAPTER)
        self.assertIn('-AUTH_PASSWORD=', epic.launch_args(self.entry(offline=True), get=get))
        with self.assertRaises(epic.EpicError) as cm:
            epic.launch_args(self.entry(), get=get)
        self.assertEqual(cm.exception.kind, 'auth')
        # an ownership token: fetched, kept 0600 in the prefix, gone after the game
        signed_in()
        get = self.get()
        e = self.entry(ot=True)
        args = epic.launch_args(e, get=get)
        [call] = get.of(OVT)
        self.assertEqual((call['method'], call['form']), ('POST', {'nsCatalogItemId': ['nsk:itemk']}))
        ovt = Path(e['wine_prefix']) / 'drive_c/nexus/epic/nskitemk.ovt'
        self.assertEqual(ovt.read_bytes(), b'OVT-BYTES-SECRET')
        if os.name != 'nt':
            self.assertTrue(is_private(ovt))
        self.assertIn('-epicovt=C:\\nexus\\epic\\nskitemk.ovt', args)
        epic.launch_done(e)
        self.assertFalse(ovt.exists())
        # a debug run that logs the command line: no code is asked for
        get = self.get()
        args = epic.launch_args(self.entry(), get=get, auth=False)
        self.assertEqual(get.of(EXCHANGE), [])
        self.assertIn('-AUTH_PASSWORD=', args)

    def test_errors_carry_no_code_or_token(self):
        signed_in()
        for status in (0, 400, 401, 500):
            with self.subTest(status=status):
                get = self.get(**{EXCHANGE: (status, {'errorCode': 'x', 'code': XCODE})})
                with self.assertRaises(epic.EpicError) as cm:
                    epic.launch_args(self.entry(), get=get)
                for bad in (XCODE, ACCESS, REFRESH, '://', '?'):
                    self.assertNotIn(bad, str(cm.exception))
                self.assertTrue(cm.exception.__suppress_context__)    # raised from None
        with self.assertRaises(epic.EpicError):        # not an Epic install
            epic.launch_args({'store': 'epic', 'store_id': '../x'}, get=self.get())


class Cli(Home):
    """--store-* epic in process: the code comes on stdin, never as an argument."""

    def run_cli(self, *argv, stdin=''):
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

    @staticmethod
    def net_of(get):
        """net.get and net.post both answered by one FakeGet."""
        def post(url, data, headers=None, timeout=15, *, secret=False, limit=0):
            return get(url, timeout=timeout, headers=headers, data=data)
        return mock.patch.multiple(net, get=get, post=post)

    def test_sign_in_sync_sign_out_and_library_owned_offline(self):
        from nexus.cli import entry
        flag = next(a for a in entry.build_parser()._actions
                    if '--store-sign-in' in a.option_strings)
        self.assertIn('epic', flag.choices)
        page = json.dumps({'authorizationCode': CODE, 'sid': None})
        get = world(routes={TOKEN_PATH: token_reply()})
        with self.net_of(get):
            code, out, err = self.run_cli('--store-sign-in', 'epic', '--json', stdin=page + '\n')
            self.assertEqual((code, json.loads(out)), (0, {'signed_in': True, 'user_id': ACCOUNT}))
            # a code on argv is no sign-in (the page goes on stdin)
            before = len(get.calls)
            code, out, err = self.run_cli('--store-sign-in', 'epic', '--json', CODE)
            self.assertEqual((code, len(get.calls)), (2, before))
            code, out, err = self.run_cli('--store-sign-in', 'epic', '--json', stdin='nonsense')
            self.assertEqual((code, json.loads(out)['error']['kind']), (2, 'input'))
            code, out, err = self.run_cli('--store-sync', 'epic', '--json')
            self.assertEqual(code, 0, err)
            st = json.loads(out)
            self.assertEqual((st['signed_in'], st['count'], st['error']), (True, 2, None))
            code, out, _ = self.run_cli('--store-status', 'epic', '--json')
            self.assertEqual(json.loads(out)['count'], 2)
            code, out, _ = self.run_cli('--store-sign-in-url', 'epic', '--json')
            self.assertEqual(urlsplit(json.loads(out)['url']).path, '/id/login')
        self.assertTrue(is_private(account.token_path('epic')))
        # --library --owned lists them from the cache; Epic is never asked
        with _raising():
            code, out, err = self.run_cli('--library', '--owned', '--json')
        self.assertEqual(code, 0, err)
        rows = [g for g in json.loads(out)['games'] if g['source'] == 'epic']
        self.assertEqual([(g['slug'], g['installed']) for g in rows],
                         [('epic-Kestrel', False), ('epic-Shipyard', False)])
        for text in (out, err):
            for secret in (CODE, ACCESS, REFRESH):
                self.assertNotIn(secret, text)
        # signed out: the token, the games and the rows are gone
        code, out, _ = self.run_cli('--store-sign-out', 'epic', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'signed_in': False}))
        self.assertFalse(account.token_path('epic').exists())
        self.assertFalse(account.owned_path('epic').exists())
        with _raising():
            code, out, err = self.run_cli('--library', '--owned', '--json')
        self.assertEqual([g for g in json.loads(out)['games'] if g['source'] == 'epic'], [])

    def test_sign_in_failures_say_what_and_not_the_code(self):
        with self.net_of(FakeGet(fail={TOKEN_PATH: (400, {'errorCode': 'x.invalid_grant'})})):
            code, out, err = self.run_cli('--store-sign-in', 'epic', '--json', stdin=CODE)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error'], {'kind': 'auth',
                                                    'message': 'Epic sign-in failed (HTTP 400)'})
        for text in (out, err):
            self.assertNotIn(CODE, text)
        self.assertFalse(account.token_path('epic').exists())


class Config(unittest.TestCase):
    """[epic] client_id / client_secret / user_agent / label: both loaders read
    them with `.get` defaults (unset: None), and epic.client() takes them."""
    KEYS = ('epic_client_id', 'epic_client_secret', 'epic_user_agent', 'epic_label')

    def test_the_cli_loader_reads_the_override_key_and_the_gui_holds_none(self):
        from nexus.cli import config as cli_config
        from nexus.gui import config as gui_config
        self.assertEqual([cli_config.load_config().get(k) for k in self.KEYS], [None] * 4)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'config.toml'
            path.write_text('[epic]\nclient_id = " abc "\nclient_secret = "def"\n'
                            'user_agent = "UA/2"\nlabel = "Live-X"\n', encoding='utf-8')
            with mock.patch.object(cli_config, 'CONFIG_PATH', path), \
                    mock.patch.object(gui_config, 'CONFIG_PATH', path), \
                    mock.patch('nexus.paths.CONFIG_PATH', path):
                self.assertEqual([cli_config.load_config()[k] for k in self.KEYS],
                                 ['abc', 'def', 'UA/2', 'Live-X'])
                self.assertFalse([k for k in gui_config.load_config() if k.startswith('epic_')])
                self.assertEqual(epic.client(), {'client_id': 'abc', 'client_secret': 'def',
                                                 'user_agent': 'UA/2', 'label': 'Live-X'})
            path.write_text('[epic]\nclient_id = 5\n[gog]\n', encoding='utf-8')
            with mock.patch.object(cli_config, 'CONFIG_PATH', path):
                self.assertEqual(cli_config.load_config()['epic_client_id'], '5')


def text_code(text):
    import re
    m = re.search(r'[0-9A-Fa-f]{32}', text)
    return m.group(0).lower()




class HeroicWorld(Home):
    """A Heroic config folder with Epic installs: legendary's installed.json,
    Heroic's per-game config, a prefix, the game folder. Everything made up."""

    def setUp(self):
        super().setUp()
        self.root = Path(tempfile.mkdtemp(prefix='nexus-heroic-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cfg = self.root / 'heroic'
        self.rows = {}

    def game(self, app='Demo', *, title='Demo Game', exe='Game/Bin/game.exe', proton='GE-Proton9-5',
             prefix=True, **rec):
        folder = self.root / 'Games' / title
        (folder / exe).parent.mkdir(parents=True, exist_ok=True)
        (folder / exe).write_bytes(b'MZ')
        pfx = self.root / 'Prefixes' / app
        if prefix:
            (pfx / 'pfx' / 'drive_c').mkdir(parents=True, exist_ok=True)
        self.rows[app] = {'app_name': app, 'title': title, 'version': '1.0',
                          'platform': 'Windows', 'install_path': str(folder), 'executable': exe,
                          'launch_parameters': '-fast -x "a b"', 'is_dlc': False, **rec}
        if prefix:
            (pfx / 'version').write_text('9.0-5 1700000000')
        self.write(f'GamesConfig/{app}.json', {app: {
            'winePrefix': str(pfx), 'wineVersion': {
                'bin': f'/opt/tools/{proton}/proton', 'name': proton,
                'type': 'proton' if proton else 'wine'}}, 'version': 'v0'})
        self.flush()
        return folder, pfx

    def write(self, rel, data):
        path = self.cfg / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def flush(self):
        self.write('legendaryConfig/legendary/installed.json', self.rows)


class Adopt(HeroicWorld):
    def test_heroic_finder_reads_installed_and_prefix(self):
        folder, pfx = self.game()
        self.game('Pre', title='Pre', proton='', prefix=False)
        got = {f.app: f for f in epic.heroic_installs(self.cfg)}
        f = got['Demo']
        self.assertEqual((f.title, f.build, f.by), ('Demo Game', '1.0', 'heroic'))
        self.assertEqual((f.exe, f.install_dir), (folder / 'Game/Bin/game.exe', folder))
        self.assertEqual((f.prefix, f.proton), (pfx / 'pfx', 'GE-Proton9-5'))
        self.assertEqual(f.args, ('-fast', '-x', 'a b'))
        self.assertEqual((got['Pre'].prefix, got['Pre'].proton), (None, None))   # plain wine, no prefix yet

    def test_same_path_ignores_the_extended_prefix(self):
        from nexus.cli import adopt
        self.assertTrue(adopt._same_path('/a/b/', '/a/b'))
        self.assertFalse(adopt._same_path('/a/b', '/a/c'))
        if os.name == 'nt':
            self.assertTrue(adopt._same_path('\\\\?\\C:\\Pfx\\x', 'c:/pfx/x'))

    def test_manifest_gives_the_arguments_when_installed_json_has_none(self):
        from tests import test_epic_content as tec
        self.game(launch_parameters=None)
        del self.rows['Demo']['launch_parameters']
        self.flush()
        man = self.cfg / 'legendaryConfig/legendary/manifests'
        man.mkdir(parents=True)
        (man / 'Demo.manifest').write_bytes(tec.build())
        [f] = epic.heroic_installs(self.cfg)
        self.assertEqual(f.args, ('-fast',))                   # the manifest's LaunchCommand

    def test_malformed_heroic_files_skipped(self):
        self.game()
        self.game('Dlc', title='Dlc', is_dlc=True)
        self.game('Mac', title='Mac', platform='Mac')
        self.game('Out', title='Out', exe='../../escape.exe')
        folder, _ = self.game('NoExe', title='NoExe', exe='gone/none.exe')
        (folder / 'gone/none.exe').unlink()
        self.rows['Odd'] = 'nope'
        self.rows['Bad Name!'] = {'install_path': '/x', 'executable': 'a.exe'}
        self.rows['Short'] = {'app_name': 'Short', 'title': 'Short'}
        self.flush()
        self.write('GamesConfig/Demo.json', '{ not json')                # a torn config
        found = epic.heroic_installs(self.cfg)
        self.assertEqual([f.app for f in found], ['Demo'])
        self.assertEqual((found[0].prefix, found[0].proton), (None, None))
        self.write('legendaryConfig/legendary/installed.json', '[1, 2')
        self.assertEqual(epic.heroic_installs(self.cfg), [])
        self.assertEqual(epic.heroic_installs(self.root / 'none'), [])


class AdoptSync(HeroicWorld):
    """--store-sync epic with Heroic's Epic games around: they are adopted
    where they are, no download, nothing of Heroic's touched."""

    run_cli = Cli.run_cli
    net_of = Cli.__dict__['net_of']

    def setUp(self):
        super().setUp()
        from nexus import features, steamlib
        from nexus.cli import registry
        from tests.patching import patch_cli
        self.base = self.root / 'nexus-games'
        self.reg = self.root / 'games.json'
        self.get = world(routes={})
        self.prepared = []
        put_token()

        def prepare(game_dir, *, debug=False, proton=None):
            from nexus.cli import runner
            self.prepared.append((game_dir, proton))
            return runner.Prefix('wine', proton, 'Wine', {}, game_dir / 'pfx')
        from nexus.cli import runner
        self.ge = Path('/ge/GE-Proton9-5/proton')
        self.protons = {'GE-Proton9-5': self.ge}        # what Nexus has installed
        for p in (mock.patch.object(paths, 'DATA_DIR', self.root / 'data'),
                  mock.patch.object(runner, 'proton_by_name',
                                    lambda name, protons=None: self.protons.get(name)),
                  mock.patch.object(registry, 'REGISTRY_PATH', self.reg),
                  mock.patch.object(steamlib, 'find_heroic_config', lambda: self.cfg),
                  mock.patch.object(features, 'FEATURES', features.FEATURES | {'proton', 'heroic'}),
                  mock.patch.object(net, 'Pool', side_effect=AssertionError('no CDN here')),
                  mock.patch('nexus.saves.load_index', lambda *a, **k: None),   # no manifest fetch (w-248)
                  patch_cli('prepare_prefix', prepare),
                  patch_cli('resolve_umu_gameid', return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def sync(self):
        from nexus.cli import common
        common.use_logger(common.Logger())
        with self.net_of(self.get):
            code, out, err = self.run_cli('--store-sync', 'epic', '--json', '--install-dir',
                                          str(self.base), '--no-steam', '--no-heroic',
                                          '--no-desktop', '--no-artwork')
        return code, out, err

    def games(self):
        return json.loads(self.reg.read_text())['games'] if self.reg.exists() else {}

    def kestrel(self, **rec):
        return self.game('Kestrel', title='Kestrel Run', exe='Bin/Kestrel.exe', **rec)

    def test_sync_adopts_without_download(self):
        folder, pfx = self.kestrel(offline=True)
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        reply = json.loads(out)                             # the reply is all of stdout
        self.assertEqual(reply['adopted'], [{'app': 'Kestrel', 'slug': 'kestrel-run',
                                             'title': 'Kestrel Run', 'by': 'heroic'}])
        e = self.games()['kestrel-run']
        self.assertEqual((e['adopted'], e['store'], e['store_id'], e['store_build']),
                         ('heroic', 'epic', 'Kestrel', '1.0'))
        self.assertEqual(e['exe'], str(folder / 'Bin/Kestrel.exe'))
        self.assertEqual(e['install_dir'], str(folder))
        self.assertEqual(e['epic'], {'ns': 'nskestrel', 'item': 'itemkestrel',
                                     'args': ['-fast', '-x', 'a b'], 'offline': True,
                                     'ot': False})
        link = self.base / 'kestrel-run' / 'pfx'
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), (pfx / 'pfx').resolve())
        self.assertIn('Kestrel.exe', (self.base / 'kestrel-run' / 'launch.sh').read_text())
        self.assertEqual(self.prepared[0][1], self.ge)      # Heroic's own Proton
        # Proton finds the prefix set up (its version file), so it doesn't set it up again
        self.assertEqual((self.base / 'kestrel-run' / 'version').resolve(),
                         (pfx / 'version').resolve())
        for secret in (ACCESS, REFRESH, CODE):
            self.assertNotIn(secret, out + err + self.reg.read_text())

    def test_without_heroics_proton_the_game_stays_heroics(self):
        """A fresh prefix of Nexus's own would hide Heroic's row and the saves
        in Heroic's prefix: the game is not adopted, and the reason is said."""
        folder, pfx = self.kestrel()
        self.protons.clear()                                # Nexus doesn't have GE-Proton9-5
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((json.loads(out)['adopted'], self.games(), self.prepared), ([], {}, []))
        self.assertFalse((self.base / 'kestrel-run').exists())
        self.assertIn("Kestrel Run: not adopted (Heroic runs it with GE-Proton9-5", err)

    def test_without_a_prefix_at_heroic_the_game_gets_its_own(self):
        self.kestrel(prefix=False)
        code, out, err = self.sync()
        self.assertEqual((code, len(json.loads(out)['adopted'])), (0, 1), out + err)
        self.assertFalse((self.base / 'kestrel-run' / 'pfx').is_symlink())
        self.assertFalse((self.base / 'kestrel-run' / 'version').exists())

    def test_adoption_adds_no_steam_shortcut_or_menu_entry(self):
        """Heroic has its own shortcuts; the artwork is still fetched."""
        from nexus.cli import common, install
        self.kestrel()
        common.use_logger(common.Logger())
        with mock.patch.object(install, 'add_steam_shortcut_native') as steam, \
                mock.patch.object(install, 'write_desktop_entry') as desktop, \
                mock.patch.object(install, 'fetch_artwork', return_value=None) as art, \
                mock.patch.object(install, 'steam_is_running', return_value=False), \
                self.net_of(self.get):
            code, out, err = self.run_cli('--store-sync', 'epic', '--json', '--install-dir',
                                          str(self.base))
        self.assertEqual((code, len(json.loads(out)['adopted'])), (0, 1), out + err)
        steam.assert_not_called()
        desktop.assert_not_called()
        art.assert_called_once()
        e = self.games()['kestrel-run']
        self.assertEqual((e.get('steam_appid'), e.get('has_desktop')), (None, False))

    def test_a_missing_folder_keeps_the_entry_a_dropped_record_forgets_it(self):
        folder, pfx = self.kestrel()
        self.sync()
        art = self.root / 'data' / 'artwork' / 'kestrel-run'
        art.mkdir(parents=True)
        moved = folder.with_name('unplugged')
        folder.rename(moved)                                # an unplugged drive
        code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['forgotten']), (0, []), out + err)
        self.assertIn('kestrel-run', self.games())
        self.assertTrue((self.base / 'kestrel-run' / 'launch.sh').is_file())
        self.assertTrue(art.is_dir())
        # a record that stopped parsing is no reason either
        self.rows['Kestrel']['executable'] = '../../x.exe'
        self.flush()
        self.assertEqual(json.loads(self.sync()[1])['forgotten'], [])
        self.assertIn('kestrel-run', self.games())

    def test_the_sync_reply_survives_a_failing_pass(self):
        self.kestrel()
        with mock.patch('nexus.cli.adopt._adopt_one', side_effect=RuntimeError('boom')):
            code, out, err = self.sync()
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['adopted'], [])

    def test_a_failed_adoption_leaves_no_folder_and_a_stub_is_reused(self):
        self.kestrel()
        with mock.patch('nexus.cli.importgame._finish_install', side_effect=RuntimeError('boom')):
            code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted']), (0, []))
        self.assertFalse((self.base / 'kestrel-run').exists())
        self.assertTrue((self.rows and (self.root / 'Prefixes/Kestrel/pfx/drive_c')).is_dir())
        stub = self.base / 'kestrel-run'                    # a stub an old run left
        stub.mkdir()
        (stub / 'launch.sh').write_text('#!/bin/sh\n')
        (stub / 'pfx').symlink_to(self.root / 'Prefixes/Kestrel/pfx')
        self.assertEqual(len(json.loads(self.sync()[1])['adopted']), 1)
        self.assertTrue((self.root / 'Prefixes/Kestrel/pfx/drive_c').is_dir())

    def test_an_unfinished_install_folder_with_a_real_prefix_survives_a_sync(self):
        self.kestrel()
        mine = self.base / 'kestrel-run'                    # a store or repack install, unfinished
        (mine / 'pfx' / 'drive_c').mkdir(parents=True)
        (mine / 'pfx' / 'drive_c' / 'save.dat').write_text('x')
        (mine / '.nexus-incomplete').write_text(json.dumps(
            {'name': 'Kestrel Run', 'slug': 'kestrel-run', 'source': 'epic', 'argv': ['x']}))
        code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted'], self.games()), (0, [], {}), err)
        self.assertTrue((mine / 'pfx' / 'drive_c' / 'save.dat').is_file())
        (mine / '.nexus-incomplete').unlink()                # only a real pfx, no marker at all
        self.sync()
        self.assertTrue((mine / 'pfx' / 'drive_c' / 'save.dat').is_file())

    def test_a_folder_made_during_the_adoption_is_left_alone(self):
        self.kestrel()
        mine = self.base / 'kestrel-run'

        def racer(path, config=None):                       # an install wins the folder
            (path / 'pfx' / 'drive_c').mkdir(parents=True)
            (path / '.nexus-incomplete').write_text(json.dumps({'source': 'epic', 'argv': []}))
            raise FileExistsError(str(path))
        with mock.patch('nexus.cli.importgame.make_game_dir', racer):
            code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted']), (0, []), err)
        self.assertTrue((mine / 'pfx' / 'drive_c').is_dir())

    def test_adoptions_own_half_made_prefix_is_still_cleared(self):
        from nexus.cli import adopt
        folder, _ = self.kestrel()
        mine = self.base / 'kestrel-run'
        (mine / 'pfx').mkdir(parents=True)
        (mine / '.nexus-incomplete').write_text(json.dumps(
            {'name': 'Kestrel Run', 'slug': 'kestrel-run', 'import': str(folder / 'Bin/Kestrel.exe')}))
        self.assertTrue(adopt.is_stub(mine))
        self.assertFalse(adopt.is_stub(mine, folder / 'Bin/Other.exe'))
        self.assertEqual(len(json.loads(self.sync()[1])['adopted']), 1)

    def test_an_own_prefix_adoption_is_forgotten_with_a_save_backup(self):
        self.kestrel(prefix=False)
        self.sync()
        self.rows.pop('Kestrel')
        self.flush()
        from nexus.cli import uninstall
        seen = []
        real = uninstall.cmd_uninstall
        with mock.patch.object(uninstall, 'cmd_uninstall',
                               lambda *a, **k: (seen.append(k), real(*a, **k))[1]):
            self.assertEqual(json.loads(self.sync()[1])['forgotten'], ['kestrel-run'])
        self.assertTrue(seen[0]['save_backup'])

    def uninstall_text(self):
        self.sync()
        with mock.patch('nexus.cli.uninstall._save_lookup',
                        lambda *a, **k: (None, ['x'], None, None)):
            code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        return out

    def test_uninstall_message_says_deleted_for_an_own_prefix(self):
        self.kestrel(prefix=False)
        out = self.uninstall_text()
        self.assertIn("deleted with the rest of the prefix", out)
        self.assertNotIn("stays as it is", out)

    def test_uninstall_message_says_heroics_for_a_linked_prefix(self):
        self.kestrel()
        out = self.uninstall_text()
        self.assertIn("stays as it is", out)

    def test_refresh_relinks_a_moved_prefix_and_keeps_unknown_epic_keys(self):
        folder, pfx = self.kestrel()
        self.sync()
        reg = json.loads(self.reg.read_text())
        reg['games']['kestrel-run']['epic']['future'] = 1
        self.reg.write_text(json.dumps(reg))
        new = self.root / 'Prefixes' / 'Moved'
        (new / 'pfx' / 'drive_c').mkdir(parents=True)
        self.write('GamesConfig/Kestrel.json', {'Kestrel': {'winePrefix': str(new), 'wineVersion': {
            'bin': '/opt/tools/GE-Proton9-5/proton', 'type': 'proton'}}})
        self.rows['Kestrel']['launch_parameters'] = '-other'
        self.flush()
        code, out, err = self.sync()
        self.assertEqual(json.loads(out)['refreshed'], ['kestrel-run'], err)
        link = self.base / 'kestrel-run' / 'pfx'
        from nexus.cli import adopt
        self.assertTrue(adopt._same_path(os.readlink(link), new / 'pfx'))   # Windows adds \\?\
        self.assertTrue((pfx / 'pfx/drive_c').is_dir())     # the old target untouched
        e = self.games()['kestrel-run']['epic']
        self.assertEqual((e['future'], e['args']), (1, ['-other']))

    def test_refresh_follows_heroics_proton_only_to_a_build_nexus_has(self):
        from nexus.cli import storeinstall
        self.kestrel()
        self.sync()
        self.assertEqual(self.games()['kestrel-run']['proton'], 'GE-Proton9-5')
        ge7 = Path('/ge/GE-Proton9-7/proton')
        self.protons['GE-Proton9-7'] = ge7
        pfx = str(self.root / 'Prefixes' / 'Kestrel')

        def heroic_uses(name):
            self.write('GamesConfig/Kestrel.json', {'Kestrel': {'winePrefix': pfx, 'wineVersion': {
                'bin': f'/opt/tools/{name}/proton', 'name': name, 'type': 'proton'}}})
        heroic_uses('GE-Proton9-7')
        with mock.patch.object(storeinstall, '_rewrite_launcher') as rw:
            code, out, err = self.sync()
        self.assertEqual(json.loads(out)['refreshed'], ['kestrel-run'], err)
        self.assertEqual(self.games()['kestrel-run']['proton'], 'GE-Proton9-7')
        rw.assert_called_once_with('kestrel-run')
        # a build Nexus doesn't have: left as it is, never another build, and said why
        heroic_uses('GE-Proton10-1')
        with mock.patch.object(storeinstall, '_rewrite_launcher') as rw:
            code, out, err = self.sync()
        self.assertEqual(json.loads(out)['refreshed'], [], err)
        self.assertEqual(self.games()['kestrel-run']['proton'], 'GE-Proton9-7')
        rw.assert_not_called()
        self.assertIn("now runs it with GE-Proton10-1, which Nexus can't use here", err)

    def test_a_linked_prefix_plays_with_the_recorded_build_first(self):
        from nexus.cli import runner
        self.kestrel()
        self.sync()
        e = self.games()['kestrel-run']
        other = Path('/ge/GE-Proton8-1/proton')
        self.protons['GE-Proton8-1'] = other
        with mock.patch.object(runner, 'list_protons', return_value=self.protons):
            self.assertEqual(runner.resolve_game_proton(e, {'proton': 'GE-Proton8-1'}), self.ge)
            # a game whose prefix is Nexus's own keeps the usual order
            own = {**e, 'wine_prefix': str(self.root)}
            self.assertEqual(runner.resolve_game_proton(own, {'proton': 'GE-Proton8-1'}), other)

    def test_prune_and_uninstall_never_rewrite_heroics_files(self):
        folder, pfx = self.kestrel()
        self.write('sideload_apps/library.json', '{"games": []}')
        self.sync()
        files = [self.cfg / 'sideload_apps/library.json', self.cfg / 'GamesConfig/Kestrel.json']
        before = [p.read_bytes() for p in files]
        with mock.patch('nexus.cli.uninstall.remove_heroic_entry') as rm:
            self.assertEqual(self.uninstall()[0], 0)
        rm.assert_not_called()
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_check_integrity_refuses_an_adopted_game(self):
        self.kestrel()
        self.sync()
        code, out, err = self.run_cli('--check-integrity', 'kestrel-run')
        self.assertEqual(code, 1)
        self.assertIn('Heroic keeps this copy', err)

    def test_prune_drops_a_stale_adopted_entry_and_its_stub_only(self):
        from nexus.cli import doctor
        folder, pfx = self.kestrel()
        self.sync()
        shutil.rmtree(pfx)                                  # the link now dangles
        with mock.patch.object(doctor, 'remove_heroic_entry') as rm, \
                mock.patch.object(doctor, 'game_has_steam_shortcut', return_value=False), \
                mock.patch.object(doctor, '_looks_unmounted', return_value=False), \
                contextlib.redirect_stdout(io.StringIO()):
            doctor.cmd_prune(yes=True, as_json=True)
        rm.assert_not_called()
        self.assertEqual(self.games(), {})
        self.assertFalse((self.base / 'kestrel-run').exists())
        self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())
        from nexus.cli import adopt
        self.assertEqual(adopt.skipped('epic'), set())

    def test_second_sync_is_idempotent(self):
        self.kestrel()
        self.assertEqual(self.sync()[0], 0)
        before = self.reg.read_text()
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        reply = json.loads(out)
        self.assertEqual((reply['adopted'], reply['refreshed'], reply['forgotten']), ([], [], []))
        self.assertEqual(self.reg.read_text(), before)
        self.assertEqual(len(self.prepared), 1)

    def test_heroic_update_refreshes_exe_and_build(self):
        folder, _ = self.kestrel()
        self.sync()
        (folder / 'Bin/Kestrel2.exe').write_bytes(b'MZ')
        self.rows['Kestrel'].update(version='1.1', executable='Bin/Kestrel2.exe',
                                    launch_parameters='-new')
        self.flush()
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)['refreshed'], ['kestrel-run'])
        e = self.games()['kestrel-run']
        self.assertEqual((e['store_build'], e['exe'], e['epic']['args']),
                         ('1.1', str(folder / 'Bin/Kestrel2.exe'), ['-new']))
        self.assertIn('Kestrel2.exe', (self.base / 'kestrel-run' / 'launch.sh').read_text())

    def test_skip_list_respected(self):
        from nexus.cli import adopt
        self.kestrel()
        adopt.skip('epic', 'Kestrel')
        code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted'], self.games()), (0, [], {}))

    def test_a_game_heroic_no_longer_has_is_forgotten_and_its_files_stay(self):
        folder, pfx = self.kestrel()
        self.sync()
        self.assertIn('kestrel-run', self.games())
        self.rows.pop('Kestrel')
        self.flush()
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)['forgotten'], ['kestrel-run'])
        self.assertEqual(self.games(), {})
        self.assertFalse((self.base / 'kestrel-run').exists())
        self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())
        self.assertTrue((pfx / 'pfx/drive_c').is_dir())
        from nexus.cli import adopt
        self.assertEqual(adopt.skipped('epic'), set())      # it may come back

    def uninstall(self):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli('--uninstall', 'kestrel-run', '--yes', '--install-dir', str(self.base),
                            '--no-steam', '--no-heroic')

    def test_uninstall_forgets_and_heroic_keeps_everything(self):
        folder, pfx = self.kestrel()
        self.write('sideload_apps/library.json', '{"games": []}')
        self.sync()
        keep = sorted(str(p.relative_to(self.root)) for p in (self.root / 'Games').rglob('*')) \
            + sorted(str(p.relative_to(self.root)) for p in (self.root / 'Prefixes').rglob('*')) \
            + [(self.cfg / 'sideload_apps/library.json').read_text(),
               (self.cfg / 'legendaryConfig/legendary/installed.json').read_text()]
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.games(), {})
        self.assertFalse((self.base / 'kestrel-run').exists())       # Nexus's folder and the link
        after = sorted(str(p.relative_to(self.root)) for p in (self.root / 'Games').rglob('*')) \
            + sorted(str(p.relative_to(self.root)) for p in (self.root / 'Prefixes').rglob('*')) \
            + [(self.cfg / 'sideload_apps/library.json').read_text(),
               (self.cfg / 'legendaryConfig/legendary/installed.json').read_text()]
        self.assertEqual(after, keep)
        self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())
        self.assertTrue((pfx / 'pfx/drive_c').is_dir())
        from nexus.cli import adopt
        self.assertEqual(adopt.skipped('epic'), {'Kestrel'})
        code, out, err = self.sync()                                 # not adopted again
        self.assertEqual((code, json.loads(out)['adopted'], self.games()), (0, [], {}))

    def test_library_row_says_heroic_keeps_it(self):
        folder, pfx = self.kestrel()
        self.sync()
        with mock.patch('nexus.cli.manage._read_compat_mapping', return_value={}):
            code, out, err = self.run_cli('--library', '--json', '--install-dir', str(self.base))
        self.assertEqual(code, 0, err)
        row = next(g for g in json.loads(out)['games'] if g.get('store_id') == 'Kestrel')
        self.assertEqual((row['managed_by'], row['owned_dir'], row['prefix_theirs']),
                         ('heroic', False, True))
        self.assertNotIn('store_spec', row)
        self.assertNotIn('store_update', row)

    def test_nexus_own_install_and_taken_folders_are_left_alone(self):
        self.kestrel()
        self.base.mkdir()
        (self.base / 'kestrel-run').mkdir()                 # the name is taken
        (self.base / 'kestrel-run' / 'mine.txt').write_text('x')
        code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted'], self.games()), (0, [], {}))
        (self.base / 'kestrel-run' / 'mine.txt').unlink()
        (self.base / 'kestrel-run').rmdir()
        self.reg.write_text(json.dumps({'games': {'k': {
            'slug': 'k', 'store': 'epic', 'store_id': 'Kestrel'}}}))
        code, out, err = self.sync()
        self.assertEqual(json.loads(out)['adopted'], [])    # Nexus installed that one itself

    def test_heroic_folder_that_is_nexus_folder_is_not_adopted(self):
        folder, _ = self.game('Kestrel', title='kestrel-run', exe='Bin/Kestrel.exe')
        self.base = folder.parent                           # Nexus's folder would be Heroic's
        code, out, err = self.sync()
        self.assertEqual((code, json.loads(out)['adopted']), (0, []))
        self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())

    def test_no_heroic_nothing_happens(self):
        code, out, err = self.sync()                        # no installed.json at all
        self.assertEqual((code, json.loads(out)['adopted']), (0, []))


class EglAdopt(Home):
    """--store-sync epic on the Windows edition with the Epic Games Launcher's
    games around (w-234): registered where they are, no download, nothing of
    the launcher's touched."""

    run_cli = Cli.run_cli
    net_of = Cli.__dict__['net_of']
    sync = AdoptSync.sync
    games = AdoptSync.games

    def setUp(self):
        super().setUp()
        import json as _json
        from nexus import features
        from nexus.cli import registry
        self.root = Path(tempfile.mkdtemp(prefix='nexus-egl-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.base = self.root / 'Games'
        self.reg = self.root / 'games.json'
        self.get = world(routes={})
        put_token()
        self.manifests = self.root / 'Manifests'
        self.manifests.mkdir()
        self.dat = self.root / 'LauncherInstalled.dat'
        self.listed = []
        for p in (mock.patch.object(paths, 'DATA_DIR', self.root / 'data'),
                  mock.patch.object(registry, 'REGISTRY_PATH', self.reg),
                  mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS)),
                  mock.patch.object(epic, 'default_manifests', lambda: self.manifests),
                  mock.patch.object(epic, 'default_dat', lambda: self.dat),
                  mock.patch.object(net, 'Pool', side_effect=AssertionError('no CDN here'))):
            p.start()
            self.addCleanup(p.stop)
        self.json = _json

    def install(self, app='Kestrel', *, folder=None, **kw):
        """An install of the launcher's: folder, program, manifest, dat entry."""
        folder = folder or self.root / 'Epic Games' / app
        (folder / 'Bin').mkdir(parents=True, exist_ok=True)
        (folder / 'Bin' / 'Kestrel.exe').write_bytes(b'MZ')
        rec = {'bIsIncompleteInstall': False, 'DisplayName': 'Kestrel Run',
               'InstallLocation': str(folder), 'LaunchExecutable': 'Bin/Kestrel.exe',
               'LaunchCommand': '-fast', 'AppName': app, 'MainGameAppName': app,
               'AppVersionString': '1.2.0', 'CatalogNamespace': 'nskestrel',
               'CatalogItemId': 'itemkestrel', **kw}
        (self.manifests / f'{app}.item').write_text(self.json.dumps(rec))
        self.listed = [r for r in self.listed if r['AppName'] != app] + [
            {'InstallLocation': str(folder), 'AppName': app}]
        self.dat.write_text(self.json.dumps({'InstallationList': self.listed}))
        return folder

    def tree(self, folder):
        return sorted((str(p.relative_to(folder)), p.read_bytes())
                      for p in folder.rglob('*') if p.is_file())

    def test_sync_adopts_egl_without_download(self):
        folder = self.install()
        before = self.tree(folder), self.tree(self.manifests)
        code, out, err = self.sync()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)['adopted'], [{'app': 'Kestrel', 'slug': 'kestrel-run',
                                                       'title': 'Kestrel Run', 'by': 'egl'}])
        e = self.games()['kestrel-run']
        self.assertEqual((e['adopted'], e['store'], e['store_id'], e['store_build'], e['platform']),
                         ('egl', 'epic', 'Kestrel', '1.2.0', 'windows'))
        self.assertEqual((e['exe'], e['install_dir']), (str(folder / 'Bin/Kestrel.exe'), str(folder)))
        self.assertIsNone(e['uninstaller'])
        self.assertFalse(e.get('wine_prefix'))
        self.assertEqual((e['epic']['ns'], e['epic']['item'], e['epic']['args']),
                         ('nskestrel', 'itemkestrel', ['-fast']))
        self.assertFalse((self.base / 'kestrel-run').exists())      # nothing of Nexus's own
        self.assertEqual((self.tree(folder), self.tree(self.manifests)), before)
        for secret in (ACCESS, REFRESH, CODE):
            self.assertNotIn(secret, out + err + self.reg.read_text())
        # launched through Epic's sign-in, not the launcher
        self.assertEqual(epic.launch_args.__module__, 'nexus.sources.epic')
        from nexus import sources
        self.assertTrue(sources.needs_store_auth(e))
        self.assertEqual(sources.launcher_name('egl'), 'Epic Games Launcher')
        # forgotten only when the launcher stops listing it
        self.dat.write_text(self.json.dumps({'InstallationList': []}))
        code, out, err = self.sync()
        self.assertEqual(json.loads(out)['forgotten'], ['kestrel-run'], err)
        self.assertEqual((self.tree(folder), self.games()), (before[0], {}))

    def test_uninstall_only_forgets_and_remembers(self):
        folder = self.install()
        self.sync()
        before = self.tree(folder)
        from nexus.cli import common
        common.use_logger(common.Logger())
        code, out, err = self.run_cli('--uninstall', 'kestrel-run', '--yes', '--install-dir',
                                      str(self.base), '--no-steam')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.tree(folder), self.games()), (before, {}))
        self.assertEqual(json.loads(self.sync()[1])['adopted'], [])      # not brought back

    def test_an_unrelated_base_slug_folder_is_never_touched(self):
        """Adopt, uninstall and forget own nothing on the Windows edition: a
        folder at <base>\\<slug> (a real one, or a link into the launcher's
        folder) is left alone."""
        folder = self.install()
        mine = self.base / 'kestrel-run'
        mine.mkdir(parents=True)
        (mine / 'keep.txt').write_text('x')
        from nexus.cli import common
        for how in ('uninstall', 'forget'):
            with self.subTest(how):
                self.assertEqual(len(json.loads(self.sync()[1])['adopted']), 1)
                if how == 'uninstall':
                    common.use_logger(common.Logger())
                    self.run_cli('--uninstall', 'kestrel-run', '--yes', '--install-dir',
                                 str(self.base), '--no-steam')
                else:
                    self.dat.write_text(self.json.dumps({'InstallationList': []}))
                    self.sync()
                    self.install()
                self.assertEqual(self.games(), {})
                self.assertEqual((mine / 'keep.txt').read_text(), 'x')
                self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())
                from nexus.cli import adopt
                if how == 'uninstall':
                    adopt.skip_path('epic').unlink()
        # a link to the launcher's own folder at <base>\<slug>
        import shutil as _sh
        _sh.rmtree(mine)
        mine.symlink_to(folder, target_is_directory=True)
        self.sync()
        common.use_logger(common.Logger())
        self.run_cli('--uninstall', 'kestrel-run', '--yes', '--install-dir', str(self.base),
                     '--no-steam')
        self.assertTrue((folder / 'Bin/Kestrel.exe').is_file())

    def test_egl_row_shows_once(self):
        from nexus.cli import manage
        adopted = {'slug': 'kestrel-run', 'source': 'nexus', 'adopted': 'egl', 'store': 'epic',
                   'store_id': 'Kestrel'}
        rows = [{'slug': 'epic-Kestrel', 'source': 'epic', 'app_name': 'Kestrel'},
                {'slug': 'epic-Other', 'source': 'epic', 'app_name': 'Other'}]
        got = manage.hide_adopted(rows, [adopted])
        self.assertEqual([g['app_name'] for g in got], ['Other'])
        self.assertEqual(manage.hide_adopted(rows, [{**adopted, 'adopted': None}]), rows)


if __name__ == '__main__':
    unittest.main()
