"""nexus.tools.innoextract and its Doctor row (w-214)."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import features, tools  # noqa: E402
from nexus.cli import doctor  # noqa: E402


def _run(out='', code=0):
    return mock.Mock(return_value=subprocess.CompletedProcess([], code, out, ''))


def _fake(version_out, which='/usr/bin/innoextract', edition=None):
    return (mock.patch.object(features, 'FEATURES', edition or features.ALL),
            mock.patch.object(tools.shutil, 'which', return_value=which),
            mock.patch.object(tools.subprocess, 'run', _run(version_out)))


def _enter(case, patches):
    for p in patches:
        p.start()
        case.addCleanup(p.stop)


class Innoextract(unittest.TestCase):
    def test_old_version_is_not_full(self):
        _enter(self, _fake('innoextract 1.9\nExtracts installers\n'))
        self.assertEqual(tools.innoextract(),
                         {'path': '/usr/bin/innoextract', 'version': '1.9', 'full': False})

    def test_1_10_and_newer_are_full(self):
        for v in ('1.10', '1.13'):
            with self.subTest(v=v):
                ps = _fake(f'innoextract {v}\n')
                _enter(self, ps)
                self.assertTrue(tools.innoextract()['full'])

    def test_not_found(self):
        _enter(self, _fake('', which=None))
        self.assertIsNone(tools.innoextract())

    def test_unreadable_version(self):
        _enter(self, _fake('garbage'))
        r = tools.innoextract()
        self.assertEqual((r['version'], r['full']), ('', False))

    def test_windows_edition_makes_no_calls(self):
        _enter(self, _fake('innoextract 1.9\n', edition=features.WINDOWS))
        self.assertIsNone(tools.innoextract())
        tools.shutil.which.assert_not_called()
        tools.subprocess.run.assert_not_called()


class DoctorRow(unittest.TestCase):
    def _rows(self, info):
        out = []
        with mock.patch.object(tools, 'innoextract', return_value=info):
            doctor._innoextract_row(
                lambda g, s, t, d='', f='', a=None: out.append((g, s, t, d, f)), 'Requirements')
        return out[0]

    def test_found(self):
        _, status, title, detail, _ = self._rows(
            {'path': '/usr/bin/innoextract', 'version': '1.10', 'full': True})
        self.assertEqual((status, title), ('ok', 'innoextract'))
        self.assertIn('1.10', detail)

    def test_old_is_gog_only(self):
        _, status, _, detail, _ = self._rows(
            {'path': '/usr/bin/innoextract', 'version': '1.9', 'full': False})
        self.assertEqual(status, 'info')
        self.assertIn('GOG installers only', detail)

    def test_missing_has_tip(self):
        _, status, _, detail, fix = self._rows(None)
        self.assertEqual(status, 'info')
        self.assertIn('not found', detail)
        self.assertIn('innoextract', fix)
        self.assertNotIn('repack', (detail + fix).lower())

    def test_doctor_checks_by_edition(self):
        from nexus import cli
        for edition, expect in ((features.ALL, True), (features.WINDOWS, False)):
            with self.subTest(expect=expect), \
                    mock.patch.object(features, 'FEATURES', edition), \
                    mock.patch.object(tools, 'innoextract', return_value=None) as m, \
                    mock.patch.object(cli.doctor, 'load_config', return_value={}):
                titles = [c['title'] for c in cli.doctor_checks(Path('/nonexistent/Games'))]
                self.assertEqual('innoextract' in titles, expect)
                self.assertEqual(m.called, expect)


if __name__ == '__main__':
    unittest.main()
