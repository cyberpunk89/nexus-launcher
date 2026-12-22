"""--store-install epic:APP --dry-run (w-230): the plan from Epic's manifest, over
fakes (tests/epic_bytes.py through tests.test_epic_content; no network)."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import contextlib
import io
import json
import sys
import time
import unittest
from unittest import mock

from nexus import net
from nexus.sources import account, epic, epic_content as ec
from tests import test_epic_content as tec
from tests.test_gog import Home
from tests.test_gog_content import FakeGet
from tests.patching import patch_cli

INFO = (f"{ec.API}/assets/v2/platform/Windows/namespace/nsdemo/catalogItem/itemdemo"
        "/app/Demo/label/Live")
GAME = {'id': 'Demo', 'title': 'Demo Game', 'app': 'Demo', 'ns': 'nsdemo', 'item': 'itemdemo',
        'third_party': ''}


class EpicWorld(Home):
    def setUp(self):
        super().setUp()
        self.raw, _, self.files = tec.world()
        self.base = self.tmp / 'games'
        self.get = FakeGet({
            INFO: tec.record(self.raw),
            'https://cdn-one.example/Builds/Demo/man.manifest': self.raw})
        self.sign_in()
        self.own(GAME)

    def sign_in(self, token=tec.TOKEN):
        path = account.token_path('epic')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'access_token': token, 'refresh_token': 'r-SECRET',
                                    'expires_at': time.time() + 3600}))

    def own(self, *games):
        path = account.owned_path('epic')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'synced_at': time.time(), 'error': None,
                                    'games': list(games)}))

    def run_cli(self, *argv):
        from nexus.cli import entry
        out, err, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.object(sys, 'argv', ['nexus-cli', *argv]), \
                mock.patch.object(net, 'get', self.get), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch('signal.signal'), \
                mock.patch.object(entry, 'watch_gui_cancel', lambda: None):
            try:
                entry._main()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue(), err.getvalue()

    def plan(self, *extra, app='Demo'):
        return self.run_cli('--store-install', f'epic:{app}', '--dry-run', '--install-dir',
                            str(self.base), *extra)

    def snapshot(self):
        return sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob('*'))



class Epic(EpicWorld):
    def test_dry_run_prints_plan(self):
        before = self.snapshot()
        code, out, err = self.plan('--json')
        self.assertEqual(code, 0, out + err)
        got = json.loads(out)
        free = got.pop('free')
        self.assertIsInstance(free, int)
        self.assertEqual(got.pop('dest'), str(self.base / 'demo-game'))
        self.assertEqual(got.pop('choice'), 'windows')
        self.assertEqual(got.pop('platforms'), [{'platform': 'windows', 'version': '1.0'}])
        self.assertEqual(got.pop('dlc_left_out'), [])
        self.assertEqual((got.pop('dlc'), got.pop('dlc_install')), ([], []))
        self.assertEqual(got, {
            'store': 'epic', 'id': 'Demo', 'title': 'Demo Game', 'build': '1.0', 'version': '1.0',
            'lang': 'en-US', 'files': 4, 'download': 1030, 'size': 1850, 'need': 1850, 'short_by': 0,
            'support_files': 0, 'script': False, 'dependencies': []})
        code, text, err = self.plan()
        self.assertEqual(code, 0, err)
        self.assertIn('Demo Game (epic:Demo), build 1.0', text)
        self.assertIn('Install to ' + str(self.base / 'demo-game'), text)
        self.assertEqual(self.snapshot(), before)           # nothing made
        self.assertFalse(self.base.exists())
        for blob in (out, text, err):
            for bad in (tec.TOKEN, 'QTOK', 'f_token', '://'):
                self.assertNotIn(bad, blob)
        for url, headers, _ in self.get.calls:              # the token goes to Epic's API only
            if headers.get('Authorization'):
                self.assertTrue(url.startswith(ec.API))

    def test_third_party_managed_game_is_refused(self):
        self.own({**GAME, 'third_party': 'Origin'})
        code, out, err = self.plan('--json')
        self.assertEqual(code, 1)
        e = json.loads(out)['error']
        self.assertEqual(e['kind'], 'unsupported')
        self.assertIn('Origin', e['message'])
        self.assertEqual(self.get.calls, [])

    def test_signed_out_and_not_owned(self):
        account.token_path('epic').unlink()
        code, out, _ = self.plan('--json')
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'auth'))
        self.sign_in()
        code, out, _ = self.plan('--json', app='Other')
        self.assertEqual((code, json.loads(out)['error']['kind']), (1, 'not-owned'))

    def test_bad_app_name_is_input(self):
        code, out, _ = self.plan('--json', app='..')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)['error']['kind'], 'input')

    def test_errors_carry_no_address_or_token(self):
        self.get.routes[INFO] = net.NetError(f'https://x.example/?f_token=QTOK Bearer {tec.TOKEN}',
                                             503)
        code, out, err = self.plan('--json')
        self.assertEqual(code, 1)
        for bad in (tec.TOKEN, 'QTOK', 'https://'):
            self.assertNotIn(bad, out + err)
        self.assertEqual(json.loads(out)['error']['kind'], 'network')

    def test_gog_ids_still_parse(self):
        from nexus.cli import storeinstall as si
        self.assertTrue(si._SPEC.fullmatch('gog:1000002'))
        self.assertTrue(si._SPEC.fullmatch('epic:Demo.App-1_x'))
        self.assertFalse(si._SPEC.fullmatch('epic:a b'))
        self.assertFalse(si._SPEC.fullmatch('epic:'))



PREREQ = dict(prereq_ids=['pre-1'], prereq_name='Epic Redist', prereq_path='Game/Data/tail.bin',
              prereq_args='/quiet /norestart')


class EpicInstallBase(EpicWorld):
    """--store-install epic:APP without --dry-run (w-232): into a prefix through
    the store-neutral _install_windows, the prefix and programs faked."""

    def setUp(self):
        super().setUp()
        import shutil
        from pathlib import Path
        from nexus import depot, features, torrent
        from nexus.cli import registry, repack, runner
        from tests import epic_bytes as eb
        files = [{k: v for k, v in f.items() if k != 'md5'} for f in tec.files()]
        self.raw, _, self.files = tec.world(m=eb.meta(**PREREQ), files=files)  # real sums
        self.get.routes[INFO] = tec.record(self.raw)
        self.get.routes['https://cdn-one.example/Builds/Demo/man.manifest'] = self.raw
        self.cdn = tec.FakeCdn(self.files)
        self.reg = self.tmp / 'games.json'
        self.R = runner
        self.tools, self.tool_rc, self.die_after, self.keys = [], {}, None, []
        for p in (mock.patch.object(features, 'FEATURES', features.FEATURES | {'proton'}),
                  mock.patch.object(registry, 'REGISTRY_PATH', self.reg),
                  mock.patch.object(net, 'Pool', lambda *a, **k: self.cdn),
                  mock.patch.object(torrent, 'PIPELINE_DIR', self.tmp / 'pipeline'),
                  mock.patch.object(runner, 'prepare_prefix', self.prepare),
                  mock.patch.object(runner, 'run_windows_tools', self.run_tools),
                  mock.patch.object(runner, '_prefix_reg',
                                    lambda args, *a, **k: self.keys.append(args) or 0),
                  mock.patch.object(repack, '_install_session'),
                  patch_cli('resolve_umu_gameid', return_value=None),
                  mock.patch.object(depot, '_BACKOFF', 0),
                  *self.edition()):
            p.start()
            self.addCleanup(p.stop)
        self.Path, self.shutil = Path, shutil

    def edition(self):
        """Patches applied last: another edition's features (the Windows one)."""
        return ()

    def prepare(self, game_dir, *, debug=False):
        (game_dir / 'pfx' / 'drive_c' / 'windows').mkdir(parents=True, exist_ok=True)
        return self.R.Prefix('umu', self.Path('/ge/GE-Proton10-1/proton'), 'GE-Proton10-1',
                             {}, game_dir / 'pfx')

    def run_tools(self, tools, pfx, on_done=None):
        got = {}
        for t in tools:
            self.tools.append((t.key or t.name, t.exe, t.args))
            got[t.key or t.name] = rc = self.tool_rc.get(t.key or t.name, 0)
            if on_done:
                on_done(t.key or t.name, rc)
            if self.die_after == (t.key or t.name):
                raise SystemExit(1)
        return got

    def install(self):
        from nexus.cli import common
        common.use_logger(common.Logger())
        return self.run_cli('--store-install', 'epic:Demo', '--yes', '--install-dir',
                            str(self.base), '--no-steam', '--no-heroic', '--no-desktop',
                            '--no-artwork')

    def entry(self):
        return json.loads(self.reg.read_text())['games'].get('demo-game')



class EpicInstall(EpicInstallBase):
    def test_install_runs_prereq_once_and_hkcr(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        game = self.base / 'demo-game'
        root = game / 'pfx/drive_c/Games/demo-game'
        e = self.entry()
        self.assertEqual((e['store'], e['store_id'], e['store_build'], e['store_platform']),
                         ('epic', 'Demo', '1.0', 'windows'))
        self.assertEqual(e['exe'], str(root / 'Game/Bin/game.exe'))
        self.assertEqual(e['epic'], {'ns': 'nsdemo', 'item': 'itemdemo', 'args': ['-fast'],
                                     'offline': False, 'ot': False})
        self.assertEqual((root / 'Game/Bin/game.exe').read_bytes(), tec.DATA[0][:600])
        # the prereq ran once, from the game's folder, with its own arguments
        self.assertEqual([(k, a) for k, _, a in self.tools],
                         [('prereq:pre-1', ['/quiet', '/norestart'])])
        self.assertEqual(self.tools[0][1], root / 'Game/Data/tail.bin')
        # Heroic's fix: the launcher's URL scheme is known in the prefix
        self.assertIn(r'HKCR\com.epicgames.launcher', [a[1] for a in self.keys if len(a) > 1])
        saved = json.loads((game / '.nexus/store-manifest.json').read_text())
        self.assertEqual(saved['deps'], ['prereq:pre-1'])
        self.assertIn('export STORE=egs', (game / 'launch.sh').read_text())   # umu
        self.assertEqual(e['launcher'], str(game / 'launch.sh'))
        for blob in (out, err, self.reg.read_text(), json.dumps(saved),
                     (game / 'launch.sh').read_text()):
            for bad in (tec.TOKEN, 'QTOK', 'r-SECRET'):
                self.assertNotIn(bad, blob)

    def test_prereq_failure_is_a_warning_and_a_resume_skips_a_done_one(self):
        self.tool_rc['prereq:pre-1'] = 5
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertIn('exited 5', out)
        saved = json.loads((self.base / 'demo-game/.nexus/store-manifest.json').read_text())
        self.assertEqual(saved['deps'], [])                 # offered again next time
        # killed right after a prereq that worked: the resume doesn't run it again
        self.shutil.rmtree(self.base)
        self.reg.unlink()
        self.tools.clear()
        self.tool_rc.clear()
        self.die_after = 'prereq:pre-1'
        self.assertEqual(self.install()[0], 1)
        self.die_after = None
        self.tools.clear()
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertIn('Resuming', out)
        self.assertEqual(self.tools, [])


if __name__ == '__main__':
    unittest.main()
