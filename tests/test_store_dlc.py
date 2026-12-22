"""Owned DLC (w-245, w-249): the stores' owned_dlc(), the dry-run plan, what an
install leaves out and says about it (log line, record, registry entry). The
DLC an install brings is in test_store_dlc_install. Every id and name here is
made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import json
import unittest
from types import SimpleNamespace

from nexus import net, paths
from nexus.cli import storeinstall as si
from nexus.sources import account, epic, epic_content as ec, gog, gog_content as gc
from tests import test_epic as te, test_gog_content as tgc
from tests.test_gog import Home as GogHome, FakeGet as GogGet, fixture, signed_in
from tests.test_store_install import EpicInstallBase, EpicWorld, GAME


def cat(item: str, **rec):
    """One record of Epic's catalog cache."""
    net.save_json(epic.catalog_dir() / f'{item}.json', {'title': item, 'dlc': False, **rec})


def dlc_cache(extra=()):
    """What the last sync kept: the owned cache's `dlc`, and (not read by owned_dlc) catalog records."""
    cat('itemdemo')
    cat('itemdlc1', title='Demo Soundtrack', dlc=True, main='itemdemo')
    cat('itemdlc2', title='Demo Skins', dlc=True, main='itemdemo')
    cat('itemelse', title='Other Pack', dlc=True, main='itemother')
    cat('itemold', title='Old Pack', dlc=True)             # cached before `main` was kept
    cat('itemstale', title='Refunded Pack', dlc=True, main='itemdemo')     # not owned any more
    cat('itemmod', title='Demo Mod', dlc=True, main='itemdemo', mods=True)
    path = account.owned_path('epic')
    data = json.loads(path.read_text())
    data['dlc'] = [{'id': 'itemdlc1', 'name': 'Demo Soundtrack', 'main': 'itemdemo'},
                   {'id': 'itemdlc2', 'name': 'Demo Skins', 'main': 'itemdemo'},
                   {'id': 'itemelse', 'name': 'Other Pack', 'main': 'itemother'}, *extra]
    path.write_text(json.dumps(data))


class EpicCatalog(EpicWorld):
    def test_record_keeps_the_main_game_of_a_dlc(self):
        rec = epic._catalog_record({'id': 'd', 'title': 'Pack', 'mainGameItem': {'id': 'itemdemo'}})
        self.assertEqual((rec['dlc'], rec['main']), (True, 'itemdemo'))
        self.assertNotIn('main', epic._catalog_record({'id': 'g', 'title': 'Game'}))
        odd = epic._catalog_record({'id': 'd', 'title': 'Pack', 'mainGameItem': 'x'})
        self.assertEqual((odd['dlc'], odd['main']), (True, ''))

    def test_a_cached_dlc_without_main_is_asked_again_once(self):
        calls = []

        def get(url, **kw):
            calls.append(url)
            return json.dumps({'itemold': {'id': 'itemold', 'title': 'Old Pack',
                                           'mainGameItem': {'id': 'itemdemo'}}}).encode()
        cat('itemold', title='Old Pack', dlc=True)
        rec = epic._catalog_item('tok', get, 'nsdemo', 'itemold')
        self.assertEqual((len(calls), rec['main']), (1, 'itemdemo'))
        epic._catalog_item('tok', get, 'nsdemo', 'itemold')
        self.assertEqual(len(calls), 1)                      # now cached with `main`

    def test_a_dlc_the_catalog_gives_no_main_is_not_asked_every_sync(self):
        calls = []

        def get(url, **kw):
            calls.append(url)
            return json.dumps({'itemold': {'id': 'itemold', 'title': 'Old Pack',
                                           'mainGameItem': {}}}).encode()
        cat('itemold', title='Old Pack', dlc=True)
        epic._catalog_item('tok', get, 'nsdemo', 'itemold')
        epic._catalog_item('tok', get, 'nsdemo', 'itemold')
        self.assertEqual(len(calls), 1)

    def test_owned_dlc_of_a_game(self):
        dlc_cache()
        got = ec.owned_dlc('Demo')
        self.assertEqual(sorted(got, key=lambda d: d['id']),
                         [{'id': 'itemdlc1', 'name': 'Demo Soundtrack'},
                          {'id': 'itemdlc2', 'name': 'Demo Skins'}])

    def test_owned_dlc_never_raises(self):
        self.assertEqual(ec.owned_dlc('Demo'), [])           # no `dlc` in the owned cache
        self.assertEqual(ec.owned_dlc('Nobody'), [])         # not in the library
        dlc_cache([{'id': 'x', 'main': 'itemdemo'}, 'junk', {'id': 'y', 'name': 'n'}])
        self.assertEqual(len(ec.owned_dlc('Demo')), 2)
        account.owned_path('epic').write_text(json.dumps({'games': [GAME], 'dlc': 'nope'}))
        self.assertEqual(ec.owned_dlc('Demo'), [])
        account.owned_path('epic').write_text('nonsense')
        self.assertEqual(ec.owned_dlc('Demo'), [])


class EpicSync(te.Home):
    def test_sync_keeps_the_owned_dlc_only(self):
        te.signed_in()
        cat('itemstale', title='Refunded Pack', dlc=True, main='itemkestrel')   # cached, not owned
        catalog = te.fixture('catalog.json')
        catalog['itemfoundry'] = {**catalog['itemfoundry'], 'mainGameItem': {'id': 'itemkestrel'}}
        out = account.sync(epic.ADAPTER, te.world(catalog=catalog))
        self.assertEqual(out['dlc'], [{'id': 'itemsoundtrack', 'name': 'Kestrel Run Soundtrack',
                                       'main': 'itemkestrel', 'app': 'KestrelSoundtrack',
                                       'ns': 'nskestrel'}])      # a mod isn't DLC; w-249: where it downloads from
        self.assertEqual(account.owned_cache(epic.ADAPTER)['dlc'], out['dlc'])
        self.assertEqual([g['id'] for g in out['games']], ['Kestrel', 'Shipyard'])


class GogOwned(GogHome):
    def setUp(self):
        super().setUp()
        signed_in(self)

    def _get(self, owned):
        from tests.test_gog import PRODUCTS
        routes = {f'{PRODUCTS}?page=1': fixture('products_p1.json'),
                  f'{PRODUCTS}?page=2': fixture('products_p2.json')}
        if owned is not None:
            routes['/user/data/games'] = owned
        return GogGet(routes)

    def test_sync_keeps_the_owned_ids_including_dlc(self):
        out = gog.sync(get=self._get({'owned': [1000002, '2000001', 7]}))
        self.assertEqual(out['owned_ids'], ['1000002', '2000001', '7'])
        self.assertEqual(gog.owned_cache()['owned_ids'], ['1000002', '2000001', '7'])
        self.assertIsNone(out['error'])

    def test_a_failed_id_list_does_not_fail_the_games_sync(self):
        gog.sync(get=self._get({'owned': [1]}))
        get = self._get(None)
        get.fail = ('/user/data/games', 503)
        out = gog.sync(get=get)
        self.assertIsNone(out['error'])
        self.assertTrue(out['games'])
        self.assertEqual(out['owned_ids'], ['1'])            # the last good list stays
        for url, _ in get.calls:
            self.assertNotIn('Bearer', url)

    def test_old_cache_without_ids_reads_as_none(self):
        gog.owned_path().parent.mkdir(parents=True, exist_ok=True)
        gog.owned_path().write_text(json.dumps({'synced_at': 1, 'games': [], 'error': None}))
        self.assertEqual(gog.owned_cache().get('owned_ids', []), [])

    def test_odd_answers_give_no_ids(self):
        for odd in ({'owned': 'x'}, {}, [], {'owned': [None, {}, 5]}):
            out = gog.sync(get=self._get(odd))
            self.assertEqual(out.get('owned_ids', []), ['5'] if odd == {'owned': [None, {}, 5]}
                             else [], odd)


BASE = {'name': 'Sample Bento', 'productId': '1000002', 'temp_executable': '', 'temp_arguments': ''}


class GogContent(tgc.Content):
    def _resolve(self, products):
        tgc.own(('1000002', 'Sample Bento'))
        build = tgc.fx('build_1000002.json')
        build['products'] = products
        routes = tgc.routes_1000002()
        routes[tgc.meta(tgc.h(0x92))] = tgc.z(build)
        return gc.resolve('1000002', get=tgc.FakeGet(routes))

    def test_resolved_keeps_the_dlc_products(self):
        r = self._resolve([BASE, {'name': 'Bento Hats', 'productId': '1000003'},
                           {'name': 'Bento Soundtrack', 'productId': 1000004}, 'x', {'name': 'n'}])
        self.assertEqual(r.dlc, ({'id': '1000003', 'name': 'Bento Hats'},
                                 {'id': '1000004', 'name': 'Bento Soundtrack'}))
        self.assertEqual(self._resolve([BASE]).dlc, ())

    def owned(self, ids):
        path = gog.owned_path()
        data = json.loads(path.read_text())
        data['owned_ids'] = ids
        path.write_text(json.dumps(data))

    def test_owned_dlc_is_the_owned_ones_of_the_build(self):
        r = self._resolve([BASE, {'name': 'Bento Hats', 'productId': '1000003'},
                           {'name': 'Bento Soundtrack', 'productId': '1000004'}])
        self.owned(['1000002', '1000004', '9'])
        self.assertEqual(gc.owned_dlc('1000002', r), [{'id': '1000004', 'name': 'Bento Soundtrack'}])
        self.owned([])
        self.assertEqual(gc.owned_dlc('1000002', r), [])

    def test_owned_dlc_never_raises(self):
        self.assertEqual(gc.owned_dlc('1000002'), [])         # no build to read
        self.assertEqual(gc.owned_dlc('1000002', SimpleNamespace()), [])
        self.assertEqual(gc.owned_dlc('1000002', SimpleNamespace(dlc=5)), [])
        gog.owned_path().unlink(missing_ok=True)
        r = SimpleNamespace(dlc=({'id': '3', 'name': 'x'},))
        self.assertEqual(gc.owned_dlc('1000002', r), [])      # never synced
        gog.owned_path().parent.mkdir(parents=True, exist_ok=True)
        gog.owned_path().write_text('garbage')
        self.assertEqual(gc.owned_dlc('1000002', r), [])


class GogPlan(tgc.CliBase):
    def setUp(self):
        super().setUp()
        build = tgc.fx('build_1000002.json')
        build['products'] = [BASE, {'name': 'Bento Hats', 'productId': '1000003'},
                             {'name': 'Bento Maps', 'productId': '1000004'},
                             {'name': 'Bento Unlock', 'productId': '1000005'}]
        build['depots'] += [{'size': 500, 'compressedSize': 300, 'productId': '1000003',
                             'languages': ['*'], 'manifest': tgc.h(0x20)}]
        self.get.routes[tgc.meta(tgc.h(0x92))] = tgc.z(build)
        path = gog.owned_path()
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, 'owned_ids': ['1000002', '1000003', '1000005']}))

    def plan(self, *extra):
        return self.run_cli('--store-install', 'gog:1000002', '--dry-run', '--json',
                            '--install-dir', str(self.base), *extra)

    def test_dry_run_lists_the_owned_dlc_with_sizes_and_what_installs(self):
        code, out, err = self.plan()
        self.assertEqual(code, 0, err)
        got = json.loads(out)
        self.assertEqual(got['dlc'], [
            {'id': '1000003', 'name': 'Bento Hats', 'size': 500, 'download': 300, 'need': 500,
             'state': 'ok'},
            {'id': '1000005', 'name': 'Bento Unlock', 'size': 0, 'download': 0, 'need': 0,
             'state': 'none'}])                         # Maps isn't owned: not listed
        self.assertEqual((got['dlc_install'], got['dlc_left_out']), (['1000003'], []))
        self.assertEqual((got['need'], got['download']), (3022, 1790))     # the game alone

    def test_dlc_none_leaves_out_what_could_have_been_installed(self):
        code, out, err = self.plan('--dlc', 'none')
        got = json.loads(out)
        self.assertEqual((got['dlc_install'], got['dlc_left_out']),
                         ([], [{'id': '1000003', 'name': 'Bento Hats'}]))
        code, text, _ = self.run_cli('--store-install', 'gog:1000002', '--dry-run', '--dlc', 'none',
                                     '--install-dir', str(self.base))
        self.assertIn('Owned DLC not installed: Bento Hats', text)
        code, text, _ = self.run_cli('--store-install', 'gog:1000002', '--dry-run',
                                     '--install-dir', str(self.base))
        self.assertIn('DLC installed with it: Bento Hats', text)
        self.assertNotIn('not installed', text)

    def test_dlc_ids_pick_and_a_bad_list_is_refused(self):
        got = json.loads(self.plan('--dlc', '1000005')[1])
        self.assertEqual((got['dlc_install'], got['dlc_left_out']),
                         ([], [{'id': '1000003', 'name': 'Bento Hats'}]))   # an unlock installs nothing
        code, out, _ = self.plan('--dlc', 'a b')
        self.assertEqual((code, json.loads(out)['error']['kind']), (2, 'input'))


class Text(unittest.TestCase):
    PLAN = {'title': 'T', 'store': 'gog', 'id': '1', 'build': '1', 'version': '1', 'lang': 'en',
            'dest': '/x', 'files': 1, 'download': 1, 'size': 1, 'free': None, 'short_by': 0,
            'dependencies': [], 'support_files': 0, 'script': False}

    def test_one_line_names_them_and_caps_the_list(self):
        names = [{'id': str(i), 'name': f'Pack {i}'} for i in range(8)]
        text = si._text({**self.PLAN, 'dlc_left_out': names})
        line = [l for l in text.splitlines() if l.startswith('Owned DLC not installed')]
        self.assertEqual(line, ['Owned DLC not installed: Pack 0, Pack 1, Pack 2, Pack 3, '
                                'Pack 4 and 3 more'])
        two = si._text({**self.PLAN, 'dlc_left_out': names[:2]})
        self.assertIn('Owned DLC not installed: Pack 0, Pack 1', two)
        self.assertNotIn('more', two)
        for p in (self.PLAN, {**self.PLAN, 'dlc_left_out': []}):
            self.assertNotIn('DLC', si._text(p))


class EpicPlan(EpicWorld):
    def test_dry_run_says_unknown_for_owned_dlc_epics_asset_list_does_not_have(self):
        """Not "nothing to install": Nexus can't tell, and the row says why."""
        dlc_cache()
        self.get.routes[f'{epic.LAUNCHER}/assets/Windows'] = []     # Epic lists no app for them
        code, out, err = self.plan('--json')
        self.assertEqual(code, 0, out + err)
        got = json.loads(out)
        self.assertEqual(sorted((d['name'], d['state']) for d in got['dlc']),
                         [('Demo Skins', 'build'), ('Demo Soundtrack', 'build')])
        self.assertTrue(all('sync Epic again' in d['why'] for d in got['dlc']), got['dlc'])
        self.assertEqual(got['dlc_install'], [])

    def test_no_dlc_is_an_empty_list_and_a_broken_adapter_does_not_stop_the_plan(self):
        code, out, err = self.plan('--json')
        self.assertEqual((code, json.loads(out)['dlc']), (0, []), err)
        from unittest import mock
        with mock.patch.object(ec, 'owned_dlc', side_effect=RuntimeError('https://x?token=SECRET')):
            code, out, err = self.plan('--json')
        self.assertEqual((code, json.loads(out)['dlc_left_out']), (0, []), err)
        self.assertNotIn('SECRET', out + err)


class EpicInstallDlc(EpicInstallBase):
    def test_install_without_dlc_adds_nothing(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn('DLC', out)
        saved = json.loads((self.base / 'demo-game/.nexus/store-manifest.json').read_text())
        for key in ('dlc_left_out', 'dlc_installed', 'dlc_failed'):
            self.assertNotIn(key, saved)
        for key in ('store_dlc_left_out', 'store_dlc', 'store_dlc_failed'):
            self.assertNotIn(key, self.entry())

    def test_dlc_with_nothing_to_download_is_not_left_out(self):
        dlc_cache()
        self.get.routes[f'{epic.LAUNCHER}/assets/Windows'] = []
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn('Owned DLC not installed', out)
        self.assertNotIn('store_dlc_left_out', self.entry())


if __name__ == '__main__':
    unittest.main()
