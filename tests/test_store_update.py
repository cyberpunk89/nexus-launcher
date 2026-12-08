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
from nexus.sources import epic_content as ec
from nexus.sources import gog_content as gc
from tests import epic_bytes as eb
from tests import test_epic_content as tec
from tests import test_gog_content as tg
from tests import test_store_install as tsi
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

    def test_update_and_verify_refuse_a_running_game(self):
        """As uninstall does (the GUI greys them out while playing)."""
        self.assertEqual(self.install()[0], 0)
        self.get.calls.clear()
        for flag in ('--store-update', '--store-verify'):
            with self.subTest(flag), \
                    mock.patch('nexus.cli.sunshine.game_processes', return_value=[4242]):
                code, out, err = self.run_cli(flag, self.SPEC, '--json', '--yes',
                                              '--install-dir', str(self.base))
                self.assertEqual(code, 1, out + err)
                self.assertEqual(json.loads(out)['error']['kind'], 'running')
                self.assertIn("is running", json.loads(out)['error']['message'])
                self.assertEqual(self.get.calls, [])

    def test_one_install_update_or_verify_at_a_time(self):
        """The CLI and the GUI on the same game: the second is refused, and
        the lock goes with the run."""
        from nexus import platform
        from nexus.cli import storeinstall
        game = self.base / 'sample-bento'
        storeinstall._lock_path(game).parent.mkdir(parents=True, exist_ok=True)
        with platform.file_lock(storeinstall._lock_path(game)):
            code, out, err = self.install('--json')
            self.assertEqual(code, 1, out + err)
            self.assertEqual(json.loads(out.splitlines()[-1])['error']['kind'], 'busy')
            self.assertFalse(game.exists())
        self.assertEqual(self.install()[0], 0)
        with platform.file_lock(storeinstall._lock_path(game)):
            for flag in ('--store-update', '--store-verify'):
                with self.subTest(flag):
                    code, out, err = self.run_cli(flag, self.SPEC, '--json', '--yes',
                                                  '--install-dir', str(self.base))
                    self.assertEqual(code, 1, out + err)
                    error = json.loads(out.splitlines()[-1])['error']
                    self.assertEqual(error['kind'], 'busy')
                    self.assertIn("already being installed or updated", error['message'])
        code, out, err = self.run_cli('--store-verify', self.SPEC, '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)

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


# --- Epic (w-233): verify, repair and update over the fake CDN ----------------

NEW_DATA = bytes([7]) * 400


class PathCdn(tec.FakeCdn):
    """A FakeCdn that remembers the chunk files it was asked for."""

    def __init__(self, files, down=()):
        super().__init__(files, down)
        self.chunks = []

    def get(self, url, **kw):
        from urllib.parse import urlsplit
        path = urlsplit(url).path
        if path.endswith('.chunk'):
            self.chunks.append(path.rsplit('/', 1)[-1])
        return super().get(url, **kw)


def no_md5(items):
    return [{k: v for k, v in f.items() if k != 'md5'} for f in items]


def epic_world(datas, files, **meta):
    """(manifest bytes, {cdn path: bytes}) of a build with `datas` as chunks."""
    raw = tec.build(m=eb.meta(**{**tsi.PREREQ, **meta}), files=files,
                    chunks=tec.chunks_for(datas))
    m = ec.load(raw, {})
    out = {'/Builds/Demo/man.manifest': raw}
    for d, c in zip(datas, m.chunks.values()):
        out['/Builds/Demo/' + ec.chunk_path(c, m.version)] = eb.chunk(d, eb._unwords(c.key))
    return raw, out, m


class EpicBase(tsi.EpicInstallBase):
    """Epic build 1.0 installed (tests.test_store_install.EpicInstallBase's
    fakes); `go_live` then makes the store list another build."""

    def setUp(self):
        super().setUp()
        self.cdn = PathCdn(self.files)
        ec._RESOLVED.clear()
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.game = self.base / 'demo-game'
        self.root = self.game / 'pfx/drive_c/Games/demo-game'
        self.cdn.chunks.clear()
        self.tools.clear()
        self.get.calls.clear()

    def go_live(self, raw, files, build='2.0'):
        self.get.routes[tsi.INFO] = tec.record(raw, buildVersion=build)
        self.get.routes['https://cdn-one.example/Builds/Demo/man.manifest'] = raw
        self.cdn.files = {**self.cdn.files, **files}
        ec._RESOLVED.clear()

    def chunk_files(self, *indexes):
        """The CDN file names of chunks of the first world (by index)."""
        m = ec.load(tec.build(), {})
        keys = list(m.chunks.values())
        return {ec.chunk_path(keys[i], m.version).rsplit('/', 1)[-1] for i in indexes}

    def result(self, out):
        lines = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
        return lines[-1] if lines else None

    def store_cmd(self, flag, *extra):
        from nexus.cli import common
        common.use_logger(common.Logger())
        code, out, err = self.run_cli(flag, 'epic:Demo', '--json', '--install-dir',
                                      str(self.base), *extra)
        return code, self.result(out), out, err

    def corrupt(self, rel):
        path = self.root / rel
        data = bytearray(path.read_bytes())
        data[3] ^= 0xFF
        path.write_bytes(bytes(data))
        return path


class EpicVerify(EpicBase):
    def test_no_saved_manifest_and_newer_live_build_says_update_first(self):
        (self.game / '.nexus/store-manifest.json').unlink()
        raw, files, _ = epic_world(tec.DATA + [NEW_DATA], no_md5(tec.files()))
        self.go_live(raw, files)
        self.corrupt('Game/Data/part.bin')
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, result['error']['kind']), (1, 'gone'), out + err)
        self.assertIn('update', result['error']['message'].lower())
        self.assertEqual(self.cdn.chunks, [])               # nothing was fetched

    def test_no_saved_manifest_and_same_live_build_is_resolved(self):
        (self.game / '.nexus/store-manifest.json').unlink()
        self.corrupt('Game/Data/part.bin')
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), out + err)
        self.assertTrue((self.game / '.nexus/store-manifest.json').is_file())

    def test_corrupted_file_refetched_alone(self):
        path = self.corrupt('Game/Data/part.bin')
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), out + err)
        self.assertEqual(path.read_bytes(), tec.DATA[1][200:] + tec.DATA[2])
        self.assertEqual(set(self.cdn.chunks), self.chunk_files(1, 2))
        self.assertEqual(len(self.cdn.chunks), 2)
        self.cdn.chunks.clear()
        self.assertEqual(self.store_cmd('--store-verify')[1]['broken'], 0)
        self.assertEqual(self.cdn.chunks, [])

    def test_nothing_broken_needs_no_network(self):
        self.get = FakeGet({})                              # any request raises
        self.cdn = PathCdn({})
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual((code, result['broken'], result['repaired']), (0, 0, 0), out + err)
        self.assertEqual(self.get.calls, [])

    def test_repair_after_epic_moved_on_says_update_first(self):
        keep = [f for f in no_md5(tec.files()) if f['name'] != 'Game/Data/part.bin']
        raw, files, _ = epic_world(tec.DATA[:2], keep)      # the new build dropped chunk 2
        self.go_live(raw, files)
        self.corrupt('Game/Data/part.bin')
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual(code, 1, out + err)
        self.assertIn('update', result['error']['message'].lower())
        for bad in ('://', '?', 'QTOK', tec.TOKEN):
            self.assertNotIn(bad, out + err)


class EpicUpdate(EpicBase):
    def update(self):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli('--store-update', 'epic:Demo', '--yes', '--install-dir',
                            str(self.base), '--no-steam', '--no-heroic', '--no-desktop',
                            '--no-artwork')

    def build2(self, **meta):
        extra = [dict(name='Game/Data/new.bin', sha1=__import__('hashlib').sha1(NEW_DATA).digest(),
                      parts=[(eb.guid(4), 0, len(NEW_DATA))])]
        return epic_world(tec.DATA + [NEW_DATA], no_md5(tec.files()) + extra, build='2.0', **meta)

    def test_fetches_only_changed_chunks(self):
        raw, files, m = self.build2()
        self.go_live(raw, files)
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        new_key = [c for c in m.chunks.values() if c.window == len(NEW_DATA)][0]
        self.assertEqual(self.cdn.chunks,
                         [ec.chunk_path(new_key, m.version).rsplit('/', 1)[-1]])
        self.assertEqual((self.root / 'Game/Data/new.bin').read_bytes(), NEW_DATA)
        e = self.entry()
        self.assertEqual((e['store_build'], e['store_version']), ('2.0', '2.0'))
        saved = json.loads((self.game / '.nexus/store-manifest.json').read_text())
        self.assertEqual((saved['build'], saved['deps']), ('2.0', ['prereq:pre-1']))

    def test_prereq_not_rerun_and_epic_extra_refreshed(self):
        raw, files, _ = self.build2(cmd='-fast -newer')
        self.go_live(raw, files)
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.tools, [])                    # the prerequisite ran once, at install
        self.assertEqual(self.entry()['epic'], {'ns': 'nsdemo', 'item': 'itemdemo',
                                                'args': ['-fast', '-newer'],
                                                'offline': False, 'ot': False})

    def test_new_exe_rewrites_launcher(self):
        old = [f for f in no_md5(tec.files()) if f['name'] != 'Game/Bin/game.exe']
        old.append(dict(name='Game/Bin/game2.exe', sha1=__import__('hashlib').sha1(
            tec.DATA[0][:600]).digest(), flags=4, parts=[(tec.G[0], 0, 600)]))
        raw, files, _ = epic_world(tec.DATA, old, build='2.0', exe='Game/Bin/game2.exe')
        self.go_live(raw, files)
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        exe = self.root / 'Game/Bin/game2.exe'
        self.assertEqual(self.entry()['exe'], str(exe))
        self.assertIn('game2.exe', (self.game / 'launch.sh').read_text())
        self.assertFalse((self.root / 'Game/Bin/game.exe').exists())

    def test_a_chosen_program_that_is_still_there_stays(self):
        raw, files, _ = epic_world(tec.DATA, no_md5(tec.files()), build='2.0',
                                   exe='Game/Data/tail.bin')
        self.go_live(raw, files)
        before = self.entry()['exe']
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['exe'], before)


class EpicUninstall(EpicBase):
    def test_removes_folder_and_manifest(self):
        ovt = self.root.parents[2] / 'nexus/epic/nsdemoitemdemo.ovt'   # drive_c/nexus/epic
        ovt.parent.mkdir(parents=True)
        ovt.write_bytes(b'x')                       # a token a killed run left behind
        self.assertTrue((self.game / '.nexus/store-manifest.json').is_file())
        code, out, err = self.run_cli('--uninstall', 'demo-game', '--yes', '--install-dir',
                                      str(self.base), '--no-steam', '--no-heroic')
        self.assertEqual(code, 0, out + err)
        self.assertFalse(self.game.exists())        # the folder, its manifest and the .ovt
        self.assertIsNone(self.entry())
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), [])


class EpicSaved(EpicBase):
    def test_a_resolved_manifest_keeps_the_prereq_key(self):
        (self.game / '.nexus/store-manifest.json').unlink()
        self.corrupt('Game/Data/part.bin')
        code, result, out, err = self.store_cmd('--store-verify')
        self.assertEqual(code, 0, out + err)
        saved = json.loads((self.game / '.nexus/store-manifest.json').read_text())
        self.assertEqual(saved['deps'], ['prereq:pre-1'])       # not run again by the next update

    def test_gog_ids_are_digits_epic_ones_are_names(self):
        code, result, out, err = self.run_cli('--store-verify', 'gog:abc', '--json')[0], None, None, None
        self.assertEqual(code, 2)


class EpicAdopted(EpicBase):
    """A game Heroic installed and Nexus adopted: Heroic keeps its files."""

    def setUp(self):
        super().setUp()
        self.reg.write_text(self.reg.read_text().replace('"store": "epic"',
                                                         '"store": "epic", "adopted": "heroic"'))
        self.get.calls.clear()

    def test_verify_and_update_point_to_heroic(self):
        for flag in ('--store-verify', '--store-update'):
            with self.subTest(flag):
                code, result, out, err = self.store_cmd(flag)
                self.assertEqual((code, result['error']['kind']), (1, 'managed'), out + err)
                self.assertIn('Heroic keeps this copy', result['error']['message'])
        self.assertEqual((self.get.calls, self.cdn.chunks), ([], []))
        self.assertEqual(self.entry()['store_build'], '1.0')


if __name__ == '__main__':
    unittest.main()
