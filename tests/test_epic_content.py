"""Epic's manifest adapter (w-230): binary and JSON manifests, depot entries,
chunk headers and the CDN fetcher. Fixtures come from tests/epic_bytes.py
(the format spec, made-up GUIDs, no real Epic data, no network)."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import hashlib
import json
import unittest
import unittest.mock

from nexus import crypto, depot
from nexus.sources import epic_content as ec
from tests import epic_bytes as eb
from tests.test_gog import Home

G = [eb.guid(i) for i in range(1, 6)]
DATA = [bytes([i]) * n for i, n in ((1, 1000), (2, 700), (3, 300))]


def chunks_for(datas=DATA, **extra):
    return [dict(guid=G[i], hash=0xAB00 + i, sha=hashlib.sha1(d).digest(), group=i,
                 window=len(d), size=len(d) // 2 + 10, **extra)
            for i, d in enumerate(datas)]


def files():
    sha = lambda b: hashlib.sha1(b).digest()   # noqa: E731
    return [
        # a chunk shared by 3 files; the second starts inside it
        dict(name='Game/Bin/game.exe', sha1=sha(DATA[0][:600]), flags=4,
             parts=[(G[0], 0, 600)]),
        dict(name='Game/Data/été 日本.pak', sha1=sha(DATA[0][600:900]),
             parts=[(G[0], 600, 300)], md5=bytes(range(16))),
        dict(name='Game/Data/tail.bin', sha1=sha(DATA[0][900:] + DATA[1][:50]),
             parts=[(G[0], 900, 100), (G[1], 0, 50)], tags=['en']),
        dict(name='Game/Data/part.bin', sha1=sha(DATA[1][200:] + DATA[2]),
             parts=[(G[1], 200, 500), (G[2], 0, 300)]),
        dict(name='Game/lib.so', sha1=bytes(20), link='lib.so.1'),
    ]


def build(version=16, **kw):
    kw.setdefault('chunks', chunks_for())
    kw.setdefault('files', files())
    return eb.manifest(version, **kw)


class Manifest(unittest.TestCase):
    def test_v16_v21_v22_plain(self):
        for version, cdl_v in ((16, 0), (21, 0), (22, 1)):
            with self.subTest(version=version):
                m = ec.load(build(version, cdl_version=cdl_v,
                                  m=eb.meta(prereq_ids=['a', 'b'], prereq_name='Redist',
                                            prereq_path='R/setup.exe', prereq_args='/s'),
                                  fields={'CloudSaveFolder': '{AppData}/x'}), {})
                self.assertEqual((m.app_name, m.build_version), ('Demo', '1.0'))
                self.assertEqual(m.launch_exe, 'Game/Bin/game.exe')
                self.assertEqual(m.launch_command, '-fast')
                self.assertEqual(m.prereq_ids, ('a', 'b'))
                self.assertEqual((m.prereq_path, m.prereq_args), ('R/setup.exe', '/s'))
                self.assertEqual(m.custom, {'CloudSaveFolder': '{AppData}/x'})
                self.assertEqual(len(m.chunks), 3)
                self.assertEqual(len(m.files), 5)
                names = [f.name for f in m.files]
                self.assertIn('Game/Data/été 日本.pak', names)
                f = {f.name: f for f in m.files}
                self.assertTrue(f['Game/Bin/game.exe'].exec)
                self.assertEqual(f['Game/lib.so'].link, 'lib.so.1')
                self.assertEqual(f['Game/Data/tail.bin'].tags, ('en',))
                self.assertEqual(f['Game/Data/été 日本.pak'].md5,
                                 bytes(range(16)).hex())
                users = {k: sum(p[0] == k for fl in m.files for p in fl.parts) for k in m.chunks}
                self.assertEqual(users[eb.guid_hex(G[0])], 3)
                self.assertEqual(users[eb.guid_hex(G[1])], 2)
                self.assertEqual(f['Game/Data/part.bin'].parts[0][1], 200)

    def test_uncompressed_and_crc(self):
        m = ec.load(build(compress=False), {})
        self.assertEqual(len(m.files), 5)
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(build(tamper_sha=True), {})
        self.assertEqual(cm.exception.kind, 'hash')

    def test_refuses_new_versions(self):
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(build(23), {})
        self.assertIn("Epic changed its format", str(cm.exception))
        self.assertEqual(cm.exception.kind, 'format')

    def test_garbage_is_epic_error_from_none(self):
        raw = build()
        for bad in (b'', b'nonsense', raw[:30], raw[:60], raw[:-9],
                    raw[:41] + b'\xff' * (len(raw) - 41)):
            with self.subTest(n=len(bad)):
                with self.assertRaises(ec.EpicError) as cm:
                    ec.load(bad, {})
                self.assertIsNone(cm.exception.__cause__)
                self.assertTrue(cm.exception.__context__ is None
                                or cm.exception.__suppress_context__)

    def test_encrypted_manifest_and_missing_key(self):
        if not crypto.available():
            self.skipTest('no AES-GCM here')
        nonce = bytes(range(12))
        raw = build(22, cdl_version=1, encrypt=(KEY, nonce), secret=SEC)
        self.assertEqual(len(ec.load(raw, {SEC.hex(): KEY.hex()}).files), 5)
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(raw, {})
        self.assertEqual(cm.exception.kind, 'preload')
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(raw, {SEC.hex(): bytes(32).hex()})
        self.assertEqual(cm.exception.kind, 'hash')

    def test_json_form(self):
        def blob(b):
            return ''.join('%03d' % x for x in b)
        g = eb.guid_hex(G[0])
        doc = {'ManifestFileVersion': '013000000000', 'bIsFileData': False, 'AppNameString': 'Old',
               'BuildVersionString': '0.9', 'LaunchExeString': '/Bin/a.exe',
               'LaunchCommand': '-x', 'PrereqIds': [], 'PrereqName': '', 'PrereqPath': '',
               'PrereqArgs': '',
               'FileManifestList': [{'Filename': 'a.exe', 'FileHash': blob(bytes(20)),
                                     'bIsUnixExecutable': True,
                                     'FileChunkParts': [{'Guid': g, 'Offset': blob(bytes(4)),
                                                         'Size': blob((10).to_bytes(4, 'little'))}]}],
               'ChunkHashList': {g: blob((5).to_bytes(8, 'little'))},
               'ChunkShaList': {g: 'AB' * 20},
               'DataGroupList': {g: '007'},
               'ChunkFilesizeList': {g: blob((10).to_bytes(8, 'little'))},
               'CustomFields': {'k': 'v'}}
        m = ec.load(json.dumps(doc).encode(), {})
        self.assertEqual((m.app_name, m.build_version), ('Old', '0.9'))
        self.assertEqual(m.files[0].name, 'a.exe')
        self.assertTrue(m.files[0].exec)
        self.assertEqual(m.files[0].parts, ((g, 0, 10),))
        self.assertEqual(m.chunks[g].group, 7)
        self.assertEqual(m.version, 13)
        self.assertEqual(m.chunks[g].sha1, 'ab' * 20)
        # the list has the download size only; a decoded chunk is 1 MiB
        self.assertEqual((m.chunks[g].size, m.chunks[g].window), (10, 1 << 20))
        self.assertTrue(ec.chunk_path(m.chunks[g], m.version).startswith('ChunksV3/07/'))
        self.assertEqual(ec.launch_exe(m), 'Bin/a.exe')
        doc['ManifestFileVersion'] = blob((23).to_bytes(4, 'little'))
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(json.dumps(doc).encode(), {})
        self.assertEqual(cm.exception.kind, 'format')
        doc['ManifestFileVersion'], doc['ChunkShaList'] = '013000000000', {g: 'zz'}
        with self.assertRaises(ec.EpicError) as cm:
            ec.load(json.dumps(doc).encode(), {})
        self.assertEqual(cm.exception.kind, 'manifest')
        self.assertEqual(m.custom, {'k': 'v'})


class Depot(unittest.TestCase):
    def setUp(self):
        self.m = ec.load(build(m=eb.meta(prereq_ids=['x'], prereq_name='Redist',
                                         prereq_path='R/setup.exe', prereq_args='/s')), {})
        self.d = ec.to_depot(self.m)

    def test_to_depot_entries_sizes(self):
        k0, k1, k2 = (eb.guid_hex(g) for g in G[:3])
        self.assertEqual(self.d.build, '1.0')
        c = self.d.chunks[k0]
        self.assertEqual((c.size, c.csize, c.codec), (1000, 510, 'none'))
        self.assertEqual(c.sha1, hashlib.sha1(DATA[0]).hexdigest())
        e = {x.path: x for x in self.d.entries}
        self.assertEqual(len(e), 5)
        exe = e['Game/Bin/game.exe']
        self.assertTrue(exe.exec)
        self.assertEqual((exe.size, exe.kind), (600, 'file'))
        self.assertEqual(exe.sha1, hashlib.sha1(DATA[0][:600]).hexdigest())
        # a part that starts inside a chunk: skip is the offset in the chunk
        mid = e['Game/Data/été 日本.pak']
        self.assertEqual(mid.parts, (depot.Part(k0, 0, 300, 600),))
        self.assertEqual(mid.md5, bytes(range(16)).hex())
        # parts sit one after another in the file
        tail = e['Game/Data/tail.bin']
        self.assertEqual(tail.parts, (depot.Part(k0, 0, 100, 900), depot.Part(k1, 100, 50, 0)))
        self.assertEqual(tail.size, 150)
        part = e['Game/Data/part.bin']
        self.assertEqual(part.parts, (depot.Part(k1, 0, 500, 200), depot.Part(k2, 500, 300, 0)))
        link = e['Game/lib.so']
        self.assertEqual((link.kind, link.target, link.size, link.parts), ('link', 'lib.so.1', 0, ()))
        # the engine's own checks accept it, and the plan sizes add up
        depot.check(self.d)
        self.assertEqual(sum(x.size for x in self.d.entries), 600 + 300 + 150 + 800)

    def test_only_chunks_that_are_used_and_unsafe_paths(self):
        raw = build(files=[dict(name='../evil', sha1=bytes(20), parts=[(G[0], 0, 5)])])
        with self.assertRaises(ec.EpicError) as cm:
            ec.to_depot(ec.load(raw, {}))
        self.assertEqual(cm.exception.kind, 'path')
        raw = build(files=[dict(name='a', sha1=bytes(20), parts=[(G[4], 0, 5)])])
        with self.assertRaises(ec.EpicError):
            ec.to_depot(ec.load(raw, {}))

    def test_launch_and_prereq(self):
        self.assertEqual(ec.launch_exe(self.m), 'Game/Bin/game.exe')
        self.assertEqual(ec.launch_command(self.m), '-fast')
        self.assertEqual(ec.prereq(self.m), {'ids': ('x',), 'name': 'Redist',
                                             'path': 'R/setup.exe', 'args': '/s'})
        none = ec.load(build(), {})
        self.assertIsNone(ec.prereq(none))


def echunk(data, g=G[0], **kw):
    return ec.EChunk(eb.guid_hex(g), 0x1122334455667788, hashlib.sha1(data).hexdigest(), 3,
                     len(data), 100, **kw)


class Chunk(unittest.TestCase):
    def test_header_v3_v4_and_sha1_mismatch(self):
        data = bytes(range(256)) * 9
        c = echunk(data)
        for version in (2, 3):
            for compress in (True, False):
                with self.subTest(version=version, compress=compress):
                    raw = eb.chunk(data, G[0], version=version, compress=compress)
                    self.assertEqual(ec.decode(raw, c, {}), data)
        if crypto.available():
            key = bytes(range(32))
            sec = bytes(range(16, 32))
            raw = eb.chunk(data, G[0], version=4, key=key, secret=sec)
            sc = echunk(data, secret=sec.hex(), tag=b'')
            self.assertEqual(ec.decode(raw, sc, {sec.hex(): key.hex()}), data)
            self.assertEqual(ec.decode(raw, c, {sec.hex(): key.hex()}), data)
            flipped = raw[:-1] + bytes([raw[-1] ^ 1])
            with self.assertRaises(ec.EpicError) as cm:
                ec.decode(flipped, c, {sec.hex(): key.hex()})
            self.assertEqual(cm.exception.kind, 'hash')
        # the header's sha1, the manifest's sha1, a wrong guid, a cut or a bad magic
        bads = [eb.chunk(data, G[0], bad_sha=True), eb.chunk(data, G[1]),
                eb.chunk(data, G[0])[:-5], b'x' * 80, b'']
        for raw in bads:
            with self.subTest(n=len(raw)):
                with self.assertRaises(ec.EpicError) as cm:
                    ec.decode(raw, c, {})
                self.assertIn(cm.exception.kind, ('hash', 'manifest'))
        other = echunk(b'other')
        with self.assertRaises(ec.EpicError) as cm:
            ec.decode(eb.chunk(data, G[0]), ec.EChunk(c.key, 1, other.sha1, 0, len(data), 1), {})
        self.assertEqual(cm.exception.kind, 'hash')

    def test_encrypted_without_crypto_says_unsupported(self):
        data = b'secret bytes' * 50
        sec, key = bytes(16), bytes(32)
        raw = eb.chunk(data, G[0], version=4, secret=sec)
        raw = raw[:40] + bytes([raw[40] | 2]) + raw[41:]     # marked encrypted
        c = echunk(data)
        with unittest.mock.patch.object(crypto, 'available', return_value=False):
            with self.assertRaises(ec.EpicError) as cm:
                ec.decode(raw, c, {sec.hex(): key.hex()})
        self.assertEqual(cm.exception.kind, 'unsupported')
        # key missing: Epic hasn't released a preload's key
        with unittest.mock.patch.object(crypto, 'available', return_value=True):
            with self.assertRaises(ec.EpicError) as cm:
                ec.decode(raw, c, {})
        self.assertEqual(cm.exception.kind, 'preload')
        self.assertIn('preload', str(cm.exception))

    def test_chunk_path(self):
        c = echunk(b'x')
        name = '1122334455667788_%s.chunk' % c.key
        self.assertEqual(ec.chunk_path(c, 21), 'ChunksV4/03/' + name)
        self.assertEqual(ec.chunk_path(c, 15), 'ChunksV4/03/' + name)
        self.assertEqual(ec.chunk_path(c, 14), 'ChunksV3/03/' + name)
        self.assertEqual(ec.chunk_path(c, 6), 'ChunksV3/03/' + name)
        self.assertEqual(ec.chunk_path(c, 5), 'ChunksV2/03/' + name)
        p = ec.chunk_path(c, 22)
        self.assertTrue(p.startswith('ChunksV5/03/plain/') and p.endswith('.chunk'))
        self.assertNotIn('+', p)
        self.assertNotIn('=', p)
        p = ec.chunk_path(echunk(b'x', secret='ab' * 16), 22)
        self.assertTrue(p.startswith('ChunksV5/03/' + 'ab' * 16 + '/'))


TOKEN = 'tok-SECRET-9f3a'
KEY = bytes(range(32))
SEC = bytes(range(16, 32))
API = 'launcher-public-service-prod06.ol.epicgames.com'
H1, H2, H3 = 'cdn-one.example', 'cdn-two.example', 'cdn-three.example'


def record(manifest_bytes, hosts=(H1, H2), secrets=None, **kw):
    el = {'appName': 'Demo', 'buildVersion': '1.0', 'hash': hashlib.sha1(manifest_bytes).hexdigest(),
          'isPreloaded': False, 'labelName': 'Live-Windows',
          'manifests': [{'uri': f'https://{h}/Builds/Demo/man.manifest',
                         'queryParams': [{'name': 'f_token', 'value': 'QTOK' + h}]}
                        for h in hosts]}
    if secrets:
        el['secrets'] = secrets
    el.update(kw)
    return json.dumps({'elements': [el]}).encode()


class Cdn(unittest.TestCase):
    def test_manifest_info_and_cdn_order(self):
        seen = []

        def get(url, timeout=0, headers=None, limit=0, secret=False):
            seen.append((url, headers, secret))
            return record(b'm', hosts=(H1, H2, H3), secrets={'ab' * 16: 'cd' * 16})
        b = ec.manifest_info('ns1', 'item1', 'Demo', TOKEN, get=get)
        self.assertIn('/namespace/ns1/catalogItem/item1/app/Demo/label/Live', seen[0][0])
        self.assertEqual(seen[0][1], {'Authorization': f'Bearer {TOKEN}'})
        self.assertTrue(seen[0][2])
        self.assertEqual((b.app, b.build_version, b.preloaded), ('Demo', '1.0', False))
        self.assertEqual(b.secrets, {'ab' * 16: 'cd' * 16})
        self.assertEqual(len(b.urls), 3)
        self.assertIn('f_token=QTOK' + H1, b.urls[0])
        self.assertNotIn(TOKEN, repr(b))
        self.assertNotIn('QTOK', repr(b))
        order = ec.cdn_order(list(b.urls) + ['http://plain.example/x', 'ftp://x/y', 'junk'])
        self.assertEqual(len(order), 3)
        self.assertTrue(all(u.startswith('https://') for u in order))
        order = ec.cdn_order(b.urls, prefer=H3)
        self.assertEqual(order[0].split('/')[2], H3)
        self.assertEqual([u.split('/')[2] for u in order[1:]], [H1, H2])
        self.assertEqual(ec.cdn_order(b.urls, prefer='nobody.example'), list(b.urls))

    def test_manifest_info_refuses_odd_records(self):
        for body in (b'{}', b'[]', b'nope', json.dumps({'elements': []}).encode(),
                     json.dumps({'elements': [{}, {}]}).encode()):
            with self.subTest(body=body[:12]):
                with self.assertRaises(ec.EpicError):
                    ec.manifest_info('n', 'i', 'a', TOKEN, get=lambda *a, **k: body)
        for bad in (('n', 'i', 'a b'), ('n/../x', 'i', 'a'), ('n', '', 'a')):
            with self.assertRaises(ec.EpicError) as cm:
                ec.manifest_info(*bad, TOKEN, get=lambda *a, **k: b'')
            self.assertEqual(cm.exception.kind, 'input')


class FakeCdn:
    """A Pool stand-in: serves chunk files and manifests by host and path."""

    def __init__(self, files, down=()):
        self.files, self.down, self.calls = files, dict(down), []

    def get(self, url, *, timeout=None, limit=0, headers=None, secret=None):
        from urllib.parse import urlsplit
        u = urlsplit(url)
        self.calls.append(u.hostname)
        if u.hostname in self.down:
            err = ec.net.NetError(f'{url}: HTTP {self.down[u.hostname]}', self.down[u.hostname])
            raise err
        try:
            return self.files[u.path]
        except KeyError:
            raise ec.net.NetError(f'{url}: HTTP 404', 404) from None


def world(**kw):
    raw = build(**kw)
    m = ec.load(raw, {})
    files = {'/Builds/Demo/man.manifest': raw}
    for d, c in zip(DATA, m.chunks.values()):
        files['/Builds/Demo/' + ec.chunk_path(c, m.version)] = eb.chunk(d, eb._unwords(c.key))
    return raw, m, files


class Fetch(unittest.TestCase):
    def test_fetch_manifest_and_chunks_with_failover(self):
        raw, m, files = world()
        pool = FakeCdn(files, down={H1: 403})
        b = ec.manifest_info('n', 'i', 'Demo', TOKEN, get=lambda *a, **k: record(raw))
        got, bases = ec.fetch_manifest(b, prefer=H1, pool=pool)
        self.assertEqual(got.app_name, 'Demo')
        self.assertEqual(pool.calls, [H1, H2])
        self.assertTrue(all('?' not in x and x.endswith('/Builds/Demo') for x in bases))
        d = ec.to_depot(got)
        fetch = ec.fetcher(got, bases, pool=pool)
        key = eb.guid_hex(G[1])
        self.assertEqual(fetch(d.chunks[key]), DATA[1])
        pool.calls.clear()
        fetch(d.chunks[eb.guid_hex(G[2])])
        self.assertEqual(pool.calls, [H2])          # remembers the host that works

    def test_all_hosts_down_and_5xx(self):
        raw, m, files = world()
        b = ec.manifest_info('n', 'i', 'Demo', TOKEN, get=lambda *a, **k: record(raw))
        with self.assertRaises(ec.EpicError) as cm:
            ec.fetch_manifest(b, pool=FakeCdn(files, down={H1: 503, H2: 404}))
        self.assertEqual((cm.exception.kind, cm.exception.status), ('missing', 404))
        with self.assertRaises(ec.EpicError) as cm:        # a wrong hash: not Epic's file
            ec.fetch_manifest(b, pool=FakeCdn({'/Builds/Demo/man.manifest': raw[:-1] + b'x'}))
        self.assertEqual(cm.exception.kind, 'hash')


class Errors(unittest.TestCase):
    def test_no_query_token_or_secret_in_any_error(self):
        import logging
        raw, m, files = world()
        loud = 'https://cdn-one.example/Builds/Demo/man.manifest?f_token=QTOK' + H1
        seen, logs = [], []

        class H(logging.Handler):
            def emit(self, rec):
                logs.append(rec.getMessage())
        h = H()
        logging.getLogger().addHandler(h)
        old = logging.getLogger().level
        logging.getLogger().setLevel(logging.DEBUG)

        def boom(*a, **k):                         # a transport that leaks into its message
            raise ec.net.NetError(f'{loud} Bearer {TOKEN}', 401)

        def run(fn):
            try:
                fn()
            except ec.EpicError as e:
                seen.append(e)
                self.assertIsNone(e.__cause__)
                self.assertTrue(e.__context__ is None or e.__suppress_context__)
        try:
            b = ec.manifest_info('n', 'i', 'Demo', TOKEN,
                                 get=lambda *a, **k: record(raw, secrets={SEC.hex(): KEY.hex()}))
            run(lambda: ec.manifest_info('n', 'i', 'Demo', TOKEN, get=boom))
            run(lambda: ec.manifest_info('n', 'i', 'Demo', TOKEN,
                                         get=lambda *a, **k: ('{"x": "%s"}' % TOKEN).encode()))
            run(lambda: ec.manifest_info('n', 'i', 'Demo', TOKEN,
                                         get=lambda *a, **k: ('{"elements":[{"manifests":"%s"}]}'
                                                              % TOKEN).encode()))
            run(lambda: ec.fetch_manifest(b, pool=FakeCdn({}, down={H1: 500, H2: 500})))
            run(lambda: ec.fetch_manifest(b, pool=type('P', (), {'get': staticmethod(boom)})))
            run(lambda: ec.load(raw[:50] + TOKEN.encode(), {SEC.hex(): KEY.hex()}))
            run(lambda: ec.load(build(23), {SEC.hex(): KEY.hex()}))
            got, bases = ec.fetch_manifest(b, pool=FakeCdn(files))
            fetch = ec.fetcher(got, bases, secrets={SEC.hex(): KEY.hex()},
                               pool=type('P', (), {'get': staticmethod(boom)}))
            d = ec.to_depot(got)
            run(lambda: fetch(d.chunks[eb.guid_hex(G[0])]))
            bad = dict(files)
            for k in list(bad):
                if k.endswith('.chunk'):
                    bad[k] = bad[k][:-3] + b'zzz'
            fetch = ec.fetcher(got, bases, pool=FakeCdn(bad))
            run(lambda: fetch(d.chunks[eb.guid_hex(G[0])]))
            enc = eb.chunk(b'x' * 40, G[0], version=4, secret=SEC)
            enc = enc[:40] + bytes([enc[40] | 2]) + enc[41:]
            run(lambda: ec.decode(enc, echunk(b'x' * 40), {}))
            run(lambda: ec.decode(enc, echunk(b'x' * 40), {SEC.hex(): 'zz'}))
        finally:
            logging.getLogger().removeHandler(h)
            logging.getLogger().setLevel(old)
        self.assertGreaterEqual(len(seen), 9)
        for e in seen:
            text = str(e) + repr(e) + ' '.join(map(str, e.args))
            for bad_bit in (TOKEN, 'QTOK', 'f_token', '?', '://', KEY.hex(), SEC.hex(), H1, 'Bearer'):
                self.assertNotIn(bad_bit, text, (e.kind, text))
        for line in logs:
            for bad_bit in (TOKEN, 'QTOK', 'f_token', KEY.hex(), 'Bearer'):
                self.assertNotIn(bad_bit, line)


class Latest(Home):
    """latest(app): Epic's newest build from the assets list, asked once."""

    def setUp(self):
        import time
        from nexus.sources import account
        super().setUp()
        path = account.token_path('epic')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'access_token': TOKEN, 'refresh_token': 'r-SECRET',
                                    'expires_at': time.time() + 3600}))
        ec._LATEST.clear()
        self.asked = []

        def get(url, timeout=0, headers=None, **kw):
            self.asked.append(url)
            return json.dumps([
                {'appName': 'Demo', 'namespace': 'nsdemo', 'catalogItemId': 'itemdemo',
                 'buildVersion': '2.0'},
                {'appName': 'Other', 'namespace': 'nsother', 'catalogItemId': 'itemother',
                 'buildVersion': '7'}]).encode()
        self.get = get

    def test_one_assets_request_for_many_games(self):
        a = ec.latest('Demo', get=self.get)
        b = ec.latest('Other', get=self.get)
        self.assertEqual((a, b), ({'build': '2.0', 'version': '2.0'},
                                 {'build': '7', 'version': '7'}))
        self.assertEqual(len(self.asked), 1)
        self.assertIsNone(ec.latest('Nobody', get=self.get))
        self.assertEqual(len(self.asked), 1)

    def test_a_later_pass_asks_again(self):
        ec.latest('Demo', get=self.get)
        ec._LATEST['at'] -= ec.LATEST_TTL + 1
        ec.latest('Demo', get=self.get)
        self.assertEqual(len(self.asked), 2)

    def test_signed_out_is_auth_without_a_request(self):
        from nexus.sources import account
        account.token_path('epic').unlink()
        with self.assertRaises(ec.EpicError) as cm:
            ec.latest('Demo', get=self.get)
        self.assertEqual((cm.exception.kind, self.asked), ('auth', []))

    def test_the_answer_is_per_account(self):
        from nexus.sources import account
        ec.latest('Demo', get=self.get)
        path = account.token_path('epic')
        with unittest.mock.patch.object(account, 'token_path', lambda s: path.with_name('b.json')):
            account.token_path('epic').write_text(path.read_text())
            ec.latest('Demo', get=self.get)
        self.assertEqual(len(self.asked), 2)                # another account asks again
