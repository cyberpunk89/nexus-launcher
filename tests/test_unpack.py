"""nexus.cli.unpack: unpacking a GOG installer with innoextract instead of
running it (opt-in). No real innoextract, no network: subprocess is patched."""

import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)


class Config(unittest.TestCase):
    """[install] unpack = run | extract, read the same by both config loaders."""

    def read(self, text):
        from nexus.cli import config as C
        from nexus.gui import config as G
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'config.toml'
            if text is not None:
                path.write_text(text)
            with mock.patch.object(C, 'CONFIG_PATH', path), \
                    mock.patch.object(G, 'CONFIG_PATH', path):
                return C.load_config()['install_unpack'], G.load_config()['install_unpack']

    def test_old_config_reads_run(self):
        for text in (None, '', '[install]\n', '[install]\nunattended = true\n'):
            self.assertEqual(self.read(text), ('run', 'run'), text)

    def test_extract_only_when_exact(self):
        self.assertEqual(self.read('[install]\nunpack = "extract"\n'), ('extract', 'extract'))
        for odd in ('"Extract"', '"yes"', 'true', '1', '"run"', '""', '"extract "'):
            self.assertEqual(self.read(f'[install]\nunpack = {odd}\n'), ('run', 'run'), odd)


def _info(**kw):
    """An InstallerInfo-shaped double (so these don't depend on which fields
    the dataclass has): a GOG Inno 5.6.2 installer that names ISI."""
    base = dict(kind='inno', inno_version='5.6.2', gog_id='1000002', custom_unpacker=False,
                missing_parts=(), isi=True)
    return types.SimpleNamespace(**{**base, **kw})


TOOL = {'path': '/usr/bin/innoextract', 'version': '1.10', 'full': True}
OLD = {'path': '/usr/bin/innoextract', 'version': '1.9', 'full': False}


class Choose(unittest.TestCase):
    def test_truth_table(self):
        from nexus.cli.unpack import choose
        cases = [
            (dict(), 'extract', TOOL, 'extract', ''),
            (dict(), 'extract', OLD, 'extract', ''),                       # Inno 5.6 reads on 1.9
            (dict(), 'run', TOOL, 'run', ''),
            (dict(), 'extract', None, 'run', 'innoextract not found'),
            (dict(inno_version='6.2.2'), 'extract', OLD, 'run', 'Inno 6.2 needs innoextract 1.10+'),
            (dict(inno_version='6.2.2'), 'extract', TOOL, 'extract', ''),
            (dict(custom_unpacker=True), 'extract', TOOL, 'run', 'custom unpacker'),
            (dict(missing_parts=('a-1.bin',)), 'extract', TOOL, 'run', 'missing parts'),
            (dict(missing_parts=None), 'extract', TOOL, 'run', 'missing parts'),
            (dict(gog_id=None), 'extract', TOOL, 'run', 'no GOG install script'),
            (dict(isi=False), 'extract', TOOL, 'run', 'no GOG install script'),
            (dict(kind='nsis'), 'extract', TOOL, 'run', 'not an Inno Setup installer'),
        ]
        for kw, mode, tool, method, why in cases:
            got = choose(_info(**kw), mode, tool)
            self.assertEqual(got[0], method, (kw, mode, tool, got))
            if why:
                self.assertIn(why, got[1], (kw, got))

    def test_mode_other_than_extract_is_run(self):
        from nexus.cli.unpack import choose
        for mode in ('', None, 'Extract', 'auto'):
            self.assertEqual(choose(_info(), mode, TOOL)[0], 'run')

    def test_no_repack_word_in_reasons(self):
        from nexus.cli.unpack import choose
        for kw in (dict(custom_unpacker=True), dict(gog_id=None), dict(missing_parts=('x',))):
            self.assertNotIn('repack', choose(_info(**kw), 'extract', TOOL)[1].lower())


def _setup_file(d: Path) -> Path:
    p = d / 'setup_game_1.0_(64bit)_(12345).exe'
    p.write_bytes(b'MZ')
    return p


class Fake:
    """A stand-in innoextract: answers the list calls through a patched
    subprocess.run and the extract through a patched run()."""

    LANGS = ' - en: English\n - fr: French\n - de: German\n'
    LISTING = ' - "app/game.exe" - 1.5 MiB\n - "app/data.pak" - 2 KiB\n - "commonappdata/GOG.com/x" - 10 B\n'

    def __init__(self, *, rc=0, langs=LANGS, listing=LISTING, files=None, raises=None):
        self.rc, self.langs, self.listing, self.raises = rc, langs, listing, raises
        self.files = files if files is not None else {
            'app/game.exe': 600_000, 'app/data.pak': 10, 'commonappdata/GOG.com/x': 10}
        self.list_calls, self.extract_calls = [], []

    def subprocess_run(self, argv, **kw):
        self.list_calls.append(list(argv))
        out = self.langs if '--list-languages' in argv else self.listing
        return types.SimpleNamespace(returncode=0, stdout=out, stderr='')

    def run(self, cmd, **kw):
        self.extract_calls.append(list(cmd))
        if self.raises:
            raise self.raises
        dest = Path(cmd[cmd.index('-d') + 1])
        dest.mkdir(parents=True, exist_ok=True)
        if self.rc == 0:
            for name, size in self.files.items():
                f = dest / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b'\0' * size)
        return self.rc

    def patch(self, test):
        for target, fn in (('nexus.cli.unpack.subprocess.run', self.subprocess_run),
                           ('nexus.cli.unpack.run', self.run)):
            p = mock.patch(target, fn)
            p.start()
            test.addCleanup(p.stop)
        # no progress thread: nothing to walk
        p = mock.patch('nexus.cli.unpack.InstallProgress')
        self.progress = p.start()
        test.addCleanup(p.stop)
        return self


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.game_dir = self.d / 'game'
        self.pfx = self.game_dir / 'pfx'
        (self.pfx / 'drive_c').mkdir(parents=True)
        self.target = self.pfx / 'drive_c' / 'Games' / 'game'
        self.setup = _setup_file(self.d)


class Extract(Folder):
    def test_fake_innoextract_places_app_and_programdata(self):
        from nexus.cli import unpack
        fake = Fake().patch(self)
        why = unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                              pfx=self.pfx, lang='en-US')
        self.assertIsNone(why)
        self.assertTrue((self.target / 'game.exe').is_file())
        self.assertTrue((self.pfx / 'drive_c' / 'ProgramData' / 'GOG.com' / 'x').is_file())
        self.assertFalse((self.game_dir / '.unpack' / 'app').exists())
        cmd = fake.extract_calls[0]
        self.assertEqual(cmd[0], TOOL['path'])
        self.assertTrue({'-e', '-s', '-d'} <= set(cmd))   # -s: -q still lists every file
        self.assertEqual(cmd[cmd.index('--language') + 1], 'en')
        self.assertEqual(cmd[-1], str(self.setup))

    def test_expected_bytes_from_listing(self):
        from nexus.cli import unpack
        fake = Fake().patch(self)
        unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                        pfx=self.pfx, lang='fr-FR')
        want = int(1.5 * 1024 ** 2) + 2048 + 10
        self.assertEqual(fake.progress.call_args.kwargs['expected'], want)
        self.assertEqual(fake.progress.call_args.args[0], self.game_dir / '.unpack')
        self.assertIs(fake.progress.call_args.kwargs['backoff'], False)
        cmd = fake.extract_calls[0]
        self.assertEqual(cmd[cmd.index('--language') + 1], 'fr')

    def test_unparseable_listing_gives_no_expected_and_unknown_language_none(self):
        from nexus.cli import unpack
        fake = Fake(listing='nonsense\n', langs='').patch(self)
        unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                        pfx=self.pfx, lang='xx')
        self.assertIsNone(fake.progress.call_args.kwargs['expected'])
        self.assertNotIn('--language', fake.extract_calls[0])

    def test_language_falls_back_to_english(self):
        from nexus.cli import unpack
        fake = Fake().patch(self)
        unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                        pfx=self.pfx, lang='ja-JP')
        cmd = fake.extract_calls[0]
        self.assertEqual(cmd[cmd.index('--language') + 1], 'en')


class Real19(Folder):
    """innoextract 1.9 on a real GOG 5.6.2 installer (Prince of Persia,
    2026-12-05): bare language ids, sizes in brackets, and the game's files at
    the top of the output folder; app/ holds only extras."""

    LANGS = 'Inspecting "Game" - setup data version 5.6.2 (unicode)\n - de-DE\n - en-US\n'
    LISTING = ('Listing "Game" - setup data version 5.6.2 (unicode)\n'
               ' - "BinkW32.DLL" (367 KiB)\n - "PrinceOfPersia_gog.EXE" (2 MiB)\n'
               ' - "__redist/ISI/scriptinterpreter.exe" (1 KiB)\n'
               ' - "commonappdata/GOG.com/x" (10 B)\n')
    FILES = {'BinkW32.DLL': 10, 'PrinceOfPersia_gog.EXE': 600_000,
             '__redist/ISI/scriptinterpreter.exe': 10, 'app/goggame-1000002.ico': 10,
             'goggame-1000002.info': 10, 'commonappdata/GOG.com/x': 10}

    def fake(self):
        return Fake(langs=self.LANGS, listing=self.LISTING, files=dict(self.FILES)).patch(self)

    def test_game_files_at_the_top_land_in_target(self):
        from nexus.cli import unpack
        fake = self.fake()
        why = unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                              pfx=self.pfx, lang='en-US')
        self.assertIsNone(why)
        for rel in ('PrinceOfPersia_gog.EXE', 'BinkW32.DLL', 'goggame-1000002.ico',
                    '__redist/ISI/scriptinterpreter.exe'):
            self.assertTrue((self.target / rel).is_file(), rel)
        self.assertFalse((self.target / 'app').exists())
        self.assertFalse((self.target / 'commonappdata').exists())
        self.assertTrue((self.pfx / 'drive_c' / 'ProgramData' / 'GOG.com' / 'x').is_file())
        cmd = fake.extract_calls[0]
        self.assertEqual(cmd[cmd.index('--language') + 1], 'en-US')

    def test_bracket_sizes_give_expected_bytes(self):
        from nexus.cli import unpack
        fake = self.fake()
        unpack._extract(self.setup, TOOL, game_dir=self.game_dir, target=self.target,
                        pfx=self.pfx, lang='de-DE')
        self.assertEqual(fake.progress.call_args.kwargs['expected'],
                         367 * 1024 + 2 * 1024 ** 2 + 1024 + 10)
        cmd = fake.extract_calls[0]
        self.assertEqual(cmd[cmd.index('--language') + 1], 'de-DE')
        listing = next(c for c in fake.list_calls if '-l' in c)
        self.assertEqual(listing[listing.index('--language') + 1], 'de-DE')   # same files as extracted

    def test_install_runs_isi_from_the_game_folder(self):
        from nexus.cli import unpack
        self.fake()
        pfx = types.SimpleNamespace(runner='umu', proton=None, env={}, path=self.pfx)
        with mock.patch('nexus.cli.unpack.run_windows_tools', return_value={'ISI': 0}) as rwt:
            out = unpack.install(self.setup, _info(), target=self.target, game_dir=self.game_dir,
                                 pfx=pfx, mode='extract', lang='en-US', tool=TOOL)
        self.assertEqual((out.method, out.ok), ('extract', True))
        tool = rwt.call_args.args[0][0]
        self.assertEqual(Path(tool.exe), self.target / '__redist' / 'ISI' / 'scriptinterpreter.exe')
        self.assertFalse((self.game_dir / '.unpack').exists())


class PostSteps(Folder):
    def setUp(self):
        super().setUp()
        self.tmpdir = self.game_dir / '.unpack'
        for rel in ('tmp/__redist/ISI/scriptinterpreter.exe', 'tmp/__redist/DirectX/dxsetup.exe',
                    'tmp/__redist/vcredist/vc_redist.x64.exe', 'tmp/__redist/Weird/weird.exe'):
            f = self.tmpdir / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b'MZ')
        self.target.mkdir(parents=True)
        (self.target / 'goggame-1000002.info').write_text(
            '{"buildId": "4444", "version": 1, "gameId": "1000002"}')
        self.pfx_obj = types.SimpleNamespace(runner='umu', proton=None, env={}, path=self.pfx)

    def go(self, runner='umu'):
        from nexus.cli import unpack
        self.pfx_obj.runner = runner
        with mock.patch('nexus.cli.unpack.run_windows_tools', return_value={'ISI': 0}) as rwt:
            unpack._post_steps(self.tmpdir, gog_id='1000002', target=self.target,
                               pfx=self.pfx_obj, lang='de-DE', win_target=r'C:\Games\game')
        return rwt

    def test_isi_tool_argv(self):
        rwt = self.go()
        tools, pfx = rwt.call_args.args[:2]
        self.assertIs(pfx, self.pfx_obj)
        self.assertEqual(len(tools), 1)
        t = tools[0]
        self.assertEqual(t.exe, self.tmpdir / 'tmp/__redist/ISI/scriptinterpreter.exe')
        from nexus.sources import gog_content as gc
        self.assertEqual(t.args, gc.isi_args('1000002', build='4444', version=1, lang='de-DE',
                                             game_win=r'C:\Games\game', support_win=r'C:\Games\game'))

    def test_absent_info_gives_empty_build_and_version(self):
        (self.target / 'goggame-1000002.info').unlink()
        args = self.go().call_args.args[0][0].args
        self.assertIn('/buildId=', args)
        self.assertIn('/versionName=', args)

    def test_shipped_redists_skipped(self):
        logged = []
        with mock.patch('nexus.cli.unpack.log.print', side_effect=logged.append):
            rwt = self.go()
        self.assertEqual([t.exe.name for t in rwt.call_args.args[0]], ['scriptinterpreter.exe'])
        text = '\n'.join(logged)
        self.assertNotIn('dxsetup', text)                 # Proton brings it: nothing to say
        self.assertIn('weird.exe', text)                  # unknown redist: said, not run
        self.assertIn('not run', text)

    def test_no_isi_exe_runs_nothing(self):
        (self.tmpdir / 'tmp/__redist/ISI/scriptinterpreter.exe').unlink()
        from nexus.cli import unpack
        with mock.patch('nexus.cli.unpack.run_windows_tools') as rwt:
            unpack._post_steps(self.tmpdir, gog_id='1000002', target=self.target,
                               pfx=self.pfx_obj, lang='en-US', win_target='C:\\g')
        rwt.assert_not_called()


class Fallback(Folder):
    def setUp(self):
        super().setUp()
        self.pfx_obj = types.SimpleNamespace(runner='umu', proton=None, env={}, path=self.pfx)
        self.info = _info()

    def go(self, fake, mode='extract', tool=TOOL):
        from nexus.cli import unpack
        with mock.patch('nexus.cli.unpack.tools.innoextract', return_value=tool), \
                mock.patch('nexus.cli.unpack.run_windows_tools', return_value={'ISI': 0}):
            return unpack.install(self.setup, self.info, target=self.target,
                                  game_dir=self.game_dir, pfx=self.pfx_obj, mode=mode)

    def test_success_removes_tmp(self):
        out = self.go(Fake().patch(self))
        self.assertEqual((out.method, out.ok), ('extract', True))
        self.assertTrue((self.target / 'game.exe').is_file())
        self.assertFalse((self.game_dir / '.unpack').exists())

    def test_exit_2_cleans_tmp_and_runs_installer(self):
        logged = []
        with mock.patch('nexus.cli.unpack.log.print', side_effect=logged.append):
            out = self.go(Fake(rc=2).patch(self))
        self.assertEqual((out.method, out.ok), ('run', False))
        self.assertFalse((self.game_dir / '.unpack').exists())
        self.assertFalse(self.target.exists())
        self.assertTrue(any('running the installer instead' in m for m in logged))

    def test_move_failure_cleans_target_and_falls_back(self):
        real = shutil.move

        def half_move(src, dst, *a, **k):
            Path(dst).mkdir(parents=True)
            (Path(dst) / 'partial.bin').write_bytes(b'x')
            raise OSError(28, 'No space left on device')
        logged = []
        with mock.patch('nexus.cli.unpack.shutil.move', half_move), \
                mock.patch('nexus.cli.unpack.log.print', side_effect=logged.append):
            out = self.go(Fake().patch(self))
        self.assertEqual((out.method, out.ok), ('run', False))
        self.assertIn('could not move the files', out.reason)
        self.assertFalse(self.target.exists())
        self.assertFalse((self.game_dir / '.unpack').exists())
        self.assertTrue(any('running the installer instead' in m for m in logged))
        self.assertIs(shutil.move, real)

    def test_oserror_falls_back(self):
        out = self.go(Fake(raises=OSError(2, 'gone')).patch(self))
        self.assertEqual((out.method, out.ok), ('run', False))
        self.assertFalse((self.game_dir / '.unpack').exists())

    def test_no_exe_falls_back(self):
        out = self.go(Fake(files={'app/readme.txt': 10}).patch(self))
        self.assertEqual((out.method, out.ok), ('run', False))
        self.assertFalse(self.target.exists())
        out = self.go(Fake(files={'tmp/x': 10}).patch(self))      # no app/ at all
        self.assertFalse(out.ok)

    def test_run_mode_never_calls_innoextract(self):
        fake = Fake().patch(self)
        with mock.patch('nexus.cli.unpack.tools.innoextract') as t:
            out = self.go(fake, mode='run')
        self.assertEqual((out.method, out.ok), ('run', False))
        self.assertEqual((fake.list_calls, fake.extract_calls), ([], []))
        t.assert_not_called()

    def test_tool_missing_runs_installer_with_reason(self):
        out = self.go(Fake().patch(self), tool=None)
        self.assertEqual(out.method, 'run')
        self.assertIn('innoextract not found', out.reason)


class Detect(Folder):
    def detect(self, path, mode, tool):
        import io
        import json
        from nexus.cli import gamecmds
        out = io.StringIO()
        with mock.patch('sys.stdout', out), \
                mock.patch('nexus.cli.gamecmds.load_config', create=True), \
                mock.patch('nexus.cli.config.load_config', return_value={'install_unpack': mode}), \
                mock.patch('nexus.tools.innoextract', return_value=tool):
            gamecmds.cmd_detect(path, None, self.d / 'Games')
        return json.loads(out.getvalue())['installer']

    def test_block_has_unpack_reason(self):
        from tests import installer_bytes as B
        game = self.d / 'Some Game'
        game.mkdir()
        B.write(game, 'setup.exe', B.inno_exe('5.6.2', B.GOG_HEADER, False))
        block = self.detect(game, 'extract', None)
        self.assertEqual(block['unpack'], 'run')
        self.assertEqual(block['unpack_reason'], 'innoextract not found')
        self.assertTrue(block['isi'])
        off = self.detect(game, 'run', TOOL)
        self.assertEqual((off['unpack'], off['unpack_reason']), ('run', ''))
        self.assertEqual(off['kind'], 'inno')
