"""Store installs 6 (w-208): verify and repair a store game's files, and
update it to a newer build fetching only what changed. Over the same fake GOG
and fake prefix as the install tests (tests/test_gog_content.py)."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import json
import os
import shutil
import unittest
from unittest import mock

from nexus import features, net
from nexus.sources import gog_content as gc
from tests import test_gog_content as tg
from tests import test_store_native as tn
from tests.test_gog_content import FakeGet


class StoreBase(tg.InstallBase):
    """A game installed through --store-install, then the verify/update flags."""

    SPEC = 'gog:1000002'

    def setUp(self):
        super().setUp()
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.game = self.base / 'sample-bento'
        self.root = self.game / 'pfx/drive_c/Games/sample-bento'
        self.served.clear()

    def store_cmd(self, flag, *extra, get=None):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli(flag, self.SPEC, '--json', '--install-dir', str(self.base), *extra,
                            get=get)

    def keys(self, data: bytes) -> set:
        return {c['compressedMd5'] for c in self.world.chunks(data)}


class Verify(StoreBase):
    def verify(self, **kw):
        code, out, err = self.store_cmd('--store-verify', **kw)
        result = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
        return code, (result[-1] if result else None), out, err

    def test_corrupt_file_refetched_alone(self):
        exe = self.root / 'bin/game.exe'
        data = bytearray(exe.read_bytes())
        data[10] ^= 0xFF                                    # one byte, same size
        exe.write_bytes(bytes(data))
        code, result, out, err = self.verify()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((result['broken'], result['repaired']), (1, 1))
        self.assertGreaterEqual(result['checked'], 4)
        self.assertEqual(set(self.served), self.keys(self.world.exe))      # that file's chunks only
        self.assertEqual(exe.read_bytes(), self.world.exe)
        events = [json.loads(line.split(' ', 2)[2]) for line in out.splitlines()
                  if line.startswith('@nexus progress ')]
        self.assertTrue(events and set(events[-1]) >= {'written', 'expected'})
        self.served.clear()
        self.assertEqual(self.verify()[1]['broken'], 0)
        self.assertEqual(self.served, [])

    def test_missing_file_refetched(self):
        pak = self.root / 'data/level1.pak'
        pak.unlink()
        code, result, out, err = self.verify()
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), out + err)
        self.assertEqual(pak.read_bytes(), self.world.game['data/level1.pak'])
        self.assertEqual(set(self.served), self.keys(self.world.game['data/level1.pak']))

    def test_nothing_broken_needs_no_network(self):
        code, result, out, err = self.verify(get=FakeGet({}))      # any request raises
        self.assertEqual((code, result['broken'], result['repaired']), (0, 0, 0), out + err)

    def test_without_the_saved_file_the_installed_build_is_resolved(self):
        (self.game / '.nexus' / 'store-manifest.json').unlink()
        (self.root / 'data/level1.pak').write_bytes(b'x' * 700)
        code, result, out, err = self.verify()
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), out + err)
        self.assertTrue((self.game / '.nexus' / 'store-manifest.json').is_file())   # kept now

    def test_a_build_the_store_dropped_says_to_update(self):
        (self.game / '.nexus' / 'store-manifest.json').unlink()
        self.reg.write_text(self.reg.read_text().replace('"store_build": "4444"',
                                                         '"store_build": "1111"'))
        code, result, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn('update', result['error']['message'].lower())

    def test_a_fetch_that_fails_exits_1_and_leaves_the_rest(self):
        pak = self.root / 'data/level1.pak'
        pak.write_bytes(b'x' * 700)
        self.fail_key, self.fail_after = next(iter(self.keys(self.world.game['data/level1.pak']))), 0
        code, result, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn('error', result)
        for bad in ('://', 'fake-', '?', 'token='):
            self.assertNotIn(bad, out + err)

    def test_refused_while_an_update_is_unfinished(self):
        self.reg.write_text(self.reg.read_text().replace(
            '"store_build": "4444"', '"store_build": "4444", "store_updating": "5555"'))
        code, result, out, err = self.verify()
        self.assertEqual((code, result['error']['kind']), (1, 'busy'))

    def test_not_a_store_game_is_refused(self):
        code, out, err = self.run_cli('--store-verify', 'gog:42', '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error']['kind'], 'missing')
        code, out, err = self.run_cli('--store-verify', 'nonsense', '--json')
        self.assertEqual(code, 2)


class UpdateBase(tg.InstallBase):
    """Build 3333 (2.53) installed while the store lists nothing newer; then
    build 4444 (2.54) appears: one file changed, one added, one dropped."""

    SPEC = 'gog:1000002'

    def setUp(self):
        super().setUp()
        w, P = self.world, tg.pattern
        self.old = {'bin/game.exe': w.exe, 'data/level1.pak': P(2, 700), 'data/old.dat': P(8, 200)}
        self.new = {'bin/game.exe': w.exe, 'data/level1.pak': P(9, 700), 'data/new.pak': P(10, 300)}
        w.game = self.old
        old_routes = w.routes(self.serve)
        w.game = self.new
        routes = w.routes(self.serve)
        build = tg.fx('build_1000002.json')                 # 3333: the old depots, own hashes
        build['buildId'] = '3333'
        for depot_, n in zip(build['depots'], (0x20, 0x21, 0x22)):
            depot_['manifest'] = tg.h(n)
        for src, n in ((0x10, 0x20), (0x11, 0x21), (0x12, 0x22)):
            routes[tg.meta(tg.h(n))] = old_routes[tg.meta(tg.h(src))]
        routes[tg.meta(tg.h(0x91))] = tg.z(build)
        self.newest = False
        routes[tg.BUILDS] = lambda url: self.builds()
        self.get = FakeGet(routes)
        self.root = self.base / 'sample-bento/pfx/drive_c/Games/sample-bento'
        self.game = self.base / 'sample-bento'

    def builds(self) -> dict:
        data = tg.fx('builds_1000002.json')
        if not self.newest:
            data['items'] = [i for i in data['items'] if i['build_id'] != '4444']
        return data

    def installed_old(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['store_build'], '3333')
        self.served.clear()
        self.tools.clear()
        self.newest = True

    def keys(self, data: bytes) -> set:
        return {c['compressedMd5'] for c in self.world.chunks(data)}

    def update(self, *extra, get=None):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli('--store-update', self.SPEC, '--yes', '--install-dir',
                            str(self.base), *extra, get=get)


class Update(UpdateBase):
    def test_253_to_254_fetches_only_changed_chunks(self):
        self.installed_old()
        self.assertTrue((self.root / 'data/old.dat').is_file())
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(set(self.served),
                         self.keys(self.new['data/level1.pak']) | self.keys(self.new['data/new.pak']))
        self.assertEqual(len(self.served), len(set(self.served)))
        for rel, data in self.new.items():
            self.assertEqual((self.root / rel).read_bytes(), data, rel)
        self.assertFalse((self.root / 'data/old.dat').exists())
        e = self.entry()
        self.assertEqual((e['store_build'], e['store_version']), ('4444', '2.54'))
        self.assertNotIn('store_updating', e)
        saved = json.loads((self.game / '.nexus/store-manifest.json').read_text())
        self.assertEqual((saved['build'], saved['version']), ('4444', '2.54'))
        self.assertEqual([t[0] for t in self.tools], ['ISI'])           # its script runs again
        self.assertEqual(self.tools[0][2][self.tools[0][2].index('/buildId=4444')], '/buildId=4444')

    def test_up_to_date_is_a_no_op(self):
        self.installed_old()
        self.newest = False
        before = self.entry()
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertIn('up to date', out.lower())
        self.assertEqual((self.served, self.tools), ([], []))
        self.assertEqual(self.entry(), before)

    def test_cut_update_resumes_and_flags_updating(self):
        self.installed_old()
        self.fail_key, self.fail_after = next(iter(self.keys(self.new['data/new.pak']))), 1
        code, out, err = self.update()
        self.assertEqual(code, 1, out + err)
        e = self.entry()
        self.assertEqual((e['store_build'], e['store_updating']), ('3333', '4444'))
        self.assertEqual(self.tools, [])
        self.fail_key = None
        got = list(self.served)
        self.served.clear()
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(set(self.served), self.keys(self.new['data/new.pak']))
        self.assertFalse(set(got) & set(self.served) - self.keys(self.new['data/new.pak']))
        e = self.entry()
        self.assertEqual((e['store_build'], e.get('store_updating')), ('4444', None))
        for rel, data in self.new.items():
            self.assertEqual((self.root / rel).read_bytes(), data, rel)

    def test_a_missing_old_program_only_warns(self):
        self.installed_old()
        exe = self.root / 'bin/game.exe'
        self.reg.write_text(self.reg.read_text().replace(str(exe), str(self.root / 'bin/gone.exe')))
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['store_build'], '4444')

    def test_not_installed_is_refused_and_no_address_leaks(self):
        code, out, err = self.run_cli('--store-update', 'gog:42', '--yes', '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'missing'))
        self.installed_old()
        self.fail_key, self.fail_after = next(iter(self.keys(self.new['data/new.pak']))), 0
        code, out, err = self.update('--log')
        self.assertEqual(code, 1)
        for bad in ('://', 'fake-', '?', 'token='):
            self.assertNotIn(bad, out + err)


class Cli(UpdateBase):
    def test_windows_refuses_a_prefix_game_cleanly(self):
        """The Windows edition manages its own store installs
        (test_store_windows), never one in a Wine prefix."""
        self.assertEqual(self.install()[0], 0)
        self.get.calls.clear()
        for flag in ('--store-update', '--store-verify'):
            with self.subTest(flag), mock.patch.object(
                    features, 'has', lambda name: name not in ('proton', 'native_games')):
                code, out, err = self.run_cli(flag, self.SPEC, '--json', '--install-dir',
                                              str(self.base))
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(out)['error']['kind'], 'unsupported')
                self.assertEqual(self.get.calls, [])

    def test_flags_are_internal(self):
        from nexus.cli import entry
        acts = {o: a for a in entry.build_parser()._actions for o in a.option_strings}
        for flag in ('--store-update', '--store-verify'):
            self.assertTrue(acts[flag].help.startswith('Internal (used by the app)'), flag)


class NativeStoreBase(tn.NativeInstallBase):
    """A game installed natively (its Linux installer), then the verify and
    update flags."""

    def setUp(self):
        super().setUp()
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.cdn.seen.clear()
        self.get.calls.clear()

    def store_cmd(self, flag, *extra, get=None):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli(flag, self.SPEC, '--json', '--yes', '--install-dir', str(self.base),
                            *extra, get=get)

    def result(self, out):
        lines = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
        return lines[-1] if lines else None


class NativeVerify(NativeStoreBase):
    def test_native_from_saved_manifest(self):
        pak, sample = self.root / 'game/data/level1.pak', self.root / 'game/bin/sample'
        pak.write_bytes(b'x' * 10)
        sample.unlink()
        code, out, err = self.store_cmd('--store-verify')
        result = self.result(out)
        self.assertEqual(code, 0, out + err)
        self.assertEqual((result['broken'], result['repaired']), (2, 2))
        self.assertEqual(len(self.cdn.seen), 1)                  # the installer, once
        self.assertEqual(pak.read_bytes(), tn.GAME['game/data/level1.pak'])
        self.assertEqual(sample.read_bytes(), tn.GAME['game/bin/sample'])
        self.assertTrue(os.access(self.root / 'start.sh', os.X_OK))
        self.assertEqual(list(self.game.rglob('installer-*')), [])
        self.cdn.seen.clear()
        code, out, err = self.store_cmd('--store-verify', get=FakeGet({}))     # any request raises
        self.assertEqual((code, self.result(out)['broken']), (0, 0), out + err)
        self.assertEqual(self.cdn.seen, [])

    def test_a_version_the_store_dropped_says_to_update(self):
        (self.root / 'game/data/level1.pak').write_bytes(b'x' * 10)
        self.VERSION = '2.55'
        code, out, err = self.store_cmd('--store-verify')
        self.assertEqual(code, 1)
        self.assertEqual(self.result(out)['error']['kind'], 'gone')
        self.assertEqual(self.cdn.seen, [])

    def test_repair_checks_the_room_for_the_whole_installer(self):
        (self.root / 'game/data/level1.pak').write_bytes(b'x' * 10)
        free = shutil.disk_usage(self.tmp)._replace(free=len(self.sh) - 1)
        with mock.patch.object(shutil, 'disk_usage', return_value=free):
            code, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, self.result(out)['error']['kind']), (1, 'disk'))
        self.assertEqual(self.cdn.seen, [])                       # nothing was fetched

    def test_a_failed_repair_leaks_nothing(self):
        (self.root / 'game/data/level1.pak').write_bytes(b'x' * 10)
        self.sum_md5 = '0' * 32
        code, out, err = self.store_cmd('--store-verify')
        self.assertEqual(code, 1)
        for bad in ('://', 'SIGNED', 'token'):
            self.assertNotIn(bad, out + err)

    def test_refused_while_an_update_is_unfinished(self):
        self.reg.write_text(self.reg.read_text().replace(
            '"store_build": "2.54"', '"store_build": "2.54", "store_updating": "2.55"'))
        code, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, self.result(out)['error']['kind']), (1, 'busy'))


class NativeUpdate(NativeStoreBase):
    NEW = {'start.sh': tn.GAME['start.sh'], 'game/bin/sample': tn.GAME['game/bin/sample'],
           'game/data/level1.pak': b'changed' * 300, 'game/data/new.pak': b'brand new' * 20}

    def setUp(self):
        super().setUp()
        self.old = {**tn.GAME, 'game/data/old.dat': b'dropped soon'}
        # the installed version has a file the next one drops
        shutil.rmtree(self.base)
        self.reg.unlink()
        self.sh = tn.mojo_sh(self.old)
        self.cdn.data = self.sh
        self.assertEqual(self.install()[0], 0)
        self.assertTrue((self.root / 'game/data/old.dat').is_file())
        self.VERSION = '2.55'
        self.sh = tn.mojo_sh(self.NEW)
        self.cdn.data = self.sh
        self.cdn.seen.clear()

    def update(self, *extra, get=None):
        return self.store_cmd('--store-update', *extra, get=get)

    def test_native_reextracts_and_drops_old(self):
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        for rel, data in self.NEW.items():
            self.assertEqual((self.root / rel).read_bytes(), data, rel)
        self.assertFalse((self.root / 'game/data/old.dat').exists())
        self.assertTrue(os.access(self.root / 'start.sh', os.X_OK))
        e = self.entry()
        self.assertEqual((e['store_build'], e['store_version'], e['platform']),
                         ('2.55', '2.55', 'linux'))
        self.assertNotIn('store_updating', e)
        saved = json.loads((self.game / '.nexus/store-manifest.json').read_text())
        self.assertEqual((saved['build'], saved['version'], saved['platform']),
                         ('2.55', '2.55', 'linux'))
        self.assertEqual(list(self.game.rglob('installer-*')), [])
        self.assertEqual(self.tools, [])
        self.assertEqual(len(self.cdn.seen), 1)
        code, out, err = self.store_cmd('--store-verify', get=FakeGet({}))
        self.assertEqual((code, self.result(out)['broken']), (0, 0), out + err)

    def test_up_to_date_is_a_no_op(self):
        self.VERSION = '2.54'
        before = self.entry()
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertIs(self.result(out)['updated'], False)
        self.assertEqual((self.cdn.seen, self.entry()), ([], before))

    def test_cut_update_resumes_and_flags_updating(self):
        self.cdn.cut = 300
        code, out, err = self.update()
        self.assertEqual(code, 1, out + err)
        e = self.entry()
        self.assertEqual((e['store_build'], e['store_updating']), ('2.54', '2.55'))
        self.assertTrue((self.root / 'game/data/old.dat').is_file())     # nothing touched yet
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.cdn.seen[1][1].get('Range'), 'bytes=300-')
        e = self.entry()
        self.assertEqual((e['store_build'], e.get('store_updating')), ('2.55', None))

    def test_the_daily_check_compares_installer_versions(self):
        from nexus import storeupdates
        entry = {**self.entry(), 'slug': 'sample-bento'}
        cache = storeupdates.cache_path()
        self.addCleanup(lambda: cache.unlink(missing_ok=True))
        cache.unlink(missing_ok=True)
        self.get.calls.clear()
        with mock.patch.object(net, 'get', self.get):
            storeupdates.check([entry])
        self.assertEqual(storeupdates.updates([entry]),
                         {'sample-bento': {'build': '2.55', 'version': '2.55'}})
        self.assertEqual(self.get.urls('content-system'), [])         # not the build list


class NativeEdition(NativeStoreBase):
    def test_windows_edition_refuses_native_management(self):
        with mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS)):
            for flag in ('--store-update', '--store-verify'):
                code, out, err = self.store_cmd(flag, get=FakeGet({}))
                self.assertEqual((code, self.result(out)['error']['kind']), (1, 'unsupported'))


if __name__ == '__main__':
    unittest.main()
