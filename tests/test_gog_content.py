"""GOG's content system (w-205): builds, manifests, depots, secure links
and dependencies turned into depot.Manifests. Everything is faked (no
network); every id, hash and token here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from nexus import depot, net
from nexus.sources import gog, gog_content as gc
from tests.test_gog import Home, signed_in

FIX = Path(__file__).resolve().parent / 'fixtures' / 'sources' / 'gog' / 'content'
CONTENT = 'https://content-system.gog.com'
META = 'https://gog-cdn-fastly.gog.com/content-system/v2/meta'


def fx(name):
    return json.loads((FIX / name).read_text(encoding='utf-8'))


def z(obj):
    """GOG's manifest encoding: zlib over JSON."""
    return zlib.compress(json.dumps(obj).encode())


def meta(h):
    return f'{META}/{h[:2]}/{h[2:4]}/{h}'


class FakeGet:
    """net.get's stand-in: answers by URL (the whole thing, or without the
    query), remembers every call. A route may be bytes, a dict (JSON), an
    Exception to raise, or a function(url) -> any of those. '*' answers
    what nothing else does."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []                       # (url, headers, secret)
        self.lock = threading.Lock()

    def __call__(self, url, timeout=20, headers=None, limit=32 << 20, secret=False):
        with self.lock:
            self.calls.append((url, dict(headers or {}), secret))
        route = self.routes.get(url, self.routes.get(url.split('?')[0], self.routes.get('*')))
        if route is None:
            raise AssertionError(f"unexpected request {urlsplit(url).path}")
        if callable(route):
            route = route(url)
        if isinstance(route, Exception):
            raise route
        return route if isinstance(route, bytes) else json.dumps(route).encode()

    def urls(self, part=''):
        return [u for u, _, _ in self.calls if part in u]


def status(code):
    return net.NetError(f"https://x.example/secret?token=fake-token: HTTP {code}", code)


class Content(Home):
    def setUp(self):
        super().setUp()
        signed_in(self)

    def assertClean(self, e):
        """A GogError that carries nothing of the request that failed."""
        self.assertIsInstance(e, gog.GogError)
        self.assertIsNone(e.__cause__)
        self.assertTrue(e.__context__ is None or e.__suppress_context__)
        text = str(e)
        for secret in ('?', 'token', 'fake-', 'http', '/aa/', 'content-system'):
            self.assertNotIn(secret, text)


BUILDS = f'{CONTENT}/products/1000002/os/windows/builds'


class Builds(Content):
    def test_pick_newest_public_gen2(self):
        get = FakeGet({BUILDS: fx('builds_1000002.json')})
        items = gc.builds('1000002', get=get)
        self.assertEqual(len(items), 4)
        self.assertEqual(gc.pick_build(items)['build_id'], '4444')
        self.assertEqual(gc.pick_build(items, '3333')['version_name'], '2.53')
        self.assertIsNone(gc.pick_build(items, '1111'))          # generation 1
        self.assertIsNone(gc.pick_build(items, 'nope'))
        self.assertIn('generation=2', get.urls()[0])

    def test_gen1_only_is_none(self):
        get = FakeGet({f'{CONTENT}/products/1000009/os/windows/builds':
                       fx('builds_gen1_only_1000009.json')})
        items = gc.builds('1000009', get=get)
        self.assertEqual(len(items), 1)
        self.assertIsNone(gc.pick_build(items))
        self.assertIsNone(gc.pick_build([]))

    def test_latest_newest_public_gen2(self):
        get = FakeGet({BUILDS: fx('builds_1000002.json')})
        self.assertEqual(gc.latest('1000002', get=get), {'build': '4444', 'version': '2.54'})
        self.assertEqual(len(get.calls), 1)                       # the build list, nothing more
        old = f'{CONTENT}/products/1000009/os/windows/builds'
        self.assertIsNone(gc.latest('1000009', get=FakeGet({old: fx('builds_gen1_only_1000009.json')})))
        self.assertIsNone(gc.latest('1000002', 'linux', get=FakeGet(
            {PRODUCT: {'id': 1000002, 'downloads': {'installers': []}}})))
        with self.assertRaises(gog.GogError) as cm:
            gc.latest('1000002', get=FakeGet({BUILDS: status(500)}))
        self.assertClean(cm.exception)

    def test_linux_404_is_empty(self):
        get = FakeGet({f'{CONTENT}/products/1000002/os/linux/builds': status(404)})
        self.assertEqual(gc.builds('1000002', 'linux', get=get), [])

    def test_bearer_only_to_content_system(self):
        get = FakeGet({BUILDS: fx('builds_1000002.json')})
        gc.builds('1000002', get=get)
        url, headers, _ = get.calls[0]
        self.assertEqual(headers, {'Authorization': 'Bearer fake-access-LIVE-2222'})
        self.assertEqual(urlsplit(url).hostname, 'content-system.gog.com')

    def test_bad_id_is_refused_before_any_request(self):
        get = FakeGet()
        for bad in ('', 'abc', '12/../3', '1 2'):
            with self.subTest(bad=bad), self.assertRaises(gog.GogError):
                gc.builds(bad, get=get)
        self.assertEqual(get.calls, [])


class Manifests(Content):
    def test_zlib_or_plain_json(self):
        h = '0a' * 16
        want = {'depot': {'items': []}}
        for body in (z(want), json.dumps(want).encode()):
            with self.subTest(plain=body[:1] == b'{'):
                get = FakeGet({meta(h): body})
                self.assertEqual(gc.manifest(h, get=get), want)

    def test_meta_url_from_hash(self):
        h = '0a1b' + 'c' * 28
        get = FakeGet({meta(h): z({}), f'{gc.DEPS_META}/0a/1b/{h}': z({'deps': 1})})
        gc.manifest(h, get=get)
        self.assertEqual(gc.manifest(h, get=get, deps=True), {'deps': 1})
        self.assertEqual(get.urls(), [meta(h), f'{gc.DEPS_META}/0a/1b/{h}'])
        # a build's `link` is a full address on GOG's own CDN
        link = meta('f' * 32)
        self.assertEqual(gc.manifest(link, get=FakeGet({link: z({'a': 1})})), {'a': 1})

    def test_no_token_goes_to_the_cdn(self):
        h = '0a' * 16
        get = FakeGet({meta(h): z({})})
        gc.manifest(h, get=get)
        self.assertEqual(get.calls[0][1], {})

    def test_bad_hash_refused(self):
        get = FakeGet()
        for bad in ('', '../etc/passwd', 'ABCDEF' * 5 + 'AB', '0a' * 15, '0a' * 17,
                    'http://gog-cdn-fastly.gog.com/x',
                    'https://evil.example/meta/aa/bb/' + '0a' * 16,
                    'https://gog.com.evil.example/x'):
            with self.subTest(bad=bad), self.assertRaises(gog.GogError) as cm:
                gc.manifest(bad, get=get)
            self.assertEqual(cm.exception.kind, 'manifest')
        self.assertEqual(get.calls, [])

    def test_garbage_is_gogerror(self):
        h = '0a' * 16
        bomb = zlib.compress(b'{"a":"' + b'x' * (gc.MANIFEST_MAX + 10) + b'"}')
        for body in (b'not json at all', zlib.compress(b'not json'), b'', bomb[:20], bomb):
            with self.subTest(body=body[:12]), self.assertRaises(gog.GogError) as cm:
                gc.manifest(h, get=FakeGet({meta(h): body}))
            self.assertEqual(cm.exception.kind, 'manifest')
            self.assertClean(cm.exception)


def langs(depots):
    return [d['languages'] for d in depots]


class Depots(Content):
    def test_star_plus_english_base_only(self):
        build = fx('build_1000003.json')
        got, used = gc.depots(build)
        self.assertEqual(used, 'en-US')
        self.assertEqual(sorted(d['size'] for d in got),
                         sorted([449920079, 327929896, 545940114, 498, 1873, 2652, 357868]))
        self.assertTrue(all(d['productId'] == '1000003' for d in got))     # not the DLC's
        self.assertNotIn(5607, [d['size'] for d in got])                    # not the offline depot

    def test_pop_english_size(self):
        got, _ = gc.depots(fx('build_1000003.json'), 'en-US')
        self.assertEqual(sum(d['size'] for d in got), 1_324_152_980)

    def test_lang_falls_back_to_en_us(self):
        build = fx('build_1000003.json')
        got, used = gc.depots(build, 'fr-FR')
        self.assertEqual(used, 'fr-FR')
        self.assertIn(540839494, [d['size'] for d in got])
        got, used = gc.depots(build, 'pl-PL')                  # no Polish depot
        self.assertEqual(used, 'en-US')
        self.assertIn(545940114, [d['size'] for d in got])
        # a game with only '*' depots has no language to fall back from
        got, used = gc.depots({'baseProductId': '1', 'depots': [
            {'productId': '1', 'languages': ['*'], 'size': 5, 'manifest': 'm'}]}, 'pl-PL')
        self.assertEqual((len(got), used), (1, 'pl-PL'))

    def test_bitness_64_over_32(self):
        def d(size, bits):
            return {'productId': '1', 'languages': ['en-US'], 'size': size, 'manifest': 'm',
                    'osBitness': bits}
        build = {'baseProductId': '1', 'depots': [d(32, ['32']), d(64, ['64']), d(3, None)]}
        build['depots'][2].pop('osBitness')
        self.assertEqual([x['size'] for x in gc.depots(build)[0]], [64, 3])
        self.assertEqual([x['size'] for x in gc.depots(build, bitness='32')[0]], [32, 3])
        only32 = {'baseProductId': '1', 'depots': [d(32, ['32'])]}
        self.assertEqual([x['size'] for x in gc.depots(only32)[0]], [32])   # better than nothing

    def test_odd_builds_are_gogerror(self):
        for bad in ({}, {'baseProductId': '1'}, {'baseProductId': '1', 'depots': 'x'},
                    {'baseProductId': '1', 'depots': [{'productId': '1', 'languages': ['*']}]}):
            with self.subTest(bad=bad), self.assertRaises(gog.GogError) as cm:
                gc.depots(bad)
            self.assertEqual(cm.exception.kind, 'manifest')


def h(n):
    return f'{n:02x}' * 16


def by_path(manifest):
    return {e.path: e for e in manifest.entries}


class Entries(Content):
    def content(self, *names):
        return gc.entries([fx(n) for n in names], '4444')

    def test_chunks_parts_hashes(self):
        c = self.content('depot_1000002_main.json')
        self.assertEqual(c.game.build, '4444')
        exe = by_path(c.game)['bin/game.exe']
        self.assertEqual((exe.kind, exe.size, exe.exec), ('file', 1500, True))
        self.assertEqual((exe.md5, exe.sha256), (h(0x50), '5' * 64))
        self.assertEqual(exe.parts, (depot.Part(h(1), 0, 1000), depot.Part(h(2), 1000, 500)))
        self.assertEqual(c.game.chunks[h(2)],
                         depot.Chunk(h(2), 500, 300, md5=h(0x42), cmd5=h(2)))
        pak = by_path(c.game)['data/level1.pak']
        self.assertEqual((pak.size, pak.exec, pak.md5), (1400, False, None))

    def test_sfc_files_cut_from_container(self):
        game = self.content('depot_1000002_main.json').game
        readme, notes = by_path(game)['readme.txt'], by_path(game)['data/notes.txt']
        self.assertEqual(readme.parts, (depot.Part(h(6), 0, 40, skip=0),))
        self.assertEqual(notes.parts, (depot.Part(h(6), 0, 60, skip=40),))
        self.assertEqual((readme.size, notes.size), (40, 60))
        self.assertIn(h(6), game.chunks)
        self.assertNotIn(h(4), game.chunks)          # their own one-chunk copies are ignored
        self.assertNotIn(h(5), game.chunks)
        self.assertEqual(depot.plan(game, self.tmp / 'x').download,
                         sum(game.chunks[k].csize for k in (h(1), h(2), h(3), h(6))))

    def test_support_split(self):
        c = self.content('depot_1000002_main.json', 'depot_1000002_support.json')
        self.assertEqual(list(by_path(c.support)), ['support/vcredist.exe'])
        self.assertTrue(by_path(c.support)['support/vcredist.exe'].exec)
        self.assertNotIn('support/vcredist.exe', by_path(c.game))
        self.assertEqual(set(c.support.chunks), {h(9)})
        self.assertEqual(c.support.build, '4444')

    def test_backslash_and_slash_same_path(self):
        def depot_of(*paths):
            return {'depot': {'items': [{'type': 'DepotFile', 'path': p, 'chunks': [
                {'compressedMd5': h(i + 1), 'compressedSize': 2, 'md5': h(i + 9), 'size': 3}]}
                for i, p in enumerate(paths)]}}
        # the same file by two spellings, the later depot's wins (a patch over a base)
        first = depot_of('Data\\Maps/One.bin')
        second = {'depot': {'items': [{
            'type': 'DepotFile', 'path': 'data/maps\\one.BIN',
            'chunks': [{'compressedMd5': h(0x70), 'compressedSize': 9, 'md5': h(0x71),
                        'size': 11}]}]}}
        game = gc.entries([first, second], 'b').game
        self.assertEqual([(e.path, e.size) for e in game.entries], [('data/maps/one.BIN', 11)])
        self.assertEqual(set(game.chunks), {h(0x70)})      # the replaced file's chunk isn't fetched
        depot.plan(game, self.tmp / 'x')                      # the engine takes it

    def test_dir_and_link(self):
        game = self.content('depot_1000002_main.json').game
        self.assertEqual((by_path(game)['saves'].kind, by_path(game)['saves'].parts), ('dir', ()))
        link = by_path(game)['bin/current.exe']
        self.assertEqual((link.kind, link.target), ('link', 'game.exe'))

    def test_unsafe_path_is_gogerror(self):
        for path in ('..\\evil.dll', 'a/../../b', 'C:\\x.dll', '/abs/x', 'con.txt',
                     '.nexus/depot.json'):
            d = {'depot': {'items': [{'type': 'DepotFile', 'path': path, 'chunks': []}]}}
            with self.subTest(path=path), self.assertRaises(gog.GogError) as cm:
                gc.entries([d], 'b')
            self.assertEqual(cm.exception.kind, 'manifest')
            self.assertNotIn(path, str(cm.exception))

    def test_sfc_without_container_is_gogerror(self):
        d = {'depot': {'items': [{'type': 'DepotFile', 'path': 'a.txt',
                                  'sfcRef': {'offset': 0, 'size': 3}, 'chunks': []}]}}
        with self.assertRaises(gog.GogError) as cm:
            gc.entries([d], 'b')
        self.assertEqual(cm.exception.kind, 'manifest')

    def test_round_trip_through_depot(self):
        """A GOG-shaped depot with real hashes, installed by the real engine
        from an in-memory 'CDN', byte for byte."""
        import hashlib
        big = bytes(range(256)) * 20                           # 5120 bytes, two chunks
        small = {'a.txt': b'alpha ' * 5, 'sub\\b.txt': b'bravo ' * 7}
        wire = {}

        def chunk(raw):
            packed = zlib.compress(raw)
            key = hashlib.md5(packed).hexdigest()
            wire[key] = packed
            return {'compressedMd5': key, 'compressedSize': len(packed),
                    'md5': hashlib.md5(raw).hexdigest(), 'size': len(raw)}

        items = [{'type': 'DepotFile', 'path': 'bin\\big.bin',
                  'chunks': [chunk(big[:3000]), chunk(big[3000:])],
                  'md5': hashlib.md5(big).hexdigest(), 'flags': ['executable']},
                 {'type': 'DepotDirectory', 'path': 'empty\\'}]
        container, offset = b'', 0
        for name, raw in small.items():
            items.append({'type': 'DepotFile', 'path': name, 'chunks': [chunk(raw)],
                          'sfcRef': {'offset': offset, 'size': len(raw)}})
            container += raw
            offset += len(raw)
        sfc = chunk(container)
        body = {'depot': {'items': items, 'smallFilesContainer': {'chunks': [sfc]}}}
        game = gc.entries([body], 'b').game
        wanted = {'bin/big.bin': big, 'a.txt': small['a.txt'], 'sub/b.txt': small['sub\\b.txt']}
        dest = self.tmp / 'game'
        plan = depot.plan(game, dest)
        self.assertEqual(plan.write, sum(map(len, wanted.values())))
        fetched = []
        depot.run(plan, lambda c: (fetched.append(c.key), wire[c.key])[1], workers=2)
        for rel, data in wanted.items():
            self.assertEqual((dest / rel).read_bytes(), data)
        self.assertTrue((dest / 'empty').is_dir())
        self.assertEqual(depot.verify(dest, game), [])
        self.assertIn(sfc['compressedMd5'], fetched)            # the container comes once, for both
        self.assertEqual(fetched.count(sfc['compressedMd5']), 1)


SECURE = f'{CONTENT}/products/1000002/secure_link'
KEY = 'ab' + 'cd' + 'e' * 28
FASTLY = ('https://gog-cdn-fastly.gog.com/token=nva=1796497146~dirs=4~token=fake-token-fastly'
          f'/content-system/v2/store/1000002/ab/cd/{KEY}')
EXPIRES = 1796497146
GCORE = 'https://gog-cdn.gcdn.co/content-system/v2/store/1000002/ab/cd/' + KEY
DEPS_STORE = 'https://gog-cdn-fastly.gog.com/content-system/v2/dependencies/store/ab/cd/'


def secure(**changes):
    """secure_link.json with `changes` applied to the fastly endpoint's parameters
    (or, with `fastly=` / `gcore=`, to the endpoint itself)."""
    data = fx('secure_link.json')
    for u in data['urls']:
        u['parameters'].update(changes.get('params', {}) if u['endpoint_name'] == 'fastly' else {})
        u.update(changes.get(u['endpoint_name'], {}))
    return data


class Links(Content):
    def link(self, routes, *, now=lambda: EXPIRES - 7200, kind='secure', pid='1000002'):
        self.get = FakeGet(routes)
        return gc.Link(kind, pid if kind == 'secure' else None, get=self.get, now=now)

    def chunks_fetched(self):
        return [u for u in self.get.urls() if '/ab/cd/' in u]

    def test_order_priority_fallback_last(self):
        link = self.link({SECURE: fx('secure_link.json')})
        self.assertEqual(link.names(), ['fastly', 'gcore'])      # the file lists gcore first
        both = secure(gcore={'fallback_only': False, 'priority': 99})
        self.assertEqual(self.link({SECURE: both}).names(), ['gcore', 'fastly'])
        old = secure(gcore={'supports_generation': [1]})         # no generation 2: not used
        self.assertEqual(self.link({SECURE: old}).names(), ['fastly'])
        odd = secure(fastly={'url_format': '{base_url}/{nothing_like_this}'})
        self.assertEqual(self.link({SECURE: odd}).names(), ['gcore'])

    def test_url_filled_from_parameters(self):
        link = self.link({SECURE: fx('secure_link.json'), FASTLY: b'chunk-bytes'})
        self.assertEqual(link.fetch(KEY, 100), b'chunk-bytes')
        url, headers, secret = self.get.calls[-1]
        self.assertEqual((url, headers, secret), (FASTLY, {}, True))      # no token header, secret
        # the Authorization header only went to content-system, for the link itself
        first = self.get.calls[0]
        self.assertEqual(urlsplit(first[0]).hostname, 'content-system.gog.com')
        self.assertEqual(first[1], {'Authorization': 'Bearer fake-access-LIVE-2222'})
        gcore = self.link({SECURE: secure(gcore={'fallback_only': False, 'priority': 99}),
                           GCORE: b'g'})
        self.assertEqual(gcore.fetch(KEY, 100), b'g')
        self.assertEqual(self.get.calls[-1][0], GCORE + '?wsSecret=fake-token-gcore&wsTime=6b145efa'
                         '&prefix=/content-system/v2/store/1000002/')
        for bad in ('', '../../x', 'xyz', KEY.upper()):
            with self.assertRaises(gog.GogError):
                link.fetch(bad, 100)

    def test_open_link_for_dependencies(self):
        link = self.link({f'{CONTENT}/open_link': fx('open_link.json'),
                          DEPS_STORE + KEY: b'dep'}, kind='open')
        self.assertEqual(link.fetch(KEY, 10), b'dep')
        self.assertIn('path=/dependencies/store/', self.get.calls[0][0])

    def test_repr_hides_everything(self):
        link = self.link({SECURE: fx('secure_link.json')})
        for text in (repr(link), str(link)):
            self.assertNotIn('fake-token', text)
            self.assertNotIn('http', text)

    def test_renew_under_one_hour(self):
        fresh = secure(params={'token': 'fake-token-NEW', 'expires_at': EXPIRES + 20000})
        answers = [fx('secure_link.json'), fresh]
        link = self.link({SECURE: lambda url: answers.pop(0), '*': b'x'},
                         now=lambda: EXPIRES - 1800)             # half an hour left
        self.assertEqual(len(self.get.urls('secure_link')), 1)
        link.fetch(KEY, 10)
        self.assertEqual(len(self.get.urls('secure_link')), 2)
        self.assertIn('token=fake-token-NEW', self.chunks_fetched()[0])
        link.fetch(KEY, 10)                                       # the new one is good for hours
        self.assertEqual(len(self.get.urls('secure_link')), 2)

    def test_still_short_after_renewal_does_not_loop(self):
        link = self.link({SECURE: fx('secure_link.json'), '*': b'x'}, now=lambda: EXPIRES - 60)
        for _ in range(3):
            link.fetch(KEY, 10)
        self.assertEqual(len(self.get.urls('secure_link')), 2)

    def test_403_renews_once_then_raises_secret_error(self):
        link = self.link({SECURE: fx('secure_link.json'), FASTLY: status(403)})
        with self.assertRaises(net.NetError) as cm:
            link.fetch(KEY, 10)
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(len(self.get.urls('secure_link')), 2)    # the link, and one renewal
        self.assertEqual(len(self.chunks_fetched()), 2)           # before and after it
        # a 401 that the renewal fixes
        answers = [status(401), b'fine']
        link = self.link({SECURE: fx('secure_link.json'), FASTLY: lambda url: answers.pop(0)})
        self.assertEqual(link.fetch(KEY, 10), b'fine')

    def test_failed_renewal_is_final_for_the_engine(self):
        answers = [fx('secure_link.json'), status(401)]
        link = self.link({SECURE: lambda url: answers.pop(0), FASTLY: status(403)})
        chunk = depot.Chunk(KEY, 1, 1)
        manifest = depot.Manifest('b', (depot.Entry('a', size=1, parts=(depot.Part(KEY, 0, 1),)),),
                                  {KEY: chunk})
        plan = depot.plan(manifest, self.tmp / 'g')
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(plan, lambda c: link.fetch(c.key, 1), workers=1)
        self.assertEqual(cm.exception.kind, 'auth')
        self.assertNotIn('fake-', str(cm.exception))

    def test_failed_timed_renewal_waits_before_trying_again(self):
        clock = [EXPIRES - 1800]
        calls = []

        def secure_link(url):
            calls.append(clock[0])
            if len(calls) == 1:
                return fx('secure_link.json')
            return status(500)
        link = self.link({SECURE: secure_link, '*': b'x'}, now=lambda: clock[0])
        for _ in range(5):
            self.assertEqual(link.fetch(KEY, 10), b'x')       # the old links still serve
        self.assertEqual(len(calls), 2)                        # one try, not five
        clock[0] += gc.RENEW_GAP
        link.fetch(KEY, 10)
        self.assertEqual(len(calls), 3)

    def test_odd_expiry_and_formats(self):
        for stamp in (str(EXPIRES), float(EXPIRES)):
            link = self.link({SECURE: secure(params={'expires_at': stamp})})
            self.assertEqual(link._expires, EXPIRES)
        bad = secure(fastly={'url_format': '{base_url!r}/{path:>{token}}'})
        self.assertEqual(self.link({SECURE: bad}).names(), ['gcore'])

    def test_chunk_errors_are_requested_secret(self):
        link = self.link({SECURE: fx('secure_link.json'), FASTLY: status(500)})
        with self.assertRaises(net.NetError):
            link.fetch(KEY, 10)
        self.assertTrue(all(secret for u, _, secret in self.get.calls if '/ab/cd/' in u))

    def test_fallback_after_max_fails(self):
        data = secure(fastly={'max_fails': 2})
        link = self.link({SECURE: data, FASTLY: status(500), GCORE: b'from gcore'})
        for _ in range(2):
            with self.assertRaises(net.NetError):
                link.fetch(KEY, 10)
        self.assertEqual(link.fetch(KEY, 10), b'from gcore')
        self.assertEqual(len(self.chunks_fetched()), 3)
        # a success clears the count
        outcomes = [status(500), b'ok', status(500), b'ok2']
        link = self.link({SECURE: data, FASTLY: lambda url: outcomes.pop(0), GCORE: b'from gcore'})
        for want in (None, b'ok', None, b'ok2'):
            if want is None:
                with self.assertRaises(net.NetError):
                    link.fetch(KEY, 10)
            else:
                self.assertEqual(link.fetch(KEY, 10), want)

    def test_threads_share_one_renewal(self):
        fresh = secure(params={'expires_at': EXPIRES + 20000})
        answers = [fx('secure_link.json'), fresh]
        lock = threading.Lock()

        def next_link(url):
            with lock:
                return answers.pop(0)

        link = self.link({SECURE: next_link, '*': b'x'}, now=lambda: EXPIRES - 1800)
        out = []

        def work():
            out.append(link.fetch(KEY, 10))
        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(out, [b'x'] * 8)
        self.assertEqual(len(self.get.urls('secure_link')), 2)

    def test_expired_links_renewed_once_across_threads(self):
        """Eight chunks all get 403 at the expiry: one renewal, not eight."""
        fresh = secure(params={'token': 'fake-token-NEW', 'expires_at': EXPIRES + 20000})
        answers = [fx('secure_link.json'), fresh]
        lock = threading.Lock()

        def next_link(url):
            with lock:
                return answers.pop(0)

        def chunk(url):
            return status(403) if 'fake-token-NEW' not in url else b'ok'
        link = self.link({SECURE: next_link, '*': chunk})
        out = []
        threads = [threading.Thread(target=lambda: out.append(link.fetch(KEY, 10)))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(out, [b'ok'] * 8)
        self.assertEqual(len(self.get.urls('secure_link')), 2)


REPO = f'{CONTENT}/dependencies/repository'
REPO_MANIFEST = meta(h(0x30))


class Deps(Content):
    def repo(self):
        return FakeGet({REPO: fx('repository.json'),
                        REPO_MANIFEST: z(fx('repository_manifest.json'))})

    def test_filter_names_plus_isi(self):
        get = self.repo()
        got = gc.dependencies(['MSVC2022', 'DirectX', 'NoSuchThing'], script=True, get=get)
        self.assertEqual([d['id'] for d in got], ['ISI', 'DirectX', 'MSVC2022'])    # not 'Other'
        self.assertEqual([d['id'] for d in gc.dependencies(['DirectX'], get=get)], ['DirectX'])
        self.assertEqual(gc.dependencies([], get=get), [])
        dx = got[1]
        self.assertEqual(dx, {'id': 'DirectX', 'name': 'DirectX 9.0c',
                              'exe': '__redist/DirectX/DXSETUP.exe', 'args': '/silent',
                              'in_game': False, 'size': 102930955, 'csize': 51465477,
                              'manifest': h(0x33)})

    def test_in_game_vs_redist(self):
        got = {d['id']: d for d in gc.dependencies(['DirectX'], script=True, get=self.repo())}
        self.assertTrue(got['ISI']['in_game'])          # the script interpreter lives with the game
        self.assertFalse(got['DirectX']['in_game'])     # a redistributable: installed, then done

    def test_dependencies_send_no_token(self):
        get = self.repo()
        gc.dependencies(['DirectX'], get=get)
        for url, headers, _ in get.calls:
            self.assertEqual(headers, {})

    def test_bad_repository_is_gogerror(self):
        for repo in ({}, {'repository_manifest': 'https://evil.example/x'}):
            with self.subTest(repo=repo), self.assertRaises(gog.GogError):
                gc.dependencies(['DirectX'], get=FakeGet({REPO: repo}))
        with self.assertRaises(gog.GogError):
            gc.dependencies(['DirectX'], get=FakeGet({REPO: fx('repository.json'),
                                                      REPO_MANIFEST: z({'depots': 'no'})}))


PRODUCT = f'{gc.API}/products/1000002'


class Linux(Content):
    def test_installer_by_lang(self):
        get = FakeGet({PRODUCT: fx('downloads_1000002.json')})
        got = gc.linux_installer('1000002', get=get)
        self.assertEqual(got, {'version': '2.54', 'total_size': 80000,
                               'files': [{'id': 'en3installer0', 'size': 50000},
                                         {'id': 'en3installer1', 'size': 30000}]})
        self.assertEqual(gc.linux_installer('1000002', 'de', get=get)['total_size'], 81000)
        self.assertIsNone(gc.linux_installer('1000002', 'fr', get=get))
        url, headers, _ = get.calls[0]
        self.assertIn('expand=downloads', url)
        self.assertEqual(headers, {'Authorization': 'Bearer fake-access-LIVE-2222'})
        self.assertNotIn('downlink', json.dumps(got))      # the signed download address stays out

    def test_none_without_linux(self):
        data = fx('downloads_1000002.json')
        data['downloads']['installers'] = [i for i in data['downloads']['installers']
                                           if i['os'] != 'linux']
        self.assertIsNone(gc.linux_installer('1000002', get=FakeGet({PRODUCT: data})))
        self.assertIsNone(gc.linux_installer('1000002', get=FakeGet({PRODUCT: {'id': 1}})))


DOWNLINK = f'{gc.API}/products/1000002/downlink/installer/en3installer0'
SIGNED = 'https://cdn.example.gog.test/linux/sample.sh?token=SIGNED-TOKEN-1&expires=9'
SUM = 'https://cdn.example.gog.test/linux/sample.sh.xml?token=SIGNED-TOKEN-2'
SUM_XML = (b'<?xml version="1.0"?>\n<file name="sample.sh" available="1" notavailablemsg="" '
           b'md5="0123456789abcdef0123456789abcdef" chunks="1" timestamp="2024-01-01" '
           b'total_size="50000"><chunk id="0" from="0" to="49999" method="md5">'
           b'ffffffffffffffffffffffffffffffff</chunk></file>')


class LinuxInstaller(Content):
    """The signed address of a Linux installer file and its md5 (w-209)."""

    def routes(self, **changes):
        r = {PRODUCT: fx('downloads_1000002.json'),
             DOWNLINK: {'downlink': SIGNED, 'checksum': SUM}, SUM: SUM_XML}
        r.update(changes)
        return r

    def test_installer_link_md5_and_no_leak(self):
        get = FakeGet(self.routes())
        link = gc.installer_link('1000002', 'en3installer0', get=get)
        self.assertEqual((link.url, link.md5), (SIGNED, '0123456789abcdef0123456789abcdef'))
        seen = {u: (h, s) for u, h, s in get.calls}
        self.assertEqual(seen[DOWNLINK], ({'Authorization': 'Bearer fake-access-LIVE-2222'}, True))
        self.assertEqual(seen[SUM], ({}, True))                    # no token to the CDN, secret
        self.assertEqual(seen[PRODUCT + '?expand=downloads'][1], False)
        for text in (repr(link), str(link)):
            self.assertNotIn('SIGNED', text)
            self.assertNotIn('://', text)

    def test_without_a_checksum_md5_is_none(self):
        get = FakeGet(self.routes(**{DOWNLINK: {'downlink': SIGNED}}))
        self.assertIsNone(gc.installer_link('1000002', 'en3installer0', get=get).md5)
        get = FakeGet(self.routes(**{SUM: status(404)}))
        self.assertIsNone(gc.installer_link('1000002', 'en3installer0', get=get).md5)
        get = FakeGet(self.routes(**{SUM: b'<file md5="not hex"/>'}))
        self.assertIsNone(gc.installer_link('1000002', 'en3installer0', get=get).md5)

    def test_link_host_refused(self):
        data = fx('downloads_1000002.json')
        for bad in ('https://evil.example/products/1/downlink/x',
                    'http://api.gog.com/products/1/downlink/x',
                    'https://api.gog.com.evil.example/x', 'https://user@api.gog.com@evil.test/x'):
            with self.subTest(bad):
                for i in data['downloads']['installers']:
                    for f in i['files']:
                        f['downlink'] = bad
                get = FakeGet({PRODUCT: data, '*': {'downlink': SIGNED}})
                with self.assertRaises(gog.GogError) as cm:
                    gc.installer_link('1000002', 'en3installer0', get=get)
                self.assertClean(cm.exception)
                self.assertEqual([h for _, h, _ in get.calls][1:], [])   # token went nowhere else
        get = FakeGet(self.routes(**{DOWNLINK: {'downlink': 'http://cdn.example/x'}}))
        with self.assertRaises(gog.GogError):
            gc.installer_link('1000002', 'en3installer0', get=get)

    def test_unknown_file_and_failures_are_clean(self):
        with self.assertRaises(gog.GogError) as cm:
            gc.installer_link('1000002', 'nope', get=FakeGet(self.routes()))
        self.assertEqual(cm.exception.kind, 'missing')
        get = FakeGet(self.routes(**{DOWNLINK: status(403)}))
        with self.assertRaises(gog.GogError) as cm:
            gc.installer_link('1000002', 'en3installer0', get=get)
        self.assertClean(cm.exception)
        self.assertEqual(cm.exception.kind, 'auth')

    def test_multi_file_installer_unsupported(self):
        inst = gc.linux_installer('1000002', get=FakeGet(self.routes()))
        self.assertEqual(len(inst['files']), 2)
        with self.assertRaises(gog.GogError) as cm:
            gc.one_file(inst)
        self.assertEqual(cm.exception.kind, 'unsupported')
        one = gc.linux_installer('1000002', 'de', get=FakeGet(self.routes()))
        self.assertEqual(gc.one_file(one), {'id': 'de3installer0', 'size': 81000})

    def test_download_installer_resumes_checks_md5_and_stays_clean(self):
        get = FakeGet(self.routes())
        calls = []

        def fake(url, dest, progress=None, timeout=60, limit=None, **kw):
            calls.append((url, kw))
            return 50000
        with mock.patch.object(net, 'download', fake):
            self.assertEqual(gc.download_installer('1000002', 'en3installer0', self.tmp / 'x.sh',
                                                   get=get), 50000)
        self.assertEqual(calls[0][0], SIGNED)
        self.assertEqual(calls[0][1], {'resume': True, 'secret': True,
                                       'expect_md5': '0123456789abcdef0123456789abcdef'})

        def bad(url, dest, *a, **kw):
            raise net.NetError('https://cdn.example.gog.test: checksum mismatch')
        for err, kind in ((bad, 'hash'), (lambda *a, **k: (_ for _ in ()).throw(
                net.NetError('https://cdn.example.gog.test: HTTP 403', 403)), 'auth')):
            with mock.patch.object(net, 'download', err), self.assertRaises(gog.GogError) as cm:
                gc.download_installer('1000002', 'en3installer0', self.tmp / 'x.sh', get=get)
            self.assertEqual(cm.exception.kind, kind)
            self.assertClean(cm.exception)

    def test_latest_linux_uses_installer_version(self):
        get = FakeGet(self.routes())
        self.assertEqual(gc.latest('1000002', 'linux', get=get),
                         {'build': '2.54', 'version': '2.54'})
        self.assertEqual(get.urls('content-system'), [])           # not the build list
        data = fx('downloads_1000002.json')
        data['downloads']['installers'] = [i for i in data['downloads']['installers']
                                           if i['language'] != 'en']
        self.assertIsNone(gc.latest('1000002', 'linux', get=FakeGet({PRODUCT: data})))
        self.assertEqual(gc.latest('1000002', 'linux', lang='de-DE',
                                   get=FakeGet({PRODUCT: data}))['version'], '2.54')
        self.assertEqual(gc.latest('1000002', 'linux', lang='fr-FR', get=get)['version'], '2.54')


def own(*games):
    """The owned-games cache GOG's sync would have written."""
    path = gog.owned_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'synced_at': time.time(), 'error': None, 'games': [
        {'id': i, 'title': t, 'slug': '', 'url': None, 'image': None} for i, t in games]}))


def windows_only_downloads():
    data = fx('downloads_1000002.json')
    data['downloads']['installers'] = [i for i in data['downloads']['installers']
                                       if i['os'] != 'linux']
    return data


def routes_1000002():
    return {BUILDS: fx('builds_1000002.json'),
            PRODUCT: windows_only_downloads(),
            meta(h(0x92)): z(fx('build_1000002.json')),
            meta(h(0x10)): z(fx('depot_1000002_main.json')),
            meta(h(0x11)): z(fx('depot_1000002_gog.json')),
            meta(h(0x12)): z(fx('depot_1000002_support.json')),
            REPO: fx('repository.json'), REPO_MANIFEST: z(fx('repository_manifest.json'))}


class Resolve(Content):
    def test_inbento_shape(self):
        own(('1000002', 'Sample Bento'))
        get = FakeGet(routes_1000002())
        r = gc.resolve('1000002', get=get)
        self.assertEqual((r.pid, r.title, r.build, r.version, r.lang),
                         ('1000002', 'Sample Bento', '4444', '2.54', 'en-US'))
        self.assertEqual((r.install_dir, r.script, r.temp_exe), ('Sample Bento', True, ''))
        self.assertEqual(sorted(by_path(r.game)),
                         ['bin/current.exe', 'bin/game.exe', 'data/level1.pak', 'data/notes.txt',
                          'goggame-1000002.info', 'readme.txt', 'saves'])
        self.assertEqual(list(by_path(r.support)), ['support/vcredist.exe'])
        self.assertEqual([d['id'] for d in r.dependencies], ['ISI', 'DirectX', 'MSVC2022'])
        self.assertEqual((r.size, r.download), (3022, 600 + 300 + 800 + 70 + 20))
        self.assertEqual(r.game.build, '4444')
        self.assertEqual(depot.plan(r.game, self.tmp / 'x').write, r.size)
        support = sum(e.size for e in r.support.entries)
        self.assertEqual(r.size + support, 3000 + 22 + 30)      # the depots' own sizes
        # no signed address was asked for to plan an install
        self.assertEqual(get.urls('secure_link') + get.urls('open_link'), [])
        # the token went to content-system only
        for url, headers, _ in get.calls:
            if headers:
                self.assertEqual(urlsplit(url).hostname, 'content-system.gog.com')

    def test_other_language_and_build(self):
        own(('1000002', 'Sample Bento'))
        r = gc.resolve('1000002', lang='pl-PL', build_id='3333', get=FakeGet({
            **routes_1000002(), meta(h(0x91)): z(fx('build_1000002.json'))}))
        self.assertEqual((r.build, r.version, r.lang), ('3333', '2.53', 'en-US'))

    def test_not_owned(self):
        own(('1000001', 'Another'))
        get = FakeGet(routes_1000002())
        with self.assertRaises(gog.GogError) as cm:
            gc.resolve('1000002', get=get)
        self.assertEqual(cm.exception.kind, 'not-owned')
        self.assertEqual(get.calls, [])                       # decided from the owned list alone
        gog.owned_path().unlink()
        with self.assertRaises(gog.GogError) as cm:           # never synced
            gc.resolve('1000002', get=get)
        self.assertEqual(cm.exception.kind, 'not-owned')

    def test_not_signed_in(self):
        own(('1000002', 'Sample Bento'))
        gog.token_path().unlink()
        get = FakeGet(routes_1000002())
        with self.assertRaises(gog.GogError) as cm:
            gc.resolve('1000002', get=get)
        self.assertEqual(cm.exception.kind, 'auth')
        self.assertEqual(get.calls, [])

    def test_no_build_for_this_system_or_only_the_old_kind(self):
        own(('1000002', 'Sample Bento'), ('1000009', 'Old'))
        with self.assertRaises(gog.GogError) as cm:
            gc.resolve('1000002', os='linux',
                       get=FakeGet({f'{CONTENT}/products/1000002/os/linux/builds': status(404)}))
        self.assertEqual(cm.exception.kind, 'missing')
        with self.assertRaises(gog.GogError) as cm:
            old = f'{CONTENT}/products/1000009/os/windows/builds'
            gc.resolve('1000009', get=FakeGet({old: fx('builds_gen1_only_1000009.json')}))
        self.assertEqual(cm.exception.kind, 'unsupported')
        with self.assertRaises(gog.GogError) as cm:
            gc.resolve('1000002', build_id='1111', get=FakeGet(routes_1000002()))
        self.assertEqual(cm.exception.kind, 'unsupported')

    def test_fetcher_is_the_seam_for_the_engine(self):
        chunk = depot.Chunk(KEY, 5, 5)
        get = FakeGet({SECURE: fx('secure_link.json'), FASTLY: b'12345'})
        real = gc.Link
        early = lambda *a, **k: real(*a, now=lambda: EXPIRES - 7200, **k)     # noqa: E731
        with mock.patch.object(gc, 'Link', early):          # the fixture's link expires in real time
            self.assertEqual(gc.fetcher('1000002', get=get)(chunk), b'12345')
        self.assertEqual(len(get.urls('secure_link')), 1)
        deps = FakeGet({f'{CONTENT}/open_link': fx('open_link.json'),
                        'https://gog-cdn-fastly.gog.com/content-system/v2/dependencies/store/ab/cd/'
                        + KEY: b'dd'})
        self.assertEqual(gc.fetcher(deps=True, get=deps)(chunk), b'dd')
        # a chunk bigger than the manifest said is refused by the request's own limit
        seen = []
        get = FakeGet({SECURE: fx('secure_link.json'),
                       FASTLY: lambda url: (seen.append(1), b'x')[1]})
        gc.fetcher('1000002', get=get)(depot.Chunk(KEY, 5, 77))
        self.assertTrue(seen)


class Steps(Content):
    """What the adapter hands the store-neutral install: the setup steps,
    the exe to play, a redistributable's files."""

    def resolved(self, **kw):
        own(('1000002', 'Sample Bento'))
        r = gc.resolve('1000002', get=FakeGet(routes_1000002()))
        import dataclasses
        return dataclasses.replace(r, **kw)

    def test_isi_args(self):
        r = self.resolved()
        steps = gc.setup_steps(r, game_win=r'C:\Games\sample-bento',
                               support_win=r'C:\nexus\gog-support\1000002', lang='en-US')
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertEqual((step['name'], step['dep'], step['exe']),
                         ('ISI', 'ISI', '__redist/ISI/scriptinterpreter.exe'))
        args = step['args']
        for want in ('/VERYSILENT', r'/DIR=C:\Games\sample-bento', '/ProductId=1000002',
                     '/buildId=4444', '/versionName=2.54', '/Language=English',
                     '/LANG=English', '/galaxyclient', '/nodesktopshortcut'):
            self.assertIn(want, args)
        self.assertIn(r'/supportDir=C:\nexus\gog-support\1000002', args)
        self.assertTrue(all(isinstance(a, str) for a in args))

    def test_argv_matches_setup_steps(self):
        r = self.resolved()
        want = gc.setup_steps(r, game_win=r'C:\g', support_win=r'C:\s', lang='de-DE')[0]['args']
        self.assertEqual(gc.isi_args(r.pid, build=r.build, version=r.version, lang='de-DE',
                                     game_win=r'C:\g', support_win=r'C:\s'), want)
        self.assertIn('/Language=German', want)

    def test_temp_exe_without_script(self):
        r = self.resolved(script=False, temp_exe='bin/setup_tmp.exe')
        steps = gc.setup_steps(r, game_win='C:\\g', support_win='C:\\s', lang='en-US')
        self.assertEqual(steps, [{'name': 'setup', 'dep': None, 'exe': 'bin/setup_tmp.exe',
                                  'args': []}])
        self.assertEqual(gc.setup_steps(self.resolved(script=False), game_win='C:\\g',
                                        support_win='C:\\s', lang='en-US'), [])

    def test_launch_exe_from_info(self):
        game = self.tmp / 'game'
        (game / 'bin').mkdir(parents=True)
        r = self.resolved()
        self.assertIsNone(gc.launch_exe(r, game))                    # no .info yet
        (game / 'goggame-1000002.info').write_text(json.dumps({'playTasks': [
            {'isPrimary': True, 'type': 'FileTask', 'path': 'bin\\game.exe'}]}))
        self.assertIsNone(gc.launch_exe(r, game))                    # named, not there
        (game / 'bin' / 'game.exe').write_bytes(b'MZ')
        self.assertEqual(gc.launch_exe(r, game), game / 'bin' / 'game.exe')

    def test_redist_manifest(self):
        item = {'chunks': [{'compressedMd5': h(0x61), 'md5': h(0x62), 'size': 9,
                            'compressedSize': 7}]}
        dep = {'manifest': h(0x33), 'id': 'DirectX'}
        deps_meta = f'{gc.DEPS_META}/33/33/{h(0x33)}'
        get = FakeGet({deps_meta: z({'depot': {'items': [
            {'type': 'DepotFile', 'path': '__redist/DirectX/DXSETUP.exe', **item}]}})})
        m = gc.redist_manifest(dep, get=get)
        self.assertEqual(list(by_path(m)), ['__redist/DirectX/DXSETUP.exe'])
        self.assertEqual(m.build, h(0x33))
        self.assertEqual(get.calls[0][1], {})                        # public: no token


class Errors(Content):
    """Whatever fails, GOG's answer or ours, the error is a GogError built
    from nothing the request carried."""

    ROUTES = {BUILDS: fx('builds_1000002.json'), meta(h(0x92)): z(fx('build_1000002.json')),
              SECURE: fx('secure_link.json'), REPO: fx('repository.json'),
              PRODUCT: fx('downloads_1000002.json')}

    def routes_failing(self, how):
        return {'*': how}

    def calls(self, get):
        own(('1000002', 'Sample Bento'))
        link = gc.Link
        return [lambda: gc.builds('1000002', get=get),
                lambda: gc.manifest(h(0x92), get=get),
                lambda: gc.dependencies(['DirectX'], get=get),
                lambda: gc.linux_installer('1000002', get=get),
                lambda: link('secure', '1000002', get=get),
                lambda: link('open', get=get),
                lambda: gc.fetcher('1000002', get=get),
                lambda: gc.resolve('1000002', get=get)]

    def test_every_error_is_gogerror_from_none(self):
        hows = {'401': status(401), '403': status(403), '404': status(404), '500': status(500),
                'offline': net.NetError("https://x.example/?token=fake-token: no connection"),
                'garbage': b'\x00 not json', 'html': b'<html>fake-token</html>',
                'empty': b'', 'list': b'[]', 'json null': b'null',
                'bad shape': {'urls': 5, 'items': 5, 'depots': 5, 'downloads': 5},
                'thin items': {'items': [{'generation': 2}, {'generation': 2, 'build_id': '1'}],
                               'urls': [{}, {'url_format': 'x'}], 'depots': [{}]},
                'deep': b'[' * 100000 + b']' * 100000,
                'nested': {'items': [{'generation': 2, 'build_id': '1', 'link': 5}],
                           'depots': [{'dependencyId': ['x'], 'manifest': 'm', 'size': 1,
                                       'productId': '1', 'languages': ['*'],
                                       'osBitness': '64'},
                                      {'depot': {'items': [{'type': 'DepotFile', 'path': 'a',
                                                            'chunks': 5}]}}],
                           'depot': {'items': [{'type': 'DepotFile', 'path': 'a', 'chunks': 5}]},
                           'products': 5, 'baseProductId': '1', 'repository_manifest': 5,
                           'downloads': {'installers': [{'os': 'linux', 'language': 'en',
                                                         'files': [5]}]}},
                'zlib junk': zlib.compress(b'{"urls": [1, 2], "items": [3], "depots": [4]}')}
        for name, how in hows.items():
            get = FakeGet({'*': how})
            for i, call in enumerate(self.calls(get)):
                with self.subTest(failure=name, call=i):
                    try:
                        call()
                    except gog.GogError as e:
                        self.assertClean(e)
                    except Exception as e:                      # noqa: BLE001
                        self.fail(f"{type(e).__name__} escaped: {e}")

    def test_status_decides_the_kind(self):
        for code, kind in ((401, 'auth'), (403, 'auth'), (404, 'missing'), (500, 'network')):
            with self.subTest(code=code), self.assertRaises(gog.GogError) as cm:
                gc.manifest(h(0x92), get=FakeGet({'*': status(code)}))
            self.assertEqual(cm.exception.kind, kind)
            self.assertIn(f'HTTP {code}', str(cm.exception))

    def test_odd_shapes_direct(self):
        junk = {'depot': {'items': [{'type': 'DepotFile', 'path': 'a', 'chunks': 5}]}}
        with self.assertRaises(gog.GogError) as cm:
            gc.entries([junk], 'b')
        self.assertClean(cm.exception)
        two = {'depot': {'items': [], 'smallFilesContainer': {'chunks': [{}, {}]}}}
        with self.assertRaises(gog.GogError) as cm:
            gc.entries([two], 'b')
        self.assertEqual(cm.exception.kind, 'unsupported')
        build = {'baseProductId': '1', 'depots': [{'productId': '1', 'languages': ['*'], 'size': 1,
                                                   'manifest': 'm', 'osBitness': '64'}]}
        self.assertEqual(len(gc.depots(build)[0]), 1)

    def test_auth_refused_on_the_build_list_is_auth(self):
        with self.assertRaises(gog.GogError) as cm:
            gc.builds('1000002', get=FakeGet({BUILDS: status(401)}))
        self.assertEqual(cm.exception.kind, 'auth')


class CliBase(Content):
    """nexus-cli in process, over the same fake GOG."""

    def setUp(self):
        super().setUp()
        own(('1000002', 'Sample Bento'))
        self.base = self.tmp / 'games'
        self.get = FakeGet(routes_1000002())

    def run_cli(self, *argv, get=None):
        from nexus.cli import entry
        out, err, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.object(sys, 'argv', ['nexus-cli', *argv]), \
                mock.patch.object(net, 'get', get or self.get), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch('signal.signal'), \
                mock.patch.object(entry, 'watch_gui_cancel', lambda: None):
            try:
                entry._main()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue(), err.getvalue()


class Cli(CliBase):
    """--store-install --dry-run, and what it refuses."""

    def plan(self, *extra):
        return self.run_cli('--store-install', 'gog:1000002', '--dry-run', '--json',
                            '--install-dir', str(self.base), *extra)

    def snapshot(self):
        return sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob('*'))

    def test_flag_is_internal(self):
        from nexus.cli import entry
        flag = next(a for a in entry.build_parser()._actions
                    if '--store-install' in a.option_strings)
        self.assertEqual((flag.help, flag.nargs),
                         ("Internal (used by the app): install a store game (gog:<id>)", None))

    def test_dry_run_json_plan(self):
        code, out, err = self.plan()
        self.assertEqual(code, 0, err)
        got = json.loads(out)
        self.assertEqual(got['dest'], str(self.base / 'sample-bento'))
        free = got.pop('free')
        self.assertIsInstance(free, int)
        dest = got.pop('dest')
        self.assertEqual(got.pop('choice'), 'windows')
        self.assertEqual(got.pop('platforms'), [{'platform': 'windows', 'version': '2.54'}])
        self.assertEqual(got.pop('dlc_left_out'), [])
        self.assertEqual((got.pop('dlc'), got.pop('dlc_install')), ([], []))
        self.assertEqual(got, {
            'store': 'gog', 'id': '1000002', 'title': 'Sample Bento', 'build': '4444',
            'version': '2.54', 'lang': 'en-US', 'files': 5, 'download': 1790, 'size': 3022,
            'need': 3022, 'short_by': 0, 'support_files': 1, 'script': True,
            'dependencies': [{'id': 'ISI', 'name': 'Install Script Interpreter', 'size': 1253424},
                             {'id': 'DirectX', 'name': 'DirectX 9.0c', 'size': 102930955},
                             {'id': 'MSVC2022', 'name': 'Visual C++ Redist 2022',
                              'size': 13953392}]})
        self.assertEqual(dest, str(self.base / 'sample-bento'))

    def test_dry_run_text_and_short_space(self):
        free = shutil.disk_usage(self.tmp)._replace(free=1000)
        with mock.patch.object(shutil, 'disk_usage', return_value=free):
            code, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                          '--install-dir', str(self.base))
            jcode, jout, _ = self.plan()
        self.assertEqual((code, err), (0, ''))
        for want in ('Sample Bento', '4444', 'ISI', 'DirectX', 'short by'):
            self.assertIn(want, out)
        self.assertEqual(json.loads(jout)['short_by'], 3022 - 1000)

    def test_dry_run_writes_nothing_and_asks_for_no_signed_address(self):
        before = self.snapshot()
        for args in (('--json',), ()):
            code, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                          '--install-dir', str(self.base), *args)
            self.assertEqual(code, 0, err)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.base.exists())
        self.assertEqual(self.get.urls('secure_link') + self.get.urls('open_link'), [])

    def test_output_has_no_address_or_token(self):
        for args in (('--json',), ()):
            _, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                       '--install-dir', str(self.base), *args)
            for text in (out, err):
                self.assertNotIn('://', text)
                self.assertNotIn('fake-', text)

    def test_bad_spec_exit_2(self):
        for spec in ('gog:abc', 'gog:', 'gog:12 3', 'steam:123', '1000002', 'gog:1000002/../x',
                     ':1'):
            with self.subTest(spec=spec):
                code, out, err = self.run_cli('--store-install', spec, '--dry-run', '--json')
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(out)['error']['kind'], 'input')
        self.assertEqual(self.get.calls, [])

    def test_gog_errors_become_exit_1_with_a_kind(self):
        code, out, _ = self.run_cli('--store-install', 'gog:1000001', '--dry-run', '--json')
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'not-owned'))
        code, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                      get=FakeGet({'*': status(500)}))
        self.assertEqual(code, 1)
        self.assertIn('HTTP 500', err)
        self.assertNotIn('Traceback', err)
        self.assertNotIn('fake-', err)

    def test_a_bad_manifest_is_reported_not_raised(self):
        routes = routes_1000002()
        routes[meta(h(0x10))] = z({'depot': {'items': [
            {'type': 'DepotFile', 'path': 'a.txt', 'chunks': [{'compressedMd5': h(1), 'md5': h(2),
                                                               'size': 5, 'compressedSize': 4}],
             'sha256': '1' * 64},
            {'type': 'DepotFile', 'path': 'A.TXT/b', 'chunks': []}]}})
        code, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run', '--json',
                                      '--install-dir', str(self.base), get=FakeGet(routes))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error']['kind'], 'manifest')


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def pattern(seed: int, n: int) -> bytes:
    return bytes((seed * 7 + i * 13) % 251 for i in range(n))


class World:
    """A made-up GOG game whose chunks have real checksums: the build's
    depots, the dependencies' depots and the chunks served for them."""
    PRIMARY = {'playTasks': [{'isPrimary': True, 'type': 'FileTask', 'path': 'bin\\game.exe',
                              'category': 'game'}]}

    def __init__(self):
        self.blobs = {}
        self.exe = pattern(1, 3000)                 # two chunks of 1500
        self.game = {'bin/game.exe': self.exe, 'data/level1.pak': pattern(2, 700)}
        self.info = json.dumps(self.PRIMARY).encode()
        self.support = {'support/vc.exe': pattern(3, 300)}
        self.deps = {0x31: {'__redist/ISI/scriptinterpreter.exe': pattern(4, 400)},
                     0x33: {'__redist/DirectX/DXSETUP.exe': pattern(5, 400)},
                     0x34: {'__redist/MSVC2022/VC_redist.x86.exe': pattern(6, 400)}}

    def chunks(self, data: bytes, size: int = 1500) -> list:
        out = []
        for off in range(0, max(len(data), 1), size):
            raw = data[off:off + size]
            wire = zlib.compress(raw)
            key = md5(wire)
            self.blobs[key] = wire
            out.append({'compressedMd5': key, 'md5': md5(raw), 'size': len(raw),
                        'compressedSize': len(wire)})
        return out

    def depot(self, files: dict, flags=()) -> bytes:
        items = [{'type': 'DepotFile', 'path': path, 'chunks': self.chunks(data),
                  'flags': list(flags), 'md5': md5(data)} for path, data in files.items()]
        return z({'version': 2, 'depot': {'items': items}})

    def routes(self, serve):
        r = routes_1000002()
        r[meta(h(0x10))] = self.depot(self.game)
        r[meta(h(0x11))] = self.depot({'goggame-1000002.info': self.info})
        r[meta(h(0x12))] = self.depot(self.support, ['support'])
        for n, files in self.deps.items():
            r[f'{gc.DEPS_META}/{h(n)[:2]}/{h(n)[2:4]}/{h(n)}'] = self.depot(files)
        r[SECURE] = secure(params={'expires_at': int(time.time()) + 86400})
        r[f'{CONTENT}/open_link'] = fx('open_link.json')
        r['*'] = serve
        return r


class InstallBase(CliBase):
    """A store install without --dry-run, with the prefix and the Windows
    programs faked (no Proton, no Wine); the tests below and
    test_store_update build on it."""

    def setUp(self):
        super().setUp()
        from nexus.cli import registry, repack, runner
        from nexus import cleanup
        from nexus import features
        self.reg = self.tmp / 'games.json'
        self.R = runner
        self.world = World()
        self.served = []
        self.fail_key, self.fail_after = None, 0
        self.pfx_runner = 'proton'
        self.tools = []
        self.tool_rc = {}
        self.die_after = None
        self.get = FakeGet(self.world.routes(self.serve))
        for p in (mock.patch.object(features, 'FEATURES', features.FEATURES | {'proton'}),
                  mock.patch.object(registry, 'REGISTRY_PATH', self.reg),
                  mock.patch.object(runner, 'prepare_prefix', self.prepare),
                  mock.patch.object(runner, 'run_windows_tools', self.run_tools),
                  mock.patch.object(repack, '_install_session'),
                  mock.patch.object(cleanup, 'trash', lambda path: shutil.rmtree(path)),
                  mock.patch.object(depot, '_BACKOFF', 0)):
            p.start()
            self.addCleanup(p.stop)

    def serve(self, url):
        key = url.rsplit('/', 1)[-1]
        if key not in self.world.blobs:
            raise AssertionError(f"unexpected request {urlsplit(url).path}")
        if key == self.fail_key:
            # fails once the others are in, so what arrived is landed when it stops
            for _ in range(100):
                if len(self.served) >= self.fail_after:
                    break
                time.sleep(0.05)
            time.sleep(0.3)
            raise net.NetError('gog-cdn-fastly.gog.com: HTTP 500', 500)
        self.served.append(key)
        return self.world.blobs[key]

    def prepare(self, game_dir, *, debug=False):
        (game_dir / 'pfx' / 'drive_c' / 'windows').mkdir(parents=True, exist_ok=True)
        return self.R.Prefix(self.pfx_runner, Path('/ge/GE-Proton10-1/proton'), 'GE-Proton10-1',
                             {}, game_dir / 'pfx')

    def run_tools(self, tools, pfx, on_done=None):
        got = {}
        for t in tools:
            self.tools.append((t.name, t.exe, t.args))
            got[t.key or t.name] = rc = self.tool_rc.get(t.key or t.name, 0)
            if on_done:
                on_done(t.key or t.name, rc)
            if self.die_after == (t.key or t.name):
                raise SystemExit(1)                       # killed right after this one
        return got

    def install(self, *extra):
        from nexus.cli import common
        common.use_logger(common.Logger())            # one process per run, in real life
        return self.run_cli('--store-install', 'gog:1000002', '--yes', '--install-dir',
                            str(self.base), '--no-steam', '--no-heroic', '--no-desktop',
                            '--no-artwork', *extra)

    def entry(self):
        if not self.reg.exists():
            return None
        return json.loads(self.reg.read_text())['games'].get('sample-bento')

class Install(InstallBase):
    """--store-install without --dry-run: the whole install."""

    def test_install_registers_with_store_fields(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual(e['source'], 'install')
        self.assertIs(e['local'], True)
        self.assertEqual((e['store'], e['store_id'], e['store_build'], e['store_version'],
                          e['store_lang'], e['store_platform']),
                         ('gog', '1000002', '4444', '2.54', 'en-US', 'windows'))
        game = self.base / 'sample-bento'
        root = game / 'pfx/drive_c/Games/sample-bento'
        self.assertEqual(e['exe'], str(root / 'bin/game.exe'))
        self.assertEqual((root / 'bin/game.exe').read_bytes(), self.world.exe)
        self.assertEqual((root / 'goggame-1000002.info').read_bytes(), self.world.info)
        self.assertTrue((game / 'pfx/drive_c/nexus/gog-support/1000002/support/vc.exe').is_file())
        self.assertFalse((game / '.nexus-incomplete').exists())
        self.assertEqual(self.tools[0][0], 'ISI')                  # DirectX/VC++ skipped
        self.assertEqual([t[0] for t in self.tools], ['ISI'])
        _, exe, args = self.tools[0]
        self.assertTrue(exe.is_file())
        self.assertEqual(exe.name, 'scriptinterpreter.exe')
        self.assertIn(r'/DIR=C:\Games\sample-bento', args)
        self.assertIn('/ProductId=1000002', args)
        installed = [json.loads(line.split(' ', 2)[2]) for line in out.splitlines()
                     if line.startswith('@nexus installed ')]
        self.assertEqual(installed[0]['slug'], 'sample-bento')
        self.assertIn('[2/5]', out)

    def test_manifest_saved_beside_game(self):
        from nexus.cli import storeinstall as si
        self.assertEqual(self.install()[0], 0)
        game = self.base / 'sample-bento'
        saved = json.loads((game / '.nexus' / 'store-manifest.json').read_text())
        self.assertEqual((saved['v'], saved['store'], saved['id'], saved['build'],
                          saved['version'], saved['lang']),
                         (1, 'gog', '1000002', '4444', '2.54', 'en-US'))
        self.assertEqual(saved['deps'], ['ISI', 'DirectX', 'MSVC2022'])
        r = gc.resolve('1000002', get=self.get)
        self.assertEqual(depot.load(saved['game']), r.game)
        self.assertEqual(depot.load(saved['support']), r.support)
        got = si._installed('gog:1000002')
        self.assertEqual((got.slug, got.game_dir, got.dest, got.support_dir),
                         ('sample-bento', game, game / 'pfx/drive_c/Games/sample-bento',
                          game / 'pfx/drive_c/nexus/gog-support/1000002'))
        self.assertEqual(got.adapter, gc)
        for bad in ('gog:999', 'nonsense', 'epic:1000002'):
            with self.subTest(bad), self.assertRaises(si._Refusal):
                si._installed(bad)

    def test_short_disk_refused_before_any_folder(self):
        free = shutil.disk_usage(self.tmp)._replace(free=1000)
        with mock.patch.object(shutil, 'disk_usage', return_value=free):
            code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertFalse(self.base.exists())
        self.assertEqual(self.get.urls('secure_link'), [])
        self.assertIsNone(self.entry())

    def test_cut_download_resumes_fetching_only_the_rest(self):
        chunk = self.world.chunks(self.world.exe)
        keys = [c['compressedMd5'] for c in chunk]
        self.fail_key = keys[1]                       # the second half of game.exe
        self.fail_after = 3                           # the game's other three chunks
        code, out, err = self.install()
        self.assertEqual(code, 1)
        game = self.base / 'sample-bento'
        marker = json.loads((game / '.nexus-incomplete').read_text())
        self.assertEqual((marker['source'], marker['name']), ('gog:1000002', 'Sample Bento'))
        self.assertEqual(marker['argv'], ['--store-install', 'gog:1000002', '--yes',
                                          '--platform', 'windows'])
        self.assertIsNone(self.entry())
        first = set(self.served)
        self.served.clear()
        self.fail_key = None
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        game_keys = {c['compressedMd5'] for data in self.world.game.values()
                     for c in self.world.chunks(data)} | {c['compressedMd5'] for c in
                                                          self.world.chunks(self.world.info)}
        again = set(self.served) & game_keys
        self.assertIn(keys[1], again)
        self.assertEqual(again & first, set(), "a chunk that arrived was fetched again")
        self.assertEqual((self.base / 'sample-bento/pfx/drive_c/Games/sample-bento/bin/game.exe')
                         .read_bytes(), self.world.exe)
        self.assertFalse((game / '.nexus-incomplete').exists())

    def test_discard_incomplete_removes_it(self):
        self.fail_key = self.world.chunks(self.world.exe)[0]['compressedMd5']
        self.assertEqual(self.install()[0], 1)
        game = self.base / 'sample-bento'
        self.assertTrue(game.is_dir())
        code, out, err = self.run_cli('--discard-incomplete', 'sample-bento',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, err)
        self.assertFalse(game.exists())

    def test_redists_skipped_under_proton_run_under_wine(self):
        self.install()
        self.assertEqual([t[0] for t in self.tools], ['ISI'])
        self.tools.clear()
        shutil.rmtree(self.base)
        self.reg.unlink()
        self.pfx_runner = 'wine'
        self.assertEqual(self.install()[0], 0)
        self.assertEqual([t[0] for t in self.tools],
                         ['DirectX 9.0c', 'Visual C++ Redist 2022', 'ISI'])
        self.assertEqual(self.tools[0][2], ['/silent'])

    def test_finished_tools_are_not_rerun_after_a_kill(self):
        self.pfx_runner = 'wine'
        self.die_after = 'DirectX'
        self.assertEqual(self.install()[0], 1)
        marker = json.loads((self.base / 'sample-bento/.nexus-incomplete').read_text())
        self.assertEqual(marker['done'], ['DirectX'])         # kept the moment it finished
        self.tools.clear()
        self.die_after = None
        self.assertEqual(self.install()[0], 0)
        self.assertEqual([t[0] for t in self.tools], ['Visual C++ Redist 2022', 'ISI'])

    def test_an_empty_folder_left_by_a_kill_is_reused(self):
        (self.base / 'sample-bento').mkdir(parents=True)      # made, no marker yet
        self.assertEqual(self.install()[0], 0)

    def test_disk_need_leaves_out_what_proton_brings(self):
        free = shutil.disk_usage(self.tmp)._replace(free=5_000_000)   # DirectX alone is 100 MB
        with mock.patch.object(shutil, 'disk_usage', return_value=free), \
                mock.patch.object(self.R, 'find_proton', return_value=Path('/ge/p/proton')), \
                mock.patch.object(self.R, 'select_runner', return_value='proton'):
            self.assertEqual(self.install()[0], 0)

    def test_a_raw_network_error_stops_cleanly(self):
        self.get.routes['*'] = lambda url: (_ for _ in ()).throw(
            OSError('https://gog-cdn.example/x?token=fake-token reset'))
        code, out, err = self.install()
        self.assertEqual(code, 1)
        for text in (out, err):
            self.assertNotIn('://', text)
            self.assertNotIn('Traceback', text)
            self.assertNotIn('fake-', text)

    def test_cache_pruned_only_by_exact_name_and_when_alone(self):
        from nexus import paths
        cache = paths.CACHE_DIR / 'gog' / 'redist'
        old, other = cache / 'DirectX-aaaaaaaaaaaa', cache / 'DirectX-notmine'
        for d in (old, other, cache / 'DirectX2-bbbbbbbbbbbb'):
            d.mkdir(parents=True)
        self.pfx_runner = 'wine'
        self.assertEqual(self.install()[0], 0)
        self.assertFalse(old.exists())
        self.assertTrue(other.exists())
        self.assertTrue((cache / 'DirectX2-bbbbbbbbbbbb').exists())
        self.assertTrue((cache / ('DirectX-' + h(0x33)[:12])).is_dir())

    def test_finished_record_does_not_block_redist_prune(self):
        # Another store install's final record (Ready or Failed for a day)
        # is not a running install: the old redistributable still goes.
        from nexus import paths, torrent
        cache = paths.CACHE_DIR / 'gog' / 'redist'
        old = cache / 'DirectX-aaaaaaaaaaaa'
        old.mkdir(parents=True)
        self.addCleanup(torrent.clear_progress, 'store-gog-1000009')
        torrent.write_progress('store-gog-1000009', {
            'v': 1, 'hash': 'store-gog-1000009', 'stage': 'finish', 'end': 'installed',
            'updated_at': int(time.time()), 'ended_at': int(time.time())})
        self.pfx_runner = 'wine'
        self.assertEqual(self.install()[0], 0)
        self.assertFalse(old.exists())

    def test_meter_writes_a_download_rate(self):
        from nexus.cli import storeinstall
        got = []

        class Rep:
            def update(self, **kw):
                got.append(kw)
        clock = iter([10.0, 11.0, 12.0])
        meter = storeinstall._Meter(Rep())
        P = type('P', (), {})
        with mock.patch.object(storeinstall.time, 'monotonic', lambda: next(clock)), \
                mock.patch.object(meter, 'emit', lambda *a: None):
            for done in (0, 1000, 3000):
                p = P()
                p.downloaded, p.download_total, p.files_done, p.files_total = done, 10000, 0, 2
                meter(p)
        self.assertIsNone(got[0]['download_rate'])
        self.assertEqual([g['download_rate'] for g in got[1:]], [1000.0, 1500.0])

    def test_isi_failure_is_a_warning(self):
        self.tool_rc = {'ISI': 5}
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertIsNotNone(self.entry())
        self.assertIn('ISI', out)
        self.assertIn('exited 5', out + err)

    def test_already_installed_refuses(self):
        self.assertEqual(self.install()[0], 0)
        signed = len(self.get.urls('secure_link'))
        code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertIn('already', out + err)
        self.assertEqual(len(self.get.urls('secure_link')), signed)    # nothing signed asked for
        # a folder that is not an unfinished install of this one is left alone
        shutil.rmtree(self.base / 'sample-bento')
        self.reg.unlink()
        (self.base / 'sample-bento').mkdir()
        (self.base / 'sample-bento' / 'mine.txt').write_text('keep')
        self.assertEqual(self.install()[0], 1)
        self.assertEqual((self.base / 'sample-bento' / 'mine.txt').read_text(), 'keep')

    def test_no_address_or_token_in_output_log_or_marker(self):
        from nexus.cli import common
        self.fail_key = self.world.chunks(self.world.support['support/vc.exe'])[0]['compressedMd5']
        # a failure that still carries the request, as net's own errors do without secret=True
        dirty = status(500)
        real = self.serve

        def serve(url):
            if url.rsplit('/', 1)[-1] == self.fail_key:
                raise dirty
            return real(url)
        self.get.routes['*'] = serve
        texts = []
        for _ in range(2):
            code, out, err = self.install('--log')
            texts += [out, err]
            self.fail_key = None
        game = self.base / 'sample-bento'
        for f in list(common.LOG_DIR.glob('sample-bento-*.log')) + list(game.glob('.nexus-*')):
            texts.append(f.read_text(errors='replace'))
        self.assertGreater(len(texts), 4)
        for text in texts:
            for bad in ('://', 'fake-', '?', 'wsSecret', 'token='):
                self.assertNotIn(bad, text)

    def test_progress_file_keyed_and_kept_as_the_end(self):
        from nexus import torrent
        seen = []

        def watch(tools, pfx, on_done=None):
            seen.append(sorted(torrent.load_progress()))
            return self.run_tools(tools, pfx, on_done)
        with mock.patch.object(self.R, 'run_windows_tools', watch):
            self.assertEqual(self.install()[0], 0)
        self.assertEqual(seen, [['store-gog-1000002']])
        self.assertEqual(torrent.load_progress()['store-gog-1000002']['end'], 'installed')

    def test_windows_dry_run_plans_its_own_folder(self):
        """The Windows edition installs too (test_store_windows); its plan
        names <base>/<slug>, no prefix."""
        from nexus import features
        with mock.patch.object(features, 'has',
                               lambda name: name not in ('proton', 'native_games')):
            code, out, err = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                          '--json', '--install-dir', str(self.base))
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)['dest'], str(self.base / 'sample-bento'))
            self.assertFalse(self.base.exists())


if __name__ == '__main__':
    unittest.main()
