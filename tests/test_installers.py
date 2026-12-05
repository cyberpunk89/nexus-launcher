"""nexus.installers: what an installer is and whether it is all there,
read from its bytes. Synthetic installers (tests/installer_bytes.py); not
linux_only, the Windows edition runs the same tests."""

import io
import sys
import tempfile
import struct
import unittest
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests import installer_bytes as B  # noqa: E402
from tests.patching import linux_features  # noqa: E402
from tests.oskind import linux_only  # noqa: E402
from nexus import inno, installers  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def put(self, name, data):
        return B.write(self.d, name, data)


class InnoTag(Folder):
    def test_version_and_unicode_5_6_2_and_6_2_2(self):
        for version, uni in (('5.6.2', False), ('6.2.2', True), ('5.6.2', True)):
            p = self.put('setup.exe', B.inno_exe(version, unicode=uni))
            s = inno.inno_setup(p)
            self.assertEqual((s.version, s.unicode), (version, uni))
            self.assertIn(b'ISDone', s.header.replace(b'\0', b''))
            self.assertEqual(inno.inno_header(p), s.header)
        self.assertIsNone(inno.inno_setup(self.put('x.exe', B.plain_exe())))

    def test_loader_table_external_and_embedded(self):
        self.assertIs(inno.inno_external_data(self.put('a.exe', B.inno_exe(external=True))), True)
        self.assertIs(inno.inno_external_data(self.put('b.exe', B.inno_exe(external=False))), False)

    def test_real_gog_5_6_2_table(self):
        # The exact 40 bytes after the ID in a real GOG 5.6.2 offline installer
        # (Prince of Persia, read 2026-12-05): 7 fields + TableCRC, CRC over 12 + 28 bytes.
        fields = (1, 808021, 339388, 1335808, 2030037409, 192512, 0)
        body = B.LOADER_ID + struct.pack('<7I', *fields)
        table = body + struct.pack('<I', zlib.crc32(body))
        self.assertEqual(struct.unpack_from('<I', table, 40)[0], 2395076218)
        exe = b'MZ' + b'\0' * 500 + table + b'\0' * 64
        self.assertIs(inno.inno_external_data(self.put('gog.exe', exe)), True)

    def test_unknown_table_version_is_none(self):
        self.assertIsNone(inno.inno_external_data(
            self.put('a.exe', B.inno_exe(table_version=2))))
        self.assertIsNone(inno.inno_external_data(self.put('b.exe', B.inno_exe(external=None))))
        self.assertIsNone(inno.inno_external_data(self.d / 'missing.exe'))

    def test_a_tag_past_the_scan_window_is_not_looked_for(self):
        blob = B.inno_exe(external=True)
        p = self.put('far.exe', blob)
        self.assertIsNotNone(inno.inno_setup(p))
        self.assertIs(inno.inno_external_data(p), True)
        with mock.patch.object(inno, '_SCAN_WINDOW', 40):      # tag and table sit beyond it
            self.assertIsNone(inno.inno_setup(p))
            self.assertIsNone(inno.inno_external_data(p))
            self.assertEqual(installers.identify(p).kind, 'exe')


class Kind(Folder):
    def test_msi(self):
        self.assertEqual(installers.identify(self.put('a.msi', B.msi_file())).kind, 'msi')

    def test_nsis(self):
        self.assertEqual(installers.identify(self.put('a.exe', B.nsis_exe())).kind, 'nsis')

    def test_inno(self):
        i = installers.identify(self.put('a.exe', B.inno_exe('5.6.2', unicode=False)))
        self.assertEqual((i.kind, i.inno_version, i.unicode), ('inno', '5.6.2', False))
        self.assertEqual(i.as_json()['kind'], 'inno')

    def test_plain_exe(self):
        i = installers.identify(self.put('a.exe', B.plain_exe()))
        self.assertEqual((i.kind, i.inno_version, i.missing_parts), ('exe', None, ()))
        self.assertEqual(installers.identify(self.d / 'nope.exe').kind, 'exe')

    def test_folder(self):
        self.assertEqual(installers.identify(self.d).kind, 'folder')

    def test_galaxy_stub_wins(self):
        self.assertEqual(installers.identify(self.put('x.exe', B.galaxy_stub())).kind,
                         'galaxy_stub')
        self.assertEqual(installers.identify(
            self.put('GOG_Galaxy_Foo.exe', B.inno_exe())).kind, 'galaxy_stub')
        self.assertTrue(installers.is_gog_galaxy_stub(self.d / 'GOG_Galaxy_Foo.exe'))
        self.assertFalse(installers.is_gog_galaxy_stub(self.d))


class InnoFacts(Folder):
    def test_gog_5_6_2_id_languages_redists(self):
        i = installers.identify(self.put('setup_x.exe', B.inno_exe('5.6.2', B.GOG_HEADER, True)))
        self.assertEqual(i.gog_id, '1207658747')
        self.assertEqual(i.languages, ('English', 'German'))
        self.assertEqual(i.redists, ('vc_redist.x64.exe',))
        self.assertFalse(i.custom_unpacker)
        self.assertEqual(installers.redist_names(B.GOG_HEADER), {'vc_redist.x64.exe'})

    def test_gog_header_flags_isi(self):
        i = installers.identify(self.put('setup_x.exe', B.inno_exe('5.6.2', B.GOG_HEADER, False)))
        self.assertTrue(i.isi)
        self.assertTrue(i.as_json()['isi'])
        no = installers.identify(self.put('setup.exe', B.inno_exe('6.2.2', B.ISDONE_HEADER)))
        self.assertFalse(no.isi)
        self.assertFalse(installers.identify(self.put('n.exe', B.nsis_exe())).isi)

    def test_6_2_2_isdone_is_custom_unpacker(self):
        i = installers.identify(self.put('setup.exe', B.inno_exe('6.2.2', B.ISDONE_HEADER)))
        self.assertTrue(i.custom_unpacker)
        self.assertIsNone(i.gog_id)

    def test_unreadable_header_gives_empty_facts(self):
        blob = bytearray(B.inno_exe(header=B.GOG_HEADER))
        blob[-100] ^= 0xFF
        i = installers.identify(self.put('setup.exe', bytes(blob)))
        self.assertEqual((i.gog_id, i.languages, i.redists, i.custom_unpacker),
                         (None, (), (), False))


class Parts(Folder):
    def test_bin_beside_case_blind(self):
        p = self.put('setup_x.exe', B.inno_exe(external=True))
        self.put('SETUP_X-1.BIN', b'x')
        self.put('setup_x-2.bin', b'x')
        i = installers.identify(p)
        self.assertEqual((i.external_data, i.missing_parts), (True, ()))
        self.assertEqual(i.parts, ('SETUP_X-1.BIN', 'setup_x-2.bin'))

    def test_missing_first_part(self):
        p = self.put('setup_x.exe', B.inno_exe(external=True))
        self.assertEqual(installers.identify(p).missing_parts, ('setup_x-1.bin',))

    def test_gap_in_numbering(self):
        p = self.put('setup_x.exe', B.inno_exe(external=True))
        self.put('setup_x-1.bin', b'x')
        self.put('setup_x-3.bin', b'x')
        self.assertEqual(installers.identify(p).missing_parts, ('setup_x-2.bin',))

    def test_embedded_data_needs_no_parts(self):
        i = installers.identify(self.put('setup_x.exe', B.inno_exe(external=False)))
        self.assertEqual((i.external_data, i.parts, i.missing_parts), (False, (), ()))
        i = installers.identify(self.put('y.exe', B.inno_exe(external=None)))
        self.assertIsNone(i.missing_parts)


class ImportRefusal(Folder):
    def args(self, path):
        return mock.Mock(import_path=str(path), name=None, interactive=False, log=False,
                         debug=False, clamav=False)

    def test_missing_bin_refused_before_folder(self):
        from nexus.cli import importgame as IG
        installer = self.put('setup_x.exe', B.inno_exe('5.6.2', B.GOG_HEADER, True))
        base = self.d / 'games'
        base.mkdir()
        err = io.StringIO()
        with mock.patch('sys.stderr', err), \
                mock.patch.object(IG, 'make_game_dir') as mk, \
                self.assertRaises(SystemExit):
            IG.cmd_import(self.args(installer), base)
        self.assertIn('needs `setup_x-1.bin` beside it', err.getvalue())
        self.assertEqual(list(base.iterdir()), [])
        mk.assert_not_called()

    def test_complete_gog_installer_accepted(self):
        from nexus.cli import importgame as IG
        installer = self.put('setup_x.exe', B.inno_exe('5.6.2', B.GOG_HEADER, True))
        self.put('setup_x-1.bin', b'x')
        self.assertEqual(IG.import_source(self.args(installer)), (installer.resolve(), True))


class Detect(Folder):
    def detect(self, path):
        import json
        from nexus.cli import gamecmds
        out = io.StringIO()
        with mock.patch('sys.stdout', out):
            gamecmds.cmd_detect(path, None, self.d / 'Games')
        return json.loads(out.getvalue())

    def test_detect_installer_block(self):
        game = self.d / 'Some Game'
        game.mkdir()
        self.assertIsNone(self.detect(game)['installer'])
        B.write(game, 'setup.exe', B.inno_exe('5.6.2', B.GOG_HEADER, True))
        block = self.detect(game)['installer']
        self.assertEqual((block['kind'], block['inno_version'], block['gog_id']),
                         ('inno', '5.6.2', '1207658747'))
        self.assertEqual(block['missing_parts'], ['setup-1.bin'])
        single = self.put('lone.msi', B.msi_file())
        self.assertEqual(self.detect(single)['installer']['kind'], 'msi')


class SilentArgs(Folder):
    def info(self, name, data):
        return installers.identify(self.put(name, data))

    def test_nsis_s_and_d_last_unquoted(self):
        args = installers.silent_args(self.info('a.exe', B.nsis_exe()), r'C:\Games\x')
        self.assertEqual(args, ['/S', r'/D=C:\Games\x'])
        # /D= can't be quoted, so a folder with a space gets the window instead
        self.assertIsNone(installers.silent_args(self.info('b.exe', B.nsis_exe()),
                                                 r'C:\My Games\x'))

    def test_msi_qn_and_targetdir(self):
        args = installers.silent_args(self.info('a.msi', B.msi_file()), r'C:\My Games\x')
        self.assertEqual(args, ['/qn', r'TARGETDIR=C:\My Games\x'])

    def test_inno_is_todays_switches(self):
        from nexus.cli.repack import INNO_SILENT
        args = installers.silent_args(self.info('a.exe', B.inno_exe()), r'C:\Games\x')
        self.assertEqual(args, [*INNO_SILENT, r'/DIR=C:\Games\x'])

    def test_everything_else_gets_its_window(self):
        for name, data in (('a.exe', B.plain_exe()), ('g.exe', B.galaxy_stub())):
            self.assertIsNone(installers.silent_args(self.info(name, data), 'C:\\x'))
        self.assertIsNone(installers.silent_args(installers.identify(self.d), 'C:\\x'))


@linux_only
@linux_only  # the Windows edition imports through cmd_import_win (WindowsSilentImport)
@linux_features
class ImportSilent(Folder):
    """--import on Linux runs an NSIS or MSI installer silently, and when
    that leaves no game behind, once more with its window."""

    def run_import(self, src, finds, interactive=False):
        from nexus.cli import importgame as IG
        base = self.d / 'games'
        base.mkdir(exist_ok=True)
        slug = 'some-game'
        exe = base / slug / 'pfx' / 'drive_c' / 'Games' / slug / 'Game.exe'
        results = [[(900_000, exe)] if f else [] for f in finds]
        runs = []
        pfx = mock.Mock(runner='wine', proton=None, env={})
        args = mock.Mock(import_path=str(src), interactive=interactive, log=False,
                         debug=False, clamav=False)
        args.name = 'Some Game'
        with mock.patch.object(IG, 'prepare_prefix', return_value=pfx), \
                mock.patch.object(IG, 'make_game_dir', return_value=False), \
                mock.patch.object(IG, 'write_incomplete_marker'), \
                mock.patch.object(IG, 'browser_muted'), \
                mock.patch.object(IG, 'emit_event'), \
                mock.patch.object(IG, '_finish_install',
                                  return_value={'steam_pending': False, 'launch': 'x'}), \
                mock.patch.object(IG, 'exe_candidates', side_effect=results), \
                mock.patch.object(IG, 'run_installer',
                                  side_effect=lambda e, a, **kw: runs.append((e, a)) or 0):
            try:
                IG.cmd_import(args, base)
                code = 0
            except SystemExit as e:
                code = e.code
        return code, runs

    def test_nsis_runs_silently(self):
        src = self.put('setup_some_game.exe', B.nsis_exe())
        code, runs = self.run_import(src, [True])
        self.assertEqual(code, 0)
        self.assertEqual(runs, [(src.resolve(), ['/S', '/D=C:\\Games\\some-game'])])

    def test_msi_runs_silently_through_msiexec(self):
        src = self.put('some_game.msi', B.msi_file())
        code, runs = self.run_import(src, [True])
        self.assertEqual(runs, [(Path('msiexec'), ['/i', str(src.resolve()), '/qn',
                                                   'TARGETDIR=C:\\Games\\some-game'])])

    def test_no_exe_found_retries_with_the_window(self):
        src = self.put('setup_some_game.exe', B.nsis_exe())
        code, runs = self.run_import(src, [False, False, True])
        self.assertEqual(code, 0)
        self.assertEqual([a for _, a in runs], [['/S', '/D=C:\\Games\\some-game'], []])

    def test_interactive_never_goes_silent(self):
        src = self.put('some_game.msi', B.msi_file())
        _, runs = self.run_import(src, [True], interactive=True)
        self.assertEqual([a for _, a in runs], [['/i', str(src.resolve())]])


if __name__ == '__main__':
    unittest.main()
