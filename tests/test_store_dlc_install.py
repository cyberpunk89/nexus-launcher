"""DLC that installs with a store game and is added or removed later (w-249):
GOG's Windows build (depots), GOG's Linux build (the DLC's own installer) and
Epic (the DLC's own build), over the same fakes as the install tests. Every id
and name here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import json
import os
import shutil
import time
import unittest
from unittest import mock

from nexus import net
from nexus.cli import storeinstall as si
from nexus.sources import account, epic, epic_content as ec, gog, gog_content as gc
from tests import test_dlc_content as tdc
from tests import test_epic_content as tec
from tests import test_gog_content as tg
from tests import test_store_install as tsi
from tests import test_store_native as tn
from tests import test_store_update as tu
from tests.test_gog_content import FakeGet

HATS, MAPS, SOUND = '1000003', '1000004', '1000005'
PRODUCTS = [tdc.BASE, tdc.HATS, tdc.MAPS, {'name': 'Bento Soundtrack', 'productId': SOUND}]


class DlcWorld(tg.World):
    """The Sample Bento world plus two DLC with depots (Hats: files and a
    script; Maps: files) and an owned soundtrack that has nothing to download."""

    def __init__(self):
        super().__init__()
        self.hats = {'dlc/hats.pak': tg.pattern(11, 500)}
        self.hats_script = {'support/goggame-1000003.script': tg.pattern(12, 60)}
        self.maps = {'dlc/maps.pak': tg.pattern(13, 800), 'dlc/extra.dat': tg.pattern(14, 100)}
        self.maps_old = {'dlc/maps.pak': tg.pattern(15, 800), 'dlc/gone.dat': tg.pattern(16, 90),
                         'dlc/extra.dat': tg.pattern(14, 100)}

    def routes(self, serve):
        r = super().routes(serve)
        build = tg.fx('build_1000002.json')
        build['products'] = PRODUCTS
        build['depots'] += [tdc.dlc_depot(HATS, 0x40, 500, 300), tdc.dlc_depot(HATS, 0x41, 60, 50),
                            tdc.dlc_depot(MAPS, 0x42, 900, 700)]
        r[tg.meta(tg.h(0x92))] = tg.z(build)
        r[tg.meta(tg.h(0x40))] = self.depot(self.hats)
        r[tg.meta(tg.h(0x41))] = self.depot(self.hats_script, ['support'])
        r[tg.meta(tg.h(0x42))] = self.depot(self.maps)
        r[tg.meta(tg.h(0x43))] = self.depot(self.maps_old)
        for pid in (HATS, MAPS):
            r[f'{tg.CONTENT}/products/{pid}/secure_link'] = tg.secure(
                params={'expires_at': int(time.time()) + 86400})
        return r


class GogDlc(tg.InstallBase):
    def setUp(self):
        super().setUp()
        self.world = DlcWorld()
        self.get = FakeGet(self.world.routes(self.serve))
        path = gog.owned_path()
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, 'owned_ids': ['1000002', HATS, MAPS, SOUND]}))
        self.game = self.base / 'sample-bento'
        self.root = self.game / 'pfx/drive_c/Games/sample-bento'

    def saved(self):
        return json.loads((self.game / '.nexus/store-manifest.json').read_text())

    def keys(self, files: dict) -> set:
        return {c['compressedMd5'] for data in files.values() for c in self.world.chunks(data)}


class Install(GogDlc):
    def test_every_owned_dlc_installs_by_default(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        for rel, data in {**self.world.hats, **self.world.maps}.items():
            self.assertEqual((self.root / rel).read_bytes(), data, rel)
        self.assertEqual((self.game / 'pfx/drive_c/nexus/gog-support/1000002/support/goggame-1000003.script')
                         .read_bytes(), self.world.hats_script['support/goggame-1000003.script'])
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'},
                                          {'id': MAPS, 'name': 'Bento Maps'}])
        for key in ('store_dlc_left_out', 'store_dlc_failed'):
            self.assertNotIn(key, e)
        saved = self.saved()
        self.assertEqual([d['id'] for d in saved['dlc_installed']], [HATS, MAPS])
        self.assertEqual(saved['dlc_installed'][0]['ref'], HATS)
        loaded = si._load_manifest(self.game)
        self.assertEqual([e.path for e in loaded['dlc_installed'][1]['game'].entries],
                         ['dlc/maps.pak', 'dlc/extra.dat'])
        self.assertIn('DLC installed: Bento Hats, Bento Maps', out)
        event = [json.loads(l.split(' ', 2)[2]) for l in out.splitlines()
                 if l.startswith('@nexus installed ')][0]
        self.assertEqual(event['dlc'], ['Bento Hats', 'Bento Maps'])
        self.assertEqual(len(self.get.urls(f'{HATS}/secure_link')), 1)    # the DLC's own address

    def test_the_dlc_that_has_a_script_gets_its_own_isi_run(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual([t[0] for t in self.tools], ['ISI', 'ISI 1000003'])
        args = self.tools[1][2]
        self.assertIn('/ProductId=1000003', args)
        self.assertIn('/buildId=4444', args)

    def test_dlc_none_installs_the_game_alone_and_remembers_what_is_left(self):
        code, out, err = self.install('--dlc', 'none')
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'dlc').exists())
        e = self.entry()
        self.assertEqual(e['store_dlc_left_out'], [{'id': HATS, 'name': 'Bento Hats'},
                                                   {'id': MAPS, 'name': 'Bento Maps'}])
        self.assertNotIn('store_dlc', e)
        self.assertNotIn('dlc_installed', self.saved())
        self.assertEqual(self.get.urls(f'{HATS}/secure_link'), [])      # none asked for
        self.assertIn('Owned DLC not installed: Bento Hats, Bento Maps', out)

    def test_a_list_installs_only_those(self):
        code, out, err = self.install('--dlc', MAPS)
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'dlc/maps.pak').is_file())
        self.assertFalse((self.root / 'dlc/hats.pak').exists())
        e = self.entry()
        self.assertEqual((e['store_dlc'], e['store_dlc_left_out']),
                         ([{'id': MAPS, 'name': 'Bento Maps'}],
                          [{'id': HATS, 'name': 'Bento Hats'}]))
        self.assertEqual([t[0] for t in self.tools], ['ISI'])           # Maps has no script

    def test_the_room_for_the_dlc_is_checked_with_the_game(self):
        self.world.maps['dlc/big.bin'] = bytes(1_000_000)
        self.get = FakeGet(self.world.routes(self.serve))
        free = shutil.disk_usage(self.tmp)._replace(free=1_600_000)    # the game fits, not Maps
        real = si._ships                # Windows has no Proton: count what Proton ships as here
        ships = mock.patch.object(si, '_ships', lambda d, kind: real(d, 'proton'))
        with ships, mock.patch.object(shutil, 'disk_usage', return_value=free):
            code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertFalse(self.base.exists())
        with ships, mock.patch.object(shutil, 'disk_usage', return_value=free):
            self.assertEqual(self.install('--dlc', 'none')[0], 0)

    def test_a_dlc_that_fails_to_download_leaves_the_game_installed(self):
        self.fail_key = self.world.chunks(self.world.maps['dlc/maps.pak'])[0]['compressedMd5']
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'bin/game.exe').is_file())
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        self.assertEqual([(f['id'], f['name']) for f in e['store_dlc_failed']],
                         [(MAPS, 'Bento Maps')])
        self.assertTrue(e['store_dlc_failed'][0]['reason'])
        self.assertEqual(e['store_dlc_left_out'], [{'id': MAPS, 'name': 'Bento Maps'}])
        self.assertIn("Bento Maps wasn't fetched", out)
        for bad in ('https://', 'token'):
            self.assertNotIn(bad, e['store_dlc_failed'][0]['reason'])

    def test_a_dlc_whose_list_gog_wont_give_is_a_failure_not_a_stop(self):
        self.get.routes[tg.meta(tg.h(0x42))] = b'not zlib'
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual([f['id'] for f in e['store_dlc_failed']], [MAPS])
        self.assertEqual([d['id'] for d in e['store_dlc']], [HATS])

    def test_resume_keeps_the_choice(self):
        self.fail_key = self.world.chunks(self.world.exe)[0]['compressedMd5']
        self.assertEqual(self.install('--dlc', HATS)[0], 1)
        marker = json.loads((self.game / '.nexus-incomplete').read_text())
        self.assertEqual(marker['argv'][-2:], ['--dlc', HATS])
        # and the default adds nothing to it
        shutil.rmtree(self.base)
        self.assertEqual(self.install()[0], 1)
        marker = json.loads((self.game / '.nexus-incomplete').read_text())
        self.assertNotIn('--dlc', marker['argv'])


class Manage(GogDlc):
    """--store-dlc: what is installed, and adding and removing later."""

    def cmd(self, *extra, get=None):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli('--store-dlc', 'gog:1000002', '--install-dir', str(self.base), *extra,
                            get=get)

    def listing(self, **kw):
        code, out, err = self.cmd('--json', **kw)
        self.assertEqual(code, 0, out + err)
        return json.loads(out)

    def rows(self, got):
        return {d['id']: d for d in got['dlc']}

    def test_list_says_what_is_installed_and_what_could_be(self):
        self.assertEqual(self.install('--dlc', HATS)[0], 0)
        got = self.listing()
        self.assertEqual((got['checked'], got['error']), (True, None))
        rows = self.rows(got)
        self.assertEqual(list(rows), [HATS, MAPS, SOUND])
        self.assertEqual((rows[HATS]['installed'], rows[HATS]['size'], rows[HATS]['state']),
                         (True, 560, 'ok'))                      # its own list: files and script
        self.assertEqual((rows[MAPS]['installed'], rows[MAPS]['size'], rows[MAPS]['download'],
                          rows[MAPS]['state']), (False, 900, 700, 'ok'))
        self.assertEqual((rows[SOUND]['state'], rows[SOUND]['size']), ('none', 0))

    def test_list_offline_comes_from_the_game_folder(self):
        self.assertEqual(self.install('--dlc', HATS)[0], 0)
        got = self.listing(get=FakeGet({'*': tg.status(503)}))     # GOG can't be reached
        self.assertIs(got['checked'], False)
        self.assertTrue(got['error']['message'])
        rows = self.rows(got)
        self.assertEqual((rows[HATS]['installed'], rows[HATS]['size']), (True, 560))
        self.assertEqual((rows[MAPS]['installed'], rows[MAPS]['state']), (False, 'ok'))
        for bad in ('https://', 'token'):
            self.assertNotIn(bad, json.dumps(got))

    def test_list_without_dlc_is_empty(self):
        self.get.routes[tg.meta(tg.h(0x92))] = tg.z(tg.fx('build_1000002.json'))
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.listing()['dlc'], [])

    def test_add_installs_it_beside_the_game_and_runs_its_script_only(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        self.tools.clear()
        self.served.clear()
        code, out, err = self.cmd('--add', HATS, '--yes', '--log')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root / 'dlc/hats.pak').read_bytes(), self.world.hats['dlc/hats.pak'])
        self.assertEqual([t[0] for t in self.tools], ['ISI 1000003'])      # the game's own isn't rerun
        self.assertEqual(set(self.served), self.keys(self.world.hats) | self.keys(self.world.hats_script))
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        self.assertEqual(e['store_dlc_left_out'], [{'id': MAPS, 'name': 'Bento Maps'}])
        self.assertEqual([d['id'] for d in self.saved()['dlc_installed']], [HATS])
        self.assertEqual(self.saved()['build'], '4444')                    # the game's record stands
        events = [json.loads(l.split(' ', 2)[2]) for l in out.splitlines()
                  if l.startswith('@nexus installed ')]
        self.assertEqual((events[0]['dlc'], events[0]['dlc_change']), (['Bento Hats'], True))
        self.assertIn('Changing DLC for', out)
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json', '--install-dir',
                                      str(self.base), get=FakeGet({}))
        self.assertEqual((code, json.loads(out.splitlines()[-1])['broken']), (0, 0), out + err)

    def test_remove_deletes_its_files_and_nothing_else(self):
        self.assertEqual(self.install()[0], 0)
        (self.root / 'saves').mkdir(exist_ok=True)
        (self.root / 'dlc/mine.txt').write_text('a note')                  # not the DLC's
        code, out, err = self.cmd('--remove', MAPS, '--yes')
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'dlc/maps.pak').exists())
        self.assertFalse((self.root / 'dlc/extra.dat').exists())
        self.assertTrue((self.root / 'dlc/hats.pak').is_file())
        self.assertTrue((self.root / 'dlc/mine.txt').is_file())
        self.assertTrue((self.root / 'bin/game.exe').is_file())
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        self.assertEqual(e['store_dlc_left_out'], [{'id': MAPS, 'name': 'Bento Maps'}])
        self.assertEqual([d['id'] for d in self.saved()['dlc_installed']], [HATS])

    def test_remove_needs_no_network(self):
        self.assertEqual(self.install()[0], 0)
        code, out, err = self.cmd('--remove', HATS, '--yes', get=FakeGet({}))
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'dlc/hats.pak').exists())
        self.assertEqual([d['id'] for d in self.saved()['dlc_installed']], [MAPS])
        self.assertEqual(self.entry()['store_dlc_left_out'], [{'id': HATS, 'name': 'Bento Hats'}])

    def test_add_and_remove_are_one_job(self):
        self.assertEqual(self.install('--dlc', HATS)[0], 0)
        code, out, err = self.cmd('--add', MAPS, '--remove', HATS, '--yes')
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'dlc/maps.pak').is_file())
        self.assertFalse((self.root / 'dlc/hats.pak').exists())
        self.assertEqual(self.entry()['store_dlc'], [{'id': MAPS, 'name': 'Bento Maps'}])
        self.assertEqual(self.entry()['store_dlc_left_out'], [{'id': HATS, 'name': 'Bento Hats'}])

    def test_a_dlc_that_fails_is_recorded_and_the_job_fails_with_its_reason(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        self.fail_key = self.world.chunks(self.world.maps['dlc/maps.pak'])[0]['compressedMd5']
        code, out, err = self.cmd('--add', f'{HATS},{MAPS}', '--yes', '--json')
        self.assertEqual(code, 1)
        e = self.entry()
        self.assertEqual([d['id'] for d in e['store_dlc']], [HATS])
        self.assertEqual([f['id'] for f in e['store_dlc_failed']], [MAPS])
        self.assertEqual(json.loads(out.splitlines()[-1])['error']['kind'], 'network')
        self.fail_key = None                                 # trying again clears the record
        self.assertEqual(self.cmd('--add', MAPS, '--yes')[0], 0)
        self.assertNotIn('store_dlc_failed', self.entry())

    def test_refusals(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        for argv, kind in ((('--add', '999', '--json'), 'input'),            # not yours
                           (('--add', SOUND, '--json'), 'unsupported'),      # nothing to download
                           (('--add', HATS, '--remove', HATS, '--json'), 'input'),
                           (('--add', 'a b', '--json'), 'input')):
            code, out, err = self.cmd(*argv)
            self.assertEqual((code != 0, json.loads(out)['error']['kind']), (True, kind), argv)
        code, out, err = self.run_cli('--store-dlc', 'gog:999', '--json', '--install-dir',
                                      str(self.base))
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'missing'))

    def test_a_game_that_is_running_or_being_installed_is_refused(self):
        self.assertEqual(self.install()[0], 0)
        from nexus.cli import sunshine
        with mock.patch.object(sunshine, 'game_processes', return_value=[123]):
            code, out, err = self.cmd('--remove', HATS, '--json')
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'running'))
        self.assertTrue((self.root / 'dlc/hats.pak').is_file())

    def test_shared_files_stay_with_what_owns_them(self):
        from nexus import depot
        game = depot.Manifest('1', (depot.Entry('a/shared.dat', size=1), depot.Entry('base.dat')))
        dlc = depot.Manifest('1-x', (depot.Entry('A/Shared.dat', size=1), depot.Entry('d.dat')))
        other = depot.Manifest('1-y', (depot.Entry('o.dat'),))
        empty = depot.Manifest('1', ())
        saved = {'game': game, 'support': empty, 'dlc_installed': [
            {'id': 'x', 'game': dlc, 'support': empty}, {'id': 'y', 'game': other, 'support': empty}]}
        keep = si._dlc_files_of_others(saved, {'x'})
        self.assertEqual(keep, {'a/shared.dat', 'base.dat', 'o.dat'})
        self.assertNotIn('o.dat', si._dlc_files_of_others(saved, {'x', 'y'}))


class Verify(GogDlc):
    def verify(self, **kw):
        from nexus.cli import common
        common.use_logger(common.Logger())
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json', '--install-dir',
                                      str(self.base), **kw)
        return code, json.loads([l for l in out.splitlines() if l.startswith('{')][-1]), out + err

    def test_a_damaged_dlc_file_is_fetched_again_from_the_dlcs_own_address(self):
        self.assertEqual(self.install()[0], 0)
        pak = self.root / 'dlc/maps.pak'
        data = bytearray(pak.read_bytes())
        data[3] ^= 0xFF
        pak.write_bytes(bytes(data))
        (self.root / 'dlc/hats.pak').unlink()
        self.served.clear()
        code, result, text = self.verify()
        self.assertEqual((code, result['broken'], result['repaired']), (0, 2, 2), text)
        self.assertEqual(pak.read_bytes(), self.world.maps['dlc/maps.pak'])
        self.assertEqual((self.root / 'dlc/hats.pak').read_bytes(), self.world.hats['dlc/hats.pak'])
        self.assertEqual(set(self.served), self.keys({'a': self.world.maps['dlc/maps.pak'],
                                                      'b': self.world.hats['dlc/hats.pak']}))
        self.assertEqual(self.verify(get=FakeGet({}))[1]['broken'], 0)      # nothing asked now

    def test_a_damaged_support_file_of_a_dlc_is_checked_too(self):
        self.assertEqual(self.install()[0], 0)
        script = self.game / 'pfx/drive_c/nexus/gog-support/1000002/support/goggame-1000003.script'
        script.write_bytes(b'x' * 60)
        code, result, text = self.verify()
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), text)

    def test_the_count_includes_the_dlc_files(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        base_only = self.verify(get=FakeGet({}))[1]['checked']
        shutil.rmtree(self.base)
        self.reg.unlink()
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.verify(get=FakeGet({}))[1]['checked'], base_only + 4)


class Shared(GogDlc):
    """A path the game and a DLC both ship (a patch over a base file): the DLC,
    written later, wins. Checks expect its version, never flip it back, and
    removing the DLC puts the game's own version back."""
    SHARED = 'data/level1.pak'
    verify = Verify.verify
    cmd = Manage.cmd

    def setUp(self):
        super().setUp()
        self.base_version = self.world.game[self.SHARED]
        self.dlc_version = self.world.maps[self.SHARED] = tg.pattern(77, 700)
        self.get.routes.clear()
        self.get.routes.update(self.world.routes(self.serve))
        self.file = self.root / self.SHARED

    def test_it_is_the_dlcs_version_that_is_installed(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.file.read_bytes(), self.dlc_version)

    def test_verify_twice_does_not_flip_the_file_between_the_two(self):
        self.assertEqual(self.install()[0], 0)
        for _ in range(2):
            code, result, text = self.verify(get=self.get)
            self.assertEqual((code, result['broken'], result['repaired']), (0, 0, 0), text)
            self.assertEqual(self.file.read_bytes(), self.dlc_version)

    def test_a_damaged_shared_file_is_repaired_to_the_dlcs_version_once(self):
        self.assertEqual(self.install()[0], 0)
        self.file.write_bytes(b'x' * 700)
        code, result, text = self.verify()
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), text)
        self.assertEqual(self.file.read_bytes(), self.dlc_version)
        self.assertEqual(self.verify(get=FakeGet({}))[1]['broken'], 0)

    def test_removing_the_dlc_puts_the_games_own_version_back(self):
        self.assertEqual(self.install()[0], 0)
        code, out, err = self.cmd('--remove', MAPS, '--yes', '--json')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.file.read_bytes(), self.base_version)
        self.assertFalse((self.root / 'dlc/maps.pak').exists())          # its own files are gone
        code, result, text = self.verify(get=FakeGet({}))                # and the game checks clean
        self.assertEqual((code, result['broken']), (0, 0), text)
        self.assertEqual(self.entry()['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])

    def test_without_later_keeps_each_path_for_its_last_writer(self):
        from nexus import depot
        def m(*paths):
            return depot.Manifest('1', tuple(depot.Entry(p) for p in paths))
        a, b, c = m('x', 'Y', 'z'), m('y', 'w'), m('X')
        out = si._without_later([(a, 'f'), (b, 'f'), (c, 'f')])
        self.assertEqual([[e.path for e in o.entries] for o in out], [['z'], ['y', 'w'], ['X']])
        other = si._without_later([(a, 'f'), (b, 'g')])               # another folder: no overlap
        self.assertEqual([len(o.entries) for o in other], [3, 2])


class Integrity(GogDlc):
    """The list beside the game and the registry agree; a failed DLC job is a failed job."""
    cmd = Manage.cmd

    def damage_list_of(self, dlc_id):
        path = self.game / '.nexus/store-manifest.json'
        data = json.loads(path.read_text())
        for d in data['dlc_installed']:
            if d['id'] == dlc_id:
                d['game'] = {'garbage': True}
        path.write_text(json.dumps(data))

    def test_a_dlc_whose_saved_list_is_unreadable_stays_listed_as_failed(self):
        self.assertEqual(self.install('--dlc', HATS)[0], 0)
        self.damage_list_of(HATS)
        code, out, err = self.cmd('--add', MAPS, '--yes')
        self.assertEqual(code, 0, out + err)
        for failed in (self.saved()['dlc_failed'], self.entry()['store_dlc_failed']):
            self.assertEqual([f['id'] for f in failed], [HATS])
            self.assertIn("file list", failed[0]['reason'])
        self.assertEqual([d['id'] for d in self.saved()['dlc_installed']], [MAPS])
        self.assertEqual(self.entry()['store_dlc'], [{'id': MAPS, 'name': 'Bento Maps'}])

    def test_the_registry_is_left_alone_when_the_list_cant_be_saved(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        before = self.entry()
        real = net.write_atomic

        def write(path, data, *a, **k):
            if str(path).endswith('store-manifest.json'):
                raise OSError("disk full")
            return real(path, data, *a, **k)
        with mock.patch.object(net, 'write_atomic', write):
            code, out, err = self.cmd('--add', HATS, '--yes', '--json')
        self.assertEqual(code, 1, out + err)
        self.assertIn("couldn't be saved", json.loads(out.splitlines()[-1])['error']['message'])
        self.assertEqual(self.entry().get('store_dlc'), before.get('store_dlc'))
        self.assertNotIn('store_dlc', self.entry())

    def test_a_dlc_job_that_fails_never_reports_installed_and_resumes_as_a_dlc_change(self):
        from nexus.cli import repack
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        self.fail_key = self.world.chunks(self.world.maps['dlc/maps.pak'])[0]['compressedMd5']
        seen, data = [], {}
        real_init = repack.InstallReport.begin

        def begin(report):
            data.update(report.data)
            data['_report'] = report
            return real_init(report)
        with mock.patch.object(repack.InstallReport, 'installed',
                               lambda self_, slug: seen.append(slug)), \
                mock.patch.object(repack.InstallReport, 'begin', begin):
            code, out, err = self.cmd('--add', f'{HATS},{MAPS}', '--yes')
        self.assertEqual(code, 1, out + err)
        self.assertEqual(seen, [])                                 # not "installed"
        self.assertNotIn('@nexus installed', out)
        report = data['_report']
        self.assertEqual(report.data['dlc_args'],
                         ['--store-dlc', 'gog:1000002', '--add', f'{HATS},{MAPS}'])
        self.assertTrue(report.data['update'])
        self.assertEqual(report.data.get('end'), 'failed')

    def test_a_successful_job_reports_installed_once(self):
        from nexus.cli import repack
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        seen = []
        with mock.patch.object(repack.InstallReport, 'installed', lambda s_, slug: seen.append(slug)):
            code, out, err = self.cmd('--add', HATS, '--yes')
        self.assertEqual((code, len(seen)), (0, 1), out + err)

    def test_an_already_installed_dlc_is_not_fetched_again_by_add(self):
        self.assertEqual(self.install('--dlc', HATS)[0], 0)
        self.served.clear()
        code, out, err = self.cmd('--add', HATS, '--yes', get=FakeGet({}))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(list(self.served), [])


class Update(tu.UpdateBase):
    """3333 installed with its DLC; 4444 changes one DLC file and drops another."""

    def setUp(self):
        with mock.patch.object(tg, 'World', DlcWorld):
            super().setUp()
        base = tg.fx('build_1000002.json')                 # 3333: the old depots, own hashes
        base['buildId'] = '3333'
        for depot_, n in zip(base['depots'], (0x20, 0x21, 0x22)):
            depot_['manifest'] = tg.h(n)
        base['products'] = PRODUCTS
        base['depots'] += [tdc.dlc_depot(HATS, 0x40, 500, 300), tdc.dlc_depot(HATS, 0x41, 60, 50),
                           tdc.dlc_depot(MAPS, 0x43, 900, 700)]
        self.get.routes[tg.meta(tg.h(0x91))] = tg.z(base)
        for pid in (HATS, MAPS):
            self.get.routes[f'{tg.CONTENT}/products/{pid}/secure_link'] = tg.secure(
                params={'expires_at': int(time.time()) + 86400})
        path = gog.owned_path()
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, 'owned_ids': ['1000002', HATS, MAPS]}))

    def test_an_update_fetches_what_changed_in_the_dlc_too(self):
        self.installed_old()
        self.assertTrue((self.root / 'dlc/gone.dat').is_file())
        self.assertEqual((self.root / 'dlc/maps.pak').read_bytes(), self.world.maps_old['dlc/maps.pak'])
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root / 'dlc/maps.pak').read_bytes(), self.world.maps['dlc/maps.pak'])
        self.assertFalse((self.root / 'dlc/gone.dat').exists())
        self.assertEqual((self.root / 'dlc/hats.pak').read_bytes(), self.world.hats['dlc/hats.pak'])
        got = set(self.served)
        self.assertTrue(self.keys(self.world.maps['dlc/maps.pak']) <= got)
        self.assertFalse(got & self.keys(self.world.hats['dlc/hats.pak']))   # an untouched DLC stays
        saved = json.loads((self.game / '.nexus/store-manifest.json').read_text())
        self.assertEqual([(d['id'], d['game']['build']) for d in saved['dlc_installed']],
                         [(HATS, '4444-1000003'), (MAPS, '4444-1000004')])
        self.assertEqual([d['id'] for d in self.entry()['store_dlc']], [HATS, MAPS])

    def test_an_update_never_brings_a_dlc_you_did_not_pick(self):
        code, out, err = self.install('--dlc', HATS)
        self.assertEqual(code, 0, out + err)
        self.newest = True
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'dlc/maps.pak').exists())
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        self.assertEqual(e['store_dlc_left_out'], [{'id': MAPS, 'name': 'Bento Maps'}])

    def test_a_dlc_the_new_build_dropped_keeps_its_files(self):
        self.installed_old()
        newer = tg.fx('build_1000002.json')
        newer['products'] = PRODUCTS
        newer['depots'] += [tdc.dlc_depot(HATS, 0x40, 500, 300), tdc.dlc_depot(HATS, 0x41, 60, 50)]
        self.get.routes[tg.meta(tg.h(0x92))] = tg.z(newer)         # Maps isn't in 4444
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'dlc/maps.pak').is_file())
        self.assertEqual([d['id'] for d in self.entry()['store_dlc']], [HATS, MAPS])


    def test_a_base_update_leaves_a_path_an_installed_dlc_also_lists_alone(self):
        """The DLC wrote it later, so it keeps it: not overwritten by the new
        base file, not deleted when the new base drops it."""
        w, P = self.world, tg.pattern
        patch, kept = P(77, 700), P(8, 200)
        for maps in (w.maps, w.maps_old):
            maps['data/level1.pak'], maps['data/old.dat'] = patch, kept   # base: changes / drops these
        w.game = self.new
        routes = w.routes(self.serve)
        for n in (0x42, 0x43):
            self.get.routes[tg.meta(tg.h(n))] = routes[tg.meta(tg.h(n))]
        self.installed_old()
        self.assertEqual((self.root / 'data/level1.pak').read_bytes(), patch)
        code, out, err = self.update()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root / 'data/level1.pak').read_bytes(), patch)    # not the new base's
        self.assertEqual((self.root / 'data/old.dat').read_bytes(), kept)        # not deleted
        self.assertTrue((self.root / 'data/new.pak').is_file())                  # the rest did update
        self.assertFalse(set(self.served) & self.keys(self.new['data/level1.pak']))
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json', '--install-dir',
                                      str(self.base), get=FakeGet({}))
        self.assertEqual(json.loads([l for l in out.splitlines() if l.startswith('{')][-1])['broken'], 0)


HATS_SH = 'https://cdn.example.gog.test/linux/dlc-hats.sh?token=SIGNED-HATS&expires=9'
HATS_SUM = 'https://cdn.example.gog.test/linux/dlc-hats.sh.xml?token=SIGNED-HATS-SUM'
HATS_LINK = f'{gc.API}/products/{HATS}/downlink/installer/en1installer0'


class MultiCdn(tn.Cdn):
    """The installer Cdn, serving a different file for each address."""

    def __init__(self, blobs: dict):
        super().__init__(b'')
        self.blobs = blobs

    def __call__(self, req, timeout):
        self.data = next(d for k, d in self.blobs.items() if k in req.full_url)
        return super().__call__(req, timeout)


class NativeDlc(tn.NativeInstallBase):
    """GOG's Linux build: each DLC is a product of its own with its own installer."""
    HATS_FILES = {'game/dlc/hats.pak': tg.pattern(21, 3000)}

    def setUp(self):
        with mock.patch.object(tg, 'World', DlcWorld):
            super().setUp()
        path = gog.owned_path()
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, 'owned_ids': ['1000002', HATS, MAPS, SOUND]}))
        self.hats_version = '1.1'
        self.hats_sh = tn.mojo_sh(self.HATS_FILES)
        self.cdn = MultiCdn({'sample.sh': self.sh, 'dlc-hats.sh': self.hats_sh})
        self.get.routes.update({
            f'{gc.API}/products/{HATS}': lambda url: self.hats_downloads(),
            f'{gc.API}/products/{MAPS}': {'downloads': {'installers': []}},   # no Linux installer
            f'{gc.API}/products/{SOUND}': {'downloads': {'installers': []}},
            HATS_LINK: {'downlink': HATS_SH, 'checksum': HATS_SUM},
            HATS_SUM: lambda url: tn.xml(self.hats_sh)})
        p = mock.patch.object(net, '_open', self.cdn)
        p.start()
        self.addCleanup(p.stop)

    def hats_downloads(self) -> dict:
        return {'downloads': {'installers': [
            {'os': 'linux', 'language': 'en', 'version': self.hats_version,
             'total_size': len(self.hats_sh),
             'files': [{'id': 'en1installer0', 'size': len(self.hats_sh), 'downlink': HATS_LINK}]}]}}

    def saved(self):
        return json.loads((self.game / '.nexus/store-manifest.json').read_text())

    def plan(self, *extra):
        return self.run_cli('--store-install', 'gog:1000002', '--dry-run', '--json',
                            '--install-dir', str(self.base), *extra)

    def test_the_plan_lists_the_dlc_with_a_linux_installer(self):
        code, out, err = self.plan()
        self.assertEqual(code, 0, err)
        got = json.loads(out)
        self.assertEqual(got['choice'], 'linux')
        rows = {d['id']: d for d in got['dlc']}
        self.assertEqual((rows[HATS]['state'], rows[HATS]['size'], rows[HATS]['need']),
                         ('ok', len(self.hats_sh), 2 * len(self.hats_sh)))
        self.assertEqual((rows[MAPS]['state'], rows[SOUND]['state']), ('platform', 'platform'))
        self.assertEqual(got['dlc_install'], [HATS])
        self.assertEqual(got['dlc_left_out'], [])      # nothing it could have installed is left

    def test_install_unpacks_the_dlc_over_the_game(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root / 'game/dlc/hats.pak').read_bytes(), self.HATS_FILES['game/dlc/hats.pak'])
        self.assertTrue((self.root / 'start.sh').is_file())
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        self.assertNotIn('store_dlc_left_out', e)
        rec = self.saved()['dlc_installed'][0]
        self.assertEqual((rec['id'], rec['version'], rec['ref']), (HATS, '1.1', HATS))
        self.assertEqual(list(self.game.rglob('installer-*')), [])
        self.assertEqual(self.tools, [])
        # the DLC didn't touch the game's own list
        self.assertNotIn('game/dlc/hats.pak', {x['path'] for x in self.saved()['game']['entries']})

    def test_dlc_none_leaves_it_out(self):
        code, out, err = self.install('--dlc', 'none')
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'game/dlc').exists())
        self.assertEqual(self.entry()['store_dlc_left_out'], [{'id': HATS, 'name': 'Bento Hats'}])

    def test_verify_repairs_a_dlc_file_from_its_own_installer(self):
        self.assertEqual(self.install()[0], 0)
        pak = self.root / 'game/dlc/hats.pak'
        pak.unlink()
        self.cdn.seen.clear()
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json', '--yes',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        result = json.loads([l for l in out.splitlines() if l.startswith('{')][-1])
        self.assertEqual((result['broken'], result['repaired']), (1, 1))
        self.assertEqual(pak.read_bytes(), self.HATS_FILES['game/dlc/hats.pak'])
        self.assertEqual(len(self.cdn.seen), 1)
        self.assertIn('dlc-hats.sh', self.cdn.seen[0][0])

    def test_update_fetches_a_dlc_whose_installer_is_newer(self):
        self.assertEqual(self.install()[0], 0)
        self.hats_files = {'game/dlc/hats.pak': b'new hats' * 400, 'game/dlc/more.pak': b'm' * 50}
        self.hats_sh = tn.mojo_sh(self.hats_files)
        self.cdn.blobs['dlc-hats.sh'] = self.hats_sh
        self.hats_version = '1.2'
        self.cdn.seen.clear()
        code, out, err = self.run_cli('--store-update', 'gog:1000002', '--yes', '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root / 'game/dlc/hats.pak').read_bytes(), self.hats_files['game/dlc/hats.pak'])
        self.assertTrue((self.root / 'game/dlc/more.pak').is_file())
        self.assertEqual(self.saved()['dlc_installed'][0]['version'], '1.2')
        self.assertEqual(self.saved()['version'], '2.54')              # the game is as it was
        self.assertTrue(all('dlc-hats.sh' in u for u, _ in self.cdn.seen))
        code, out, err = self.run_cli('--store-update', 'gog:1000002', '--yes', '--json',
                                      '--install-dir', str(self.base))
        self.assertIs(json.loads(out.splitlines()[-1])['updated'], False)

    def test_add_and_remove_a_dlc_later(self):
        self.assertEqual(self.install('--dlc', 'none')[0], 0)
        run = lambda *a: self.run_cli('--store-dlc', 'gog:1000002', '--yes', '--install-dir',   # noqa: E731
                                      str(self.base), *a)
        code, out, err = run('--add', HATS)
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / 'game/dlc/hats.pak').is_file())
        self.assertEqual(self.entry()['store_dlc'], [{'id': HATS, 'name': 'Bento Hats'}])
        code, out, err = run('--list', '--json')
        rows = {d['id']: d for d in json.loads(out)['dlc']}
        self.assertEqual((rows[HATS]['installed'], rows[MAPS]['state']), (True, 'platform'))
        code, out, err = run('--add', MAPS)                       # no Linux installer for it
        self.assertEqual(code, 1)
        code, out, err = run('--remove', HATS)
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root / 'game/dlc/hats.pak').exists())
        self.assertTrue((self.root / 'start.sh').is_file())
        self.assertEqual(self.entry()['store_dlc_left_out'], [{'id': HATS, 'name': 'Bento Hats'}])


class NativeShared(NativeDlc):
    """GOG's Linux build when a DLC's installer patches a file the game ships."""
    SHARED = 'game/data/level1.pak'
    PATCH = tg.pattern(31, 400)
    HATS_FILES = {'game/dlc/hats.pak': tg.pattern(21, 3000), SHARED: PATCH}

    def setUp(self):
        super().setUp()
        self.file = self.root / self.SHARED

    def new_base(self, files: dict, version: str):
        self.sh = tn.mojo_sh(files, links={'game/lib.so': 'bin/sample'})
        self.cdn.blobs['sample.sh'] = self.sh
        self.VERSION = version
        self.cdn.seen.clear()

    def verify(self):
        code, out, err = self.run_cli('--store-verify', 'gog:1000002', '--json', '--yes',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        return json.loads([l for l in out.splitlines() if l.startswith('{')][-1])

    def update(self):
        code, out, err = self.run_cli('--store-update', 'gog:1000002', '--yes', '--json',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)

    def test_the_dlcs_version_is_installed_and_verify_twice_keeps_it(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.file.read_bytes(), self.PATCH)
        for _ in range(2):
            self.assertEqual(self.verify()['broken'], 0)
            self.assertEqual(self.file.read_bytes(), self.PATCH)

    def test_update_of_the_game_keeps_the_dlcs_version_of_a_shared_file(self):
        self.assertEqual(self.install()[0], 0)
        self.new_base({**tn.GAME, self.SHARED: b'newer base' * 50}, '2.55')
        self.update()
        self.assertEqual(self.file.read_bytes(), self.PATCH)               # the DLC's, put back
        self.assertEqual(self.saved()['version'], '2.55')
        self.assertTrue(any('dlc-hats.sh' in u for u, _ in self.cdn.seen))  # from its own installer
        self.assertEqual(self.verify()['broken'], 0)

    def test_update_does_not_delete_a_dropped_base_file_a_dlc_lists(self):
        self.assertEqual(self.install()[0], 0)
        self.new_base({k: v for k, v in tn.GAME.items() if k != self.SHARED}, '2.55')
        self.update()
        self.assertEqual(self.file.read_bytes(), self.PATCH)
        self.assertEqual(self.verify()['broken'], 0)

    def test_removing_the_dlc_puts_the_games_version_back(self):
        self.assertEqual(self.install()[0], 0)
        code, out, err = self.run_cli('--store-dlc', 'gog:1000002', '--remove', HATS, '--yes',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.file.read_bytes(), tn.GAME[self.SHARED])
        self.assertFalse((self.root / 'game/dlc/hats.pak').exists())
        self.assertEqual(self.verify()['broken'], 0)


for _name in [n for n in dir(NativeDlc) if n.startswith('test')]:
    if _name not in vars(NativeShared):
        setattr(NativeShared, _name, None)          # only its own tests, not the parent's again


class EpicDlc(tsi.EpicInstallBase):
    """Epic: each DLC is an app of its own (its own build, in the same folder)."""

    def setUp(self):
        super().setUp()
        ec._BUILDS.clear()
        self.addCleanup(ec._BUILDS.clear)
        self.dlc_files = {}
        self.add_dlc('itemdlc1', 'DemoSkins')

    def add_dlc(self, item, app, *, data=tdc.DLC_DATA, file='Game/DLC/skins.pak', build='1.0',
                guid=tdc.DLC_GUID, names=None):
        import hashlib
        from tests import epic_bytes as eb
        chunks = [dict(guid=guid, hash=0xCD01, sha=hashlib.sha1(data).digest(), group=1,
                       window=len(data), size=len(data) // 2 + 5)]
        files = [dict(name=file, sha1=hashlib.sha1(data).digest(), parts=[(guid, 0, len(data))])]
        raw = eb.manifest(16, m=eb.meta(app=app, build=build, exe=''), chunks=chunks, files=files)
        m = ec.load(raw, {})
        self.cdn.files[f'/Builds/{app}/man.manifest'] = raw
        for c in m.chunks.values():
            self.cdn.files[f'/Builds/{app}/' + ec.chunk_path(c, m.version)] = eb.chunk(data, guid)
        self.get.routes[tdc.dlc_info_url(item, app)] = json.dumps({'elements': [{
            'appName': app, 'buildVersion': build, 'hash': hashlib.sha1(raw).hexdigest(),
            'isPreloaded': False, 'labelName': 'Live-Windows',
            'manifests': [{'uri': f'https://cdn-one.example/Builds/{app}/man.manifest',
                           'queryParams': [{'name': 'f_token', 'value': 'QTOKcdn-one'}]}]}]}).encode()
        self.get.routes[f'https://cdn-one.example/Builds/{app}/man.manifest'] = raw
        path = account.owned_path('epic')
        cache = json.loads(path.read_text())
        dlc = [d for d in cache.get('dlc', []) if d['id'] != item]
        dlc.append({'id': item, 'name': (names or {}).get(item, 'Demo Skins'), 'main': 'itemdemo',
                    'app': app, 'ns': 'nsdemo'})
        path.write_text(json.dumps({**cache, 'dlc': dlc}))
        self.dlc_files[app] = (data, file)

    def run_dlc(self, *argv):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli(*argv)

    def install_dlc(self, *extra):
        return self.run_dlc('--store-install', 'epic:Demo', '--yes', '--install-dir',
                            str(self.base), '--no-steam', '--no-heroic', '--no-desktop',
                            '--no-artwork', *extra)

    def root(self):
        return self.base / 'demo-game/pfx/drive_c/Games/demo-game'

    def saved(self):
        return json.loads((self.base / 'demo-game/.nexus/store-manifest.json').read_text())

    def test_the_plan_sizes_the_dlc_and_install_brings_it(self):
        code, out, err = self.run_cli('--store-install', 'epic:Demo', '--dry-run', '--json',
                                      '--install-dir', str(self.base))
        got = json.loads(out)
        self.assertEqual([(d['id'], d['state'], d['size']) for d in got['dlc']],
                         [('itemdlc1', 'ok', 400)])
        self.assertEqual(got['dlc_install'], ['itemdlc1'])
        code, out, err = self.install_dlc()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root() / 'Game/DLC/skins.pak').read_bytes(), tdc.DLC_DATA)
        e = self.entry()
        self.assertEqual(e['store_dlc'], [{'id': 'itemdlc1', 'name': 'Demo Skins'}])
        self.assertNotIn('store_dlc_left_out', e)
        rec = self.saved()['dlc_installed'][0]
        self.assertEqual((rec['ref'], rec['extra'], rec['version']),
                         ('DemoSkins', {'ns': 'nsdemo'}, '1.0'))
        for bad in (tec.TOKEN, 'QTOK'):
            self.assertNotIn(bad, out + err + json.dumps(self.saved()) + self.reg.read_text())

    def test_dlc_none_and_the_unlock_that_has_nothing(self):
        self.add_dlc('itemcoins', 'DemoCoins', names={'itemcoins': 'Demo Coins'})
        self.get.routes[tdc.dlc_info_url('itemcoins', 'DemoCoins')] = net.NetError('HTTP 404', 404)
        code, out, err = self.install_dlc('--dlc', 'none')
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root() / 'Game/DLC').exists())
        self.assertEqual(self.entry()['store_dlc_left_out'],
                         [{'id': 'itemdlc1', 'name': 'Demo Skins'}])   # the coins have nothing to add

    def test_a_cache_from_before_has_no_app_and_epics_asset_list_fills_it_in(self):
        path = account.owned_path('epic')
        cache = json.loads(path.read_text())
        cache['dlc'] = [{'id': 'itemdlc1', 'name': 'Demo Skins', 'main': 'itemdemo'}]
        path.write_text(json.dumps(cache))
        self.get.routes[f'{epic.LAUNCHER}/assets/Windows'] = [
            {'appName': 'DemoSkins', 'namespace': 'nsdemo', 'catalogItemId': 'itemdlc1',
             'buildVersion': '1.0'}]
        self.assertEqual(self.install_dlc()[0], 0)
        self.assertTrue((self.root() / 'Game/DLC/skins.pak').is_file())

    def test_a_dlc_whose_download_fails_is_recorded(self):
        key = next(k for k in self.cdn.files if '/DemoSkins/' in k and k.endswith('.chunk'))
        good = self.cdn.files.pop(key)
        code, out, err = self.install_dlc()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual([f['id'] for f in e['store_dlc_failed']], ['itemdlc1'])
        self.assertEqual(e['store_dlc_left_out'], [{'id': 'itemdlc1', 'name': 'Demo Skins'}])
        self.assertTrue((self.root() / 'Game/Bin/game.exe').is_file())
        self.cdn.files[key] = good
        ec._BUILDS.clear()
        code, out, err = self.run_dlc('--store-dlc', 'epic:Demo', '--add', 'itemdlc1', '--yes',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual((e['store_dlc'], 'store_dlc_failed' in e),
                         ([{'id': 'itemdlc1', 'name': 'Demo Skins'}], False))

    def test_verify_repairs_the_dlc_and_update_follows_its_build(self):
        self.assertEqual(self.install_dlc()[0], 0)
        pak = self.root() / 'Game/DLC/skins.pak'
        pak.write_bytes(b'x' * 400)
        ec._BUILDS.clear()
        code, out, err = self.run_dlc('--store-verify', 'epic:Demo', '--json', '--install-dir',
                                      str(self.base))
        result = json.loads([l for l in out.splitlines() if l.startswith('{')][-1])
        self.assertEqual((code, result['broken'], result['repaired']), (0, 1, 1), out + err)
        self.assertEqual(pak.read_bytes(), tdc.DLC_DATA)
        # a new build of the DLC alone (the game's stays) is an update
        new = bytes([5]) * 450
        self.add_dlc('itemdlc1', 'DemoSkins', data=new, build='1.1', guid=eb_guid(9))
        ec._BUILDS.clear()
        code, out, err = self.run_dlc('--store-update', 'epic:Demo', '--json', '--yes',
                                      '--install-dir', str(self.base))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(pak.read_bytes(), new)
        self.assertEqual(self.saved()['dlc_installed'][0]['version'], '1.1')
        self.assertEqual(self.saved()['build'], '1.0')
        ec._BUILDS.clear()
        code, out, err = self.run_dlc('--store-update', 'epic:Demo', '--json', '--yes',
                                      '--install-dir', str(self.base))
        self.assertIs(json.loads(out.splitlines()[-1])['updated'], False)

    def test_add_and_remove_later(self):
        self.assertEqual(self.install_dlc('--dlc', 'none')[0], 0)
        run = lambda *a: self.run_dlc('--store-dlc', 'epic:Demo', '--yes', '--install-dir',   # noqa: E731
                                      str(self.base), *a)
        code, out, err = run('--add', 'itemdlc1')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((self.root() / 'Game/DLC/skins.pak').read_bytes(), tdc.DLC_DATA)
        ec._BUILDS.clear()
        rows = {d['id']: d for d in json.loads(run('--list', '--json')[1])['dlc']}
        self.assertEqual((rows['itemdlc1']['installed'], rows['itemdlc1']['size']), (True, 400))
        code, out, err = run('--remove', 'itemdlc1')
        self.assertEqual(code, 0, out + err)
        self.assertFalse((self.root() / 'Game/DLC/skins.pak').exists())
        self.assertTrue((self.root() / 'Game/Bin/game.exe').is_file())
        self.assertEqual(self.entry()['store_dlc_left_out'], [{'id': 'itemdlc1', 'name': 'Demo Skins'}])


def eb_guid(n):
    from tests import epic_bytes as eb
    return eb.guid(n)


if __name__ == '__main__':
    unittest.main()
