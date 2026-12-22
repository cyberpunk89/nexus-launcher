"""DLC files from the stores' content systems (w-249): which depots GOG's
build lists for a DLC, what the sheet shows for each (size, state), and the
manifests an install fetches. Over fakes, no network; every id and name is
made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import hashlib
import json
import unittest

from nexus import depot, net
from nexus.sources import account, epic_content as ec, gog_content as gc
from tests import epic_bytes as eb, test_epic_content as tec, test_gog_content as tgc
from tests.test_store_install import EpicWorld, INFO

BASE = {'name': 'Sample Bento', 'productId': '1000002', 'temp_executable': '', 'temp_arguments': ''}
HATS = {'name': 'Bento Hats', 'productId': '1000003'}
MAPS = {'name': 'Bento Maps', 'productId': '1000004'}
UNLOCK = {'name': 'Bento Unlock', 'productId': '1000005'}


def dlc_depot(pid, h, size, csize, langs=('*',), **extra):
    return {'size': size, 'compressedSize': csize, 'productId': pid, 'languages': list(langs),
            'manifest': tgc.h(h), **extra}


def build_with_dlc(*, products=(BASE, HATS, MAPS, UNLOCK), depots=()):
    build = tgc.fx('build_1000002.json')
    build['products'] = list(products)
    build['depots'] = build['depots'] + list(depots)
    return build


DEPOTS = (dlc_depot('1000003', 0x20, 500, 300), dlc_depot('1000003', 0x21, 40, 30),
          dlc_depot('1000004', 0x22, 900, 700, langs=('en-US',)),
          dlc_depot('1000004', 0x23, 100, 80, langs=('de-DE',)))


class Depots(unittest.TestCase):
    def test_a_dlc_takes_its_own_depots_only(self):
        build = build_with_dlc(depots=DEPOTS)
        base, _ = gc.depots(build)
        self.assertEqual({d['productId'] for d in base}, {'1000002'})
        got = gc.dlc_depots(build, '1000003')
        self.assertEqual(sorted(d['size'] for d in got), [40, 500])

    def test_language_falls_back_like_the_games(self):
        build = build_with_dlc(depots=DEPOTS)
        self.assertEqual([d['size'] for d in gc.dlc_depots(build, '1000004', 'en-US')], [900])
        self.assertEqual([d['size'] for d in gc.dlc_depots(build, '1000004', 'de-DE')], [100])
        self.assertEqual([d['size'] for d in gc.dlc_depots(build, '1000004', 'pl-PL')], [900])

    def test_none_for_an_unlock_and_for_odd_depots(self):
        build = build_with_dlc(depots=DEPOTS)
        self.assertEqual(gc.dlc_depots(build, '1000005'), [])
        odd = build_with_dlc(depots=[{'productId': '1000003', 'manifest': 5, 'size': 'x'},
                                     'junk', {'productId': '1000003'}])
        self.assertEqual(gc.dlc_depots(odd, '1000003'), [])
        self.assertEqual(gc.dlc_depots('nope', '1000003'), [])


class Listing(tgc.Content):
    def _resolve(self, build):
        tgc.own(('1000002', 'Sample Bento'))
        routes = tgc.routes_1000002()
        routes[tgc.meta(tgc.h(0x92))] = tgc.z(build)
        return gc.resolve('1000002', get=tgc.FakeGet(routes))

    def test_resolved_keeps_each_dlcs_depots_and_sizes(self):
        r = self._resolve(build_with_dlc(depots=DEPOTS))
        sets = {d['id']: (d['size'], d['download']) for d in r.dlc_depots}
        self.assertEqual(sets, {'1000003': (540, 330), '1000004': (900, 700)})
        # the game's own numbers don't change
        self.assertEqual((r.size, r.download), (3022, 1790))

    def test_listing_gives_size_download_need_and_state(self):
        r = self._resolve(build_with_dlc(depots=DEPOTS))
        owned = [{'id': '1000003', 'name': 'Bento Hats'}, {'id': '1000005', 'name': 'Bento Unlock'}]
        got = gc.dlc_listing(r, owned)
        self.assertEqual(got, [
            {'id': '1000003', 'name': 'Bento Hats', 'size': 540, 'download': 330, 'need': 540,
             'state': 'ok'},
            {'id': '1000005', 'name': 'Bento Unlock', 'size': 0, 'download': 0, 'need': 0,
             'state': 'none'}])

    def test_content_is_the_dlcs_manifests_with_its_own_fetcher(self):
        r = self._resolve(build_with_dlc(depots=DEPOTS))
        tgc.own(('1000002', 'Sample Bento'))
        main = tgc.fx('depot_1000002_main.json')
        routes = {tgc.meta(tgc.h(n)): tgc.z(main) for n in (0x20, 0x21)}
        routes[f'{tgc.CONTENT}/products/1000003/secure_link'] = tgc.secure()
        get = tgc.FakeGet(routes)
        got, failed = gc.dlc_content(r, ['1000003', '1000009'], get=get)
        self.assertEqual(failed, {})
        self.assertEqual(list(got), ['1000003'])             # an id the build lacks is left out
        d = got['1000003']
        self.assertEqual((d.id, d.name, d.ref), ('1000003', 'Bento Hats', '1000003'))
        self.assertEqual(d.game.build, '4444-1000003')
        self.assertTrue(d.game.entries)
        self.assertTrue(callable(d.fetch))
        self.assertEqual(len(get.urls('1000003/secure_link')), 1)   # its own address, asked for now


class GogFailures(Listing):
    def test_one_dlc_whose_manifest_is_bad_fails_alone(self):
        r = self._resolve(build_with_dlc(depots=DEPOTS))
        main = tgc.fx('depot_1000002_main.json')
        routes = {tgc.meta(tgc.h(n)): tgc.z(main) for n in (0x20, 0x21)}
        routes[tgc.meta(tgc.h(0x22))] = b'not zlib'
        routes[f'{tgc.CONTENT}/products/1000003/secure_link'] = tgc.secure()
        routes[f'{tgc.CONTENT}/products/1000004/secure_link'] = tgc.secure()
        got, failed = gc.dlc_content(r, ['1000003', '1000004'], get=tgc.FakeGet(routes))
        self.assertEqual(list(got), ['1000003'])
        self.assertEqual(list(failed), ['1000004'])
        for text in failed.values():
            for bad in ('http', '?', 'token'):
                self.assertNotIn(bad, text)


class Native(tgc.Content):
    def test_listing_uses_each_dlcs_own_installer(self):
        def installer(version, size):
            return {'downloads': {'installers': [
                {'os': 'linux', 'language': 'en', 'version': version, 'total_size': size,
                 'files': [{'id': 'en1installer0', 'size': size}]}]}}
        routes = {f'{gc.API}/products/1000003': installer('1.1', 5000),
                  f'{gc.API}/products/1000004': {'downloads': {'installers': []}},
                  f'{gc.API}/products/1000005': {'downloads': {'installers': [
                      {'os': 'linux', 'language': 'en', 'version': '1', 'total_size': 9,
                       'files': [{'id': 'a', 'size': 4}, {'id': 'b', 'size': 5}]}]}}}
        owned = [{'id': i, 'name': n} for i, n in (('1000003', 'Hats'), ('1000004', 'Maps'),
                                                   ('1000005', 'Split'))]
        got = gc.native_dlc_listing(owned, get=tgc.FakeGet(routes))
        self.assertEqual([(d['id'], d['state'], d['size'], d['need']) for d in got],
                         [('1000003', 'ok', 5000, 10000), ('1000004', 'platform', 0, 0),
                          ('1000005', 'platform', 0, 0)])
        self.assertEqual(got[0]['version'], '1.1')


DLC_DATA = bytes([9]) * 400
DLC_GUID = eb.guid(7)


def dlc_world(app='DemoSkins', data=DLC_DATA, guid=DLC_GUID, file='Game/DLC/skins.pak'):
    """One Epic DLC's build: its manifest and the files a CDN serves for it."""
    chunks = [dict(guid=guid, hash=0xCD01, sha=hashlib.sha1(data).digest(), group=1,
                   window=len(data), size=len(data) // 2 + 5)]
    files = [dict(name=file, sha1=hashlib.sha1(data).digest(), parts=[(guid, 0, len(data))])]
    raw = eb.manifest(16, m=eb.meta(app=app, exe=''), chunks=chunks, files=files)
    m = ec.load(raw, {})
    served = {f'/Builds/{app}/man.manifest': raw}
    for c in m.chunks.values():
        served[f'/Builds/{app}/' + ec.chunk_path(c, m.version)] = eb.chunk(data, guid)
    return raw, served


def dlc_info_url(item, app, ns='nsdemo'):
    return f"{ec.API}/assets/v2/platform/Windows/namespace/{ns}/catalogItem/{item}/app/{app}/label/Live"


def dlc_record(raw, app):
    return json.dumps({'elements': [{
        'appName': app, 'buildVersion': '1.0', 'hash': hashlib.sha1(raw).hexdigest(),
        'isPreloaded': False, 'labelName': 'Live-Windows',
        'manifests': [{'uri': f'https://cdn-one.example/Builds/{app}/man.manifest',
                       'queryParams': [{'name': 'f_token', 'value': 'QTOKcdn-one'}]}]}]}).encode()


class EpicDlc(EpicWorld):
    def setUp(self):
        super().setUp()
        ec._BUILDS.clear()
        self.addCleanup(ec._BUILDS.clear)

    def own_dlc(self, *recs):
        path = account.owned_path('epic')
        data = json.loads(path.read_text())
        data['dlc'] = list(recs)
        path.write_text(json.dumps(data))

    def add_dlc(self, item='itemdlc1', app='DemoSkins', **kw):
        raw, served = dlc_world(app, **kw)
        self.get.routes[dlc_info_url(item, app)] = dlc_record(raw, app)
        self.get.routes[f'https://cdn-one.example/Builds/{app}/man.manifest'] = raw
        return served

    def test_listing_sizes_each_dlc_from_its_own_build(self):
        self.add_dlc()
        self.own_dlc({'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo',
                      'app': 'DemoSkins', 'ns': 'nsdemo'},
                     {'id': 'itemdlc2', 'name': 'Demo Coins', 'main': 'itemdemo',
                      'app': 'DemoCoins', 'ns': 'nsdemo'})
        self.get.routes[dlc_info_url('itemdlc2', 'DemoCoins')] = net.NetError('HTTP 404', 404)
        r = ec.resolve('Demo', get=self.get)
        got = ec.dlc_listing(r, ec.owned_dlc('Demo', r), get=self.get)
        self.assertEqual([(d['id'], d['state'], d['size']) for d in got],
                         [('itemdlc1', 'ok', 400), ('itemdlc2', 'none', 0)])
        self.assertEqual(got[0]['download'], 205)
        self.assertEqual(got[0]['need'], 400)

    def test_an_unreadable_build_is_state_build_and_never_stops_the_rest(self):
        self.add_dlc()
        self.own_dlc({'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo',
                      'app': 'DemoSkins', 'ns': 'nsdemo'},
                     {'id': 'itemdlc2', 'name': 'Demo Odd', 'main': 'itemdemo',
                      'app': 'DemoOdd', 'ns': 'nsdemo'})
        self.get.routes[dlc_info_url('itemdlc2', 'DemoOdd')] = b'{"elements": [{}, {}]}'
        r = ec.resolve('Demo', get=self.get)
        got = ec.dlc_listing(r, ec.owned_dlc('Demo', r), get=self.get)
        self.assertEqual([d['state'] for d in got], ['ok', 'build'])

    def test_an_old_cache_without_app_is_filled_from_the_asset_list(self):
        self.add_dlc()
        self.own_dlc({'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo'})
        self.get.routes[f"{ec.API.replace('/public', '')}/launcher/api/public/assets/Windows"] = []
        from nexus.sources import epic
        assets = [{'appName': 'DemoSkins', 'namespace': 'nsdemo', 'catalogItemId': 'itemdlc1',
                   'buildVersion': '1.0'}]
        self.get.routes[f'{epic.LAUNCHER}/assets/Windows'] = assets
        r = ec.resolve('Demo', get=self.get)
        got = ec.dlc_listing(r, ec.owned_dlc('Demo', r), get=self.get)
        self.assertEqual([(d['id'], d['state']) for d in got], [('itemdlc1', 'ok')])

    def test_content_gives_manifests_and_a_fetcher_that_decodes_chunks(self):
        served = self.add_dlc()
        self.own_dlc({'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo',
                      'app': 'DemoSkins', 'ns': 'nsdemo'})
        r = ec.resolve('Demo', get=self.get)
        got, failed = ec.dlc_content(r, ['itemdlc1', 'nope'], get=self.get)
        self.assertEqual(failed, {})
        self.assertEqual(list(got), ['itemdlc1'])
        d = got['itemdlc1']
        self.assertEqual((d.name, d.ref, d.extra), ('Demo Skins', 'DemoSkins', {'ns': 'nsdemo'}))
        self.assertEqual([e.path for e in d.game.entries], ['Game/DLC/skins.pak'])
        self.assertEqual(d.support.entries, ())
        self.assertNotEqual(d.game.build, r.build)               # its own journal
        chunk = next(iter(d.game.chunks.values()))
        pool = tec.FakeCdn(served)
        import unittest.mock as mock
        with mock.patch.object(net, 'Pool', lambda *a, **k: pool):
            fetch = ec.dlc_fetcher({'id': 'itemdlc1', 'ref': 'DemoSkins', 'extra': {'ns': 'nsdemo'}},
                                   get=self.get)
            self.assertEqual(fetch(chunk), DLC_DATA)

    def test_an_unlisted_dlc_cannot_be_fetched(self):
        self.own_dlc({'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo'})
        r = ec.resolve('Demo', get=self.get)
        with self.assertRaises(ec.EpicError) as cm:
            ec._dlc_build({'id': 'itemdlc1', 'name': 'x', 'app': '', 'ns': ''}, self.get)
        self.assertEqual(cm.exception.kind, 'unknown')      # not "nothing to download"

    def test_a_built_dlc_is_read_again_after_its_time_is_up(self):
        """The build holds signed links: it isn't kept for long."""
        from unittest import mock
        ref = {'id': 'itemdlc1', 'name': 'x', 'app': 'DemoSkins', 'ns': 'nsdemo'}
        reads = []
        with mock.patch.object(ec, '_dlc_build_read', lambda ref, get: reads.append(1) or ('b',)):
            clock = [1000.0]
            with mock.patch.object(ec.time, 'monotonic', lambda: clock[0]):
                ec._dlc_build(ref, self.get)
                clock[0] += ec.BUILD_TTL - 1
                ec._dlc_build(ref, self.get)
                self.assertEqual(len(reads), 1)
                clock[0] += 2
                ec._dlc_build(ref, self.get)
        self.assertEqual(len(reads), 2)


if __name__ == '__main__':
    unittest.main()
