"""Native Linux builds of store games (w-209): GOG's MojoSetup .sh installed
into a folder of its own, launched through its start.sh with no Wine or
Proton. Over the fake GOG of tests/test_gog_content.py; the installer is
built in the test (tests/test_archive.mojo_sh)."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from types import SimpleNamespace
from unittest import mock

from nexus import depot, features, net
from nexus.cli import storeinstall as si
from nexus.sources import gog_content as gc
from tests import test_gog_content as tg
from tests.oskind import linux_only
from tests.patching import linux_features, patch_cli
from tests.test_archive import mojo_sh


class NativePick(unittest.TestCase):
    def test_older_native_asks(self):
        self.assertEqual(si.pick_platform('2.50', '2.54', True, True), 'ask')
        self.assertEqual(si.pick_platform('1.0.3 (123)', '1.0.4', True, True), 'ask')
        self.assertEqual(si.pick_platform('2.54', '2.54', True, True), 'linux')
        self.assertEqual(si.pick_platform('2.60', '2.54', True, True), 'linux')

    def test_unparseable_prefers_native(self):
        for lin, win in (('', '2.54'), ('2.54', ''), ('gold', 'silver'), (None, '1.0'),
                         ('1.0', None)):
            with self.subTest(lin=lin, win=win):
                self.assertEqual(si.pick_platform(lin, win, True, True), 'linux')

    def test_preference_and_availability(self):
        self.assertEqual(si.pick_platform('2.50', '2.54', False, True), 'windows')
        self.assertEqual(si.pick_platform('2.50', '2.54', True, False), 'windows')
        self.assertEqual(si.pick_platform('2.50', None, True, True), 'linux')   # no Windows build

    def test_one_parser_for_both_configs(self):
        from nexus.cli import config as cli_config
        from nexus.gui import config as gui_config
        for text, want in (('false', False), ('"false"', False), ('0', False), ('"no"', False),
                           ('true', True), ('"on"', True)):
            with self.subTest(text):
                import tempfile
                from pathlib import Path
                with tempfile.TemporaryDirectory() as d:
                    path = Path(d) / 'config.toml'
                    path.write_text(f'[gog]\nprefer_native = {text}\n')
                    with mock.patch.object(cli_config, 'CONFIG_PATH', path), \
                            mock.patch.object(gui_config, 'CONFIG_PATH', path):
                        self.assertIs(cli_config.load_config()['prefer_native'], want)
                        self.assertIs(gui_config.load_config()['prefer_native'], want)

    def test_config_default_and_feature(self):
        from nexus.cli import config as cli_config
        from nexus.gui import config as gui_config
        for load in (cli_config.load_config, gui_config.load_config):
            self.assertIs(load()['prefer_native'], True)
        self.assertIn('native_games', features.LINUX_ONLY)
        self.assertNotIn('native_games', features.WINDOWS)


def native_entry(tmp: Path, **extra) -> dict:
    game = tmp / 'sample-bento'
    root = game / 'game'
    root.mkdir(parents=True, exist_ok=True)
    (root / 'start.sh').write_text('#!/bin/sh\necho started "$@"\n')
    (root / 'start.sh').chmod(0o755)
    return {'slug': 'sample-bento', 'display_name': 'Sample Bento', 'exe': str(root / 'start.sh'),
            'compatdata': None, 'wine_prefix': None, 'launcher': str(game / 'launch.sh'),
            'source': 'install', 'platform': 'linux', 'install_dir': str(root), **extra}


class NativeBase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.tmp = Path(self._d.name)


class NativeLaunch(NativeBase):
    def test_is_native(self):
        from nexus.cli.registry import is_native
        self.assertTrue(is_native({'platform': 'linux', 'install_dir': '/g'}))
        self.assertFalse(is_native({'platform': 'windows', 'install_dir': '/g'}))
        self.assertFalse(is_native({'platform': 'linux', 'wine_prefix': '/p'}))
        self.assertFalse(is_native({'wine_prefix': '/p'}))
        self.assertFalse(is_native({}))

    @linux_only        # a bash launch.sh that execs start.sh: native games are Linux's
    def test_native_script_execs_start_sh_without_wine(self):
        from nexus.cli import runner
        from nexus.cli.apply import regen_launch_sh
        e = native_entry(self.tmp, launch={
            'env': [['SDL_VIDEODRIVER', 'wayland']], 'wrappers': ['gamemoderun'],
            'args': ['-windowed'], 'proton': 'GE-Proton10-1'})
        with mock.patch.object(runner, 'find_proton') as fp:
            sh = regen_launch_sh(e, {'runner': 'proton'}, Path('/ge/GE-Proton10-1/proton'))
        fp.assert_not_called()
        text = sh.read_text()
        body = text[text.index('GAME_EXE='):]
        for bad in ('WINEPREFIX', 'STEAM_COMPAT', 'proton', 'umu', 'wine'):
            self.assertNotIn(bad, body)
        self.assertIn("export SDL_VIDEODRIVER=wayland", text)
        self.assertIn(f"GAME_EXE={e['exe']}", text)
        self.assertIn('exec gamemoderun "$GAME_EXE" -windowed "$@"', text)
        self.assertIn('cd "$(dirname "$GAME_EXE")"', text)
        self.assertTrue(os.access(sh, os.X_OK))
        bare = native_entry(self.tmp)
        sh = regen_launch_sh(bare, {'runner': 'proton'}, None)
        done = subprocess.run([str(sh), 'one', 'two'], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'started one two'))


try:
    import vdf
except ImportError:
    vdf = None


@unittest.skipIf(vdf is None, "python-vdf not installed")
@linux_features
class NativeSteam(NativeBase):
    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / 'steam/userdata/111/config'
        self.cfg.mkdir(parents=True)
        self.sc = self.cfg / 'shortcuts.vdf'
        self.sc.write_bytes(vdf.binary_dumps({'shortcuts': {}}))

    def add(self, entry, **kw):
        from nexus.cli import steam
        art = {'icon': self.tmp / 'icon.png'}
        with mock.patch.object(steam, 'find_steam_userdata', lambda announce=False: self.cfg), \
                mock.patch.object(steam, '_wait_for_steam_closed', lambda: True), \
                mock.patch.object(steam, '_write_compat_mapping') as mapping, \
                mock.patch.object(steam, 'set_steam_compat_tool') as tool, \
                mock.patch.object(steam, '_redirect_compatdata') as redirect, \
                mock.patch.object(steam, '_copy_grid_art'), \
                mock.patch.object(steam, '_stored_appid', lambda slug: None):
            appid = steam.add_steam_shortcut_native(
                entry['display_name'], entry['slug'], Path(entry['exe']),
                Path(entry['install_dir']), kw.pop('proton', None), art, **kw)
        return appid, mapping, tool, redirect

    def shortcuts(self):
        with open(self.sc, 'rb') as f:
            return list(vdf.binary_load(f)['shortcuts'].values())

    def test_native_shortcut_has_no_compat_tool(self):
        e = native_entry(self.tmp)
        appid, mapping, tool, redirect = self.add(e, native=True)
        self.assertTrue(appid)
        [sc] = self.shortcuts()
        self.assertEqual(sc['Exe'], f'"{e["exe"]}"')
        self.assertEqual(sc['StartDir'], str(Path(e['exe']).parent))
        tool.assert_not_called()
        redirect.assert_not_called()
        mapping.assert_called_with(appid, None)            # an old forced Proton is cleared
        self.assertNotIn(mock.call(appid, mock.ANY), [c for c in mapping.call_args_list
                                                      if c.args[1] is not None])

    def test_windows_game_shortcut_still_forces_proton(self):
        e = native_entry(self.tmp)
        appid, mapping, tool, redirect = self.add(e, proton=Path('/ge/GE-Proton10-1/proton'))
        tool.assert_called_once()
        redirect.assert_called_once()

    def test_sync_steam_passes_native_and_heroic_skips_it(self):
        from nexus.cli import apply
        e = native_entry(self.tmp)
        with mock.patch.object(apply, 'add_steam_shortcut_native', return_value=7) as add:
            self.assertEqual(apply.sync_steam(e, {}, None), 7)
        self.assertIs(add.call_args.kwargs['native'], True)
        with mock.patch.object(apply, 'add_heroic_entry') as heroic:
            self.assertIsNone(apply.sync_heroic(e, {}, None))
        heroic.assert_not_called()
        win = {**e, 'platform': None, 'wine_prefix': str(self.tmp / 'pfx')}
        with mock.patch.object(apply, 'add_steam_shortcut_native', return_value=7) as add:
            apply.sync_steam(win, {}, None)
        self.assertIs(add.call_args.kwargs['native'], False)


@linux_features
class NativeFinish(NativeBase):
    def test_registers_platform_linux_without_prefix(self):
        from nexus.cli import install, registry
        e = native_entry(self.tmp)
        game, root = Path(e['launcher']).parent, Path(e['install_dir'])
        reg = self.tmp / 'games.json'
        args = SimpleNamespace(no_artwork=True, no_steam=False, no_desktop=True, no_heroic=False,
                               defer_steam=False)
        with mock.patch.object(registry, 'REGISTRY_PATH', reg), \
                patch_cli('REGISTRY_PATH', reg), \
                patch_cli('load_config', return_value={'steam': True, 'heroic': True,
                                                       'desktop': False, 'runner': 'proton'}), \
                patch_cli('resolve_game_proton') as proton, \
                patch_cli('resolve_umu_gameid') as umu, \
                patch_cli('add_heroic_entry') as heroic, \
                patch_cli('steam_is_running', return_value=False), \
                patch_cli('add_steam_shortcut_native', return_value=1234) as steam:
            done = install._finish_install(
                args, slug='sample-bento', display_name='Sample Bento', game_dir=game,
                wine_prefix=None, game_exe=root / 'start.sh', install_base=self.tmp,
                runner='native', proton=None,
                extra={'local': True, 'store': 'gog', 'store_id': '1000002',
                       'store_platform': 'linux', 'platform': 'linux', 'install_dir': str(root)})
            got = json.loads(reg.read_text())['games']['sample-bento']
        proton.assert_not_called()
        umu.assert_not_called()
        heroic.assert_not_called()
        self.assertIs(steam.call_args.kwargs['native'], True)
        self.assertEqual((got['platform'], got['install_dir'], got['wine_prefix'],
                          got['compatdata'], got['steam_appid']),
                         ('linux', str(root), None, None, 1234))
        self.assertFalse(got.get('heroic_app_name'))
        self.assertTrue(registry.is_native(got))
        self.assertIn('GAME_EXE=', (game / 'launch.sh').read_text())
        self.assertNotIn('WINEPREFIX', (game / 'launch.sh').read_text().split('GAME_EXE=')[1])
        self.assertEqual(done['launch'], game / 'launch.sh')


SIGNED = 'https://cdn.example.gog.test/linux/sample.sh?token=SIGNED-TOKEN-1&expires=9'
SUM = 'https://cdn.example.gog.test/linux/sample.sh.xml?token=SIGNED-TOKEN-2'
FILE_ID = 'en3installer0'
DOWNLINK = f'{gc.API}/products/1000002/downlink/installer/{FILE_ID}'
GAME = {'start.sh': b"#!/bin/sh\necho hi\n", 'game/bin/sample': b'\0' * 200_000,
        'game/data/level1.pak': bytes(range(256)) * 40}


class Cdn:
    """GOG's CDN for the one installer: honours Range, can be cut short, and
    remembers what it was asked."""

    def __init__(self, data: bytes):
        self.data, self.cut, self.seen = data, None, []

    class Resp:
        def __init__(self, body, status, headers):
            self.body, self.status, self.headers = body, status, headers

        def read(self, n=-1):
            n = len(self.body) if n is None or n < 0 else n
            out, self.body = self.body[:n], self.body[n:]
            return out

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def __call__(self, req, timeout):
        h = dict(req.header_items())
        self.seen.append((req.full_url, h))
        total, start, status = len(self.data), 0, 200
        headers = {}
        if 'Range' in h:
            start, status = int(h['Range'].split('=')[1].rstrip('-')), 206
            headers['Content-Range'] = f'bytes {start}-{total - 1}/{total}'
        body = self.data[start:]
        headers['Content-Length'] = str(len(body))
        if self.cut is not None:
            body, self.cut = body[:self.cut], None
        return self.Resp(body, status, headers)


def xml(data: bytes, md5=None) -> bytes:
    return (f'<file name="sample.sh" md5="{md5 or tg.md5(data)}" chunks="1" '
            f'total_size="{len(data)}"/>').encode()


class NativeInstallBase(tg.InstallBase):
    """--store-install of a game that has a Linux installer."""

    SPEC = 'gog:1000002'
    VERSION = '2.54'

    def setUp(self):
        super().setUp()
        self.game_files = dict(GAME)
        self.links = {'game/lib.so': 'bin/sample'}
        self.sh = mojo_sh(self.game_files, links={'game/lib.so': 'bin/sample'})
        self.cdn = Cdn(self.sh)
        self.sum_md5 = None
        self.single = True
        self.config = {}
        self.get.routes.update({PRODUCT: lambda url: self.downloads(), DOWNLINK:
                                {'downlink': SIGNED, 'checksum': SUM},
                                SUM: lambda url: xml(self.sh, self.sum_md5)})
        for p in (mock.patch.object(net, '_open', self.cdn),
                  patch_cli('load_config', side_effect=self.load_config),
                  # the Linux edition's set, also under winfeat (like tg.InstallBase adds proton)
                  mock.patch.object(features, 'FEATURES', features.FEATURES | {'native_games'})):
            p.start()
            self.addCleanup(p.stop)
        self.game = self.base / 'sample-bento'
        self.root = self.game / 'game'

    def load_config(self):
        from nexus.cli import config
        return {**self._real_config(), **self.config}

    def _real_config(self):
        return {'steam': False, 'heroic': False, 'desktop': False, 'runner': 'auto',
                'prefer_native': True, 'unattended': True}

    def downloads(self) -> dict:
        data = tg.fx('downloads_1000002.json')
        files = [{'id': FILE_ID, 'size': len(self.sh), 'downlink': DOWNLINK}]
        if not self.single:
            files.append({'id': 'en3installer1', 'size': 10, 'downlink': DOWNLINK + '1'})
        for i in data['downloads']['installers']:
            if i['os'] == 'linux':
                i['files'], i['total_size'], i['version'] = files, len(self.sh), self.VERSION
        return data


PRODUCT = tg.PRODUCT


class NativeInstall(NativeInstallBase):
    @linux_only        # its launch.sh and the executable start.sh
    def test_installs_from_sh_and_deletes_it(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        e = self.entry()
        self.assertEqual((e['platform'], e['store_platform'], e['store_build'], e['store_version'],
                          e['store'], e['store_id']), ('linux', 'linux', '2.54', '2.54', 'gog',
                                                       '1000002'))
        self.assertEqual((e['wine_prefix'], e['compatdata'], e['install_dir'], e['exe']),
                         (None, None, str(self.root), str(self.root / 'start.sh')))
        self.assertEqual(e['source'], 'install')
        self.assertTrue(os.access(self.root / 'start.sh', os.X_OK))
        self.assertEqual((self.root / 'game/bin/sample').read_bytes(), GAME['game/bin/sample'])
        self.assertEqual(os.readlink(self.root / 'game/lib.so'), 'bin/sample')
        self.assertEqual(list(self.game.rglob('installer-*')), [])         # deleted after
        self.assertEqual(list(self.game.rglob('*.part')), [])
        self.assertFalse((self.game / '.nexus-incomplete').exists())
        self.assertFalse((self.game / 'pfx').exists())
        self.assertEqual(self.tools, [])
        launch = (self.game / 'launch.sh').read_text()
        self.assertIn(f"GAME_EXE={self.root / 'start.sh'}", launch)
        self.assertNotIn('WINEPREFIX', launch.split('GAME_EXE=')[1])
        from nexus.cli import storeinstall as sinst
        saved = sinst._load_manifest(self.game)
        self.assertEqual((saved['build'], saved['version'], saved['platform']),
                         ('2.54', '2.54', 'linux'))
        self.assertEqual(depot.verify(self.root, saved['game']), [])
        installed = [json.loads(line.split(' ', 2)[2]) for line in out.splitlines()
                     if line.startswith('@nexus installed ')]
        self.assertEqual(installed[0]['slug'], 'sample-bento')
        self.assertEqual(self.get.urls('secure_link'), [])                  # no depot downloads
        self.assertEqual(len(self.cdn.seen), 1)

    def test_cut_download_resumes_with_range(self):
        self.cdn.cut = 400
        code, out, err = self.install()
        self.assertEqual(code, 1, out + err)
        part = self.game / '.nexus' / f'.installer-{FILE_ID}-2.54.sh.part'
        self.assertEqual(part.stat().st_size, 400)
        self.assertIsNone(self.entry())
        self.assertFalse(self.root.exists())
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.cdn.seen[1][1].get('Range'), 'bytes=400-')
        self.assertEqual((self.root / 'game/bin/sample').read_bytes(), GAME['game/bin/sample'])
        self.assertFalse(part.exists())

    def test_bad_md5_stops_keeps_nothing_signed(self):
        self.sum_md5 = '0' * 32
        code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertEqual(list((self.game / '.nexus').glob('*installer*')) if
                         (self.game / '.nexus').is_dir() else [], [])
        self.assertFalse(self.root.exists())
        self.assertIsNone(self.entry())
        texts = [out, err, (self.game / '.nexus-incomplete').read_text()]
        texts += [p.read_text() for p in self.game.rglob('*.log')]
        texts += [self.reg.read_text()] if self.reg.exists() else []
        for text in texts:
            for bad in ('://', 'SIGNED', 'token', 'expires'):
                self.assertNotIn(bad, text)

    def test_short_after_measure_refuses(self):
        self.game_files.clear()
        self.game_files.update(GAME)
        free = shutil.disk_usage(self.tmp)._replace(free=len(self.sh) * 20)   # 200 KB unpacked
        with mock.patch.object(shutil, 'disk_usage', return_value=free):
            code, out, err = self.install()
        self.assertEqual(code, 1, out + err)
        self.assertIn('insufficient disk space', out + err)
        self.assertFalse(self.root.exists())
        self.assertIsNone(self.entry())
        self.assertEqual(len(self.cdn.seen), 1)            # the installer was fetched, not unpacked

    def test_marker_argv_keeps_platform(self):
        self.cdn.cut = 400
        self.assertEqual(self.install()[0], 1)
        marker = json.loads((self.game / '.nexus-incomplete').read_text())
        self.assertEqual(marker['argv'], ['--store-install', 'gog:1000002', '--yes',
                                          '--platform', 'linux'])
        self.assertEqual((marker['source'], marker['name']), ('gog:1000002', 'Sample Bento'))
        self.config['prefer_native'] = False               # the unfinished one stays native
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['platform'], 'linux')
        self.assertTrue(self.root.joinpath('start.sh').is_file())

    def test_a_damaged_installer_is_not_kept_but_a_disk_stop_keeps_it(self):
        bad = self.sh[:len(self.sh) // 2]                     # cut: no end of archive
        self.sh = bad
        self.cdn.data = bad
        self.sum_md5 = tg.md5(bad)
        code, out, err = self.install()
        self.assertEqual(code, 1, out + err)
        self.assertEqual(list(self.game.rglob('*installer-*')), [])
        self.assertIsNone(self.entry())
        self.sh = mojo_sh(GAME)                                # a good one, then a full disk
        self.cdn.data = self.sh
        self.sum_md5 = None
        free = shutil.disk_usage(self.tmp)._replace(free=len(self.sh) * 20)
        with mock.patch.object(shutil, 'disk_usage', return_value=free):
            self.assertEqual(self.install()[0], 1)
        self.assertTrue(list(self.game.rglob('installer-*.sh')))   # kept: a resume reuses it

    def test_a_new_version_drops_the_old_part(self):
        self.cdn.cut = 400
        self.assertEqual(self.install()[0], 1)
        marker_path = self.game / '.nexus-incomplete'
        marker = json.loads(marker_path.read_text())
        marker['version'] = '2.50'
        marker_path.write_text(json.dumps(marker))
        self.assertEqual(self.install()[0], 0)
        self.assertNotIn('Range', self.cdn.seen[1][1])

    def test_ask_goes_native_in_the_cli(self):
        self.VERSION = '2.50'                              # Windows has 2.54
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['platform'], 'linux')

    def test_explicit_windows_and_the_preference_use_proton(self):
        code, out, err = self.install('--platform', 'windows')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['store_platform'], 'windows')
        self.assertEqual(self.cdn.seen, [])
        shutil.rmtree(self.base)
        self.reg.unlink()
        self.config['prefer_native'] = False
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.entry()['store_platform'], 'windows')
        self.assertEqual(self.get.urls('downlink'), [])

    def test_multi_file_installer_falls_back_or_refuses(self):
        self.single = False
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['store_platform'], 'windows')
        shutil.rmtree(self.base)
        self.reg.unlink()
        code, out, err = self.install('--platform', 'linux', '--json')
        self.assertEqual(code, 1)
        self.assertIn('several parts', out + err)

    def test_linux_only_game_without_a_windows_build(self):
        self.get.routes[tg.BUILDS] = status_404()
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.entry()['platform'], 'linux')

    def test_no_linux_installer_refuses_an_explicit_linux(self):
        self.get.routes[PRODUCT] = tg.windows_only_downloads()
        code, out, err = self.install('--platform', 'linux', '--json')
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['error']['kind'], 'missing')

    def test_the_game_is_not_installed_twice(self):
        self.assertEqual(self.install()[0], 0)
        code, out, err = self.install()
        self.assertEqual(code, 1)
        self.assertIn('already installed', out + err)

    def test_dry_run_choice_and_platforms(self):
        def plan(*extra):
            code, out, err = self.run_cli('--store-install', self.SPEC, '--dry-run', '--json',
                                          '--install-dir', str(self.base), *extra)
            self.assertEqual(code, 0, out + err)
            return json.loads(out)
        got = plan()
        self.assertEqual(got['choice'], 'linux')
        self.assertEqual(got['platforms'], [{'platform': 'linux', 'version': '2.54'},
                                            {'platform': 'windows', 'version': '2.54'}])
        self.assertEqual((got['download'], got['files']), (len(self.sh), 0))
        self.VERSION = '2.50'
        got = plan()
        self.assertEqual(got['choice'], 'ask')
        self.assertEqual(got['build'], '4444')             # the plan shown is the Windows one
        self.assertEqual(got['platforms'][0], {'platform': 'linux', 'version': '2.50'})
        self.assertEqual(plan('--platform', 'windows')['choice'], 'windows')
        self.assertEqual(plan('--platform', 'linux')['choice'], 'linux')
        self.config['prefer_native'] = False
        self.assertEqual(plan()['choice'], 'windows')
        self.assertFalse((self.base).exists())

    def test_nothing_signed_leaks(self):
        code, out, err = self.install('--log')
        self.assertEqual(code, 0, out + err)
        texts = [out, err, self.reg.read_text(),
                 (self.game / '.nexus/store-manifest.json').read_text()]
        from nexus.cli.common import LOG_DIR
        texts += [p.read_text() for p in LOG_DIR.glob('sample-bento-*.log')]
        for text in texts:
            for bad in ('SIGNED', 'token=', 'expires=9', 'cdn.example'):
                self.assertNotIn(bad, text)
        for url, headers, _ in self.get.calls:            # only GOG's own API hosts saw the token
            if headers.get('Authorization'):
                self.assertIn(urlsplit(url).hostname, ('api.gog.com', 'content-system.gog.com'))
        self.assertEqual([c[2] for c in self.get.calls if 'downlink' in c[0] or 'sample.sh' in c[0]],
                         [True, True])


def status_404():
    return tg.status(404)


class NativeWindowsEdition(NativeInstallBase):
    """The Windows edition (no native_games, no proton) never picks Linux: it
    installs the Windows build (test_store_windows), and only --platform
    linux is refused."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS))
        p.start()
        self.addCleanup(p.stop)

    def test_winfeat_never_picks_linux(self):
        code, out, err = self.install('--platform', 'linux')
        self.assertEqual(code, 1)
        self.assertIn("Native Linux games aren't available here", out + err)
        self.assertEqual(self.cdn.seen, [])
        self.assertEqual(self.get.urls('downlink'), [])
        self.assertFalse(self.base.exists())
        code, out, err = self.run_cli('--store-install', self.SPEC, '--dry-run', '--json',
                                      '--install-dir', str(self.base))
        got = json.loads(out)
        self.assertEqual((code, got['choice'], got['platforms']),
                         (0, 'windows', [{'platform': 'windows', 'version': '2.54'}]))
        self.assertEqual(self.get.urls('expand=downloads'), [])
        self.assertEqual(si.pick_platform('1.0', '2.0', True, features.has('native_games')),
                         'windows')


if __name__ == '__main__':
    unittest.main()
