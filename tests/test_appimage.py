"""w-257: Nexus as an AppImage. What is written down goes through a start
script that survives the mount and a moved file; an update puts the new file
in place only when it runs here."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import appimage, features, platform, updates  # noqa: E402
from nexus.report import sysinfo  # noqa: E402
from tests.oskind import linux_only  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LINUX = ROOT / 'packaging' / 'linux'


class Packaging(unittest.TestCase):
    def test_both_editions_ship_the_same_qt(self):
        def pins(p):
            return dict(re.findall(r'^([\w-]+)==(\S+)$', p.read_text(encoding='utf-8'), re.M))
        mine = pins(LINUX / 'build-constraints.txt')
        theirs = pins(ROOT / 'packaging' / 'windows' / 'build-constraints.txt')
        for name in ('PyQt6', 'PyQt6-Qt6', 'PyQt6-sip', 'vdf'):
            self.assertEqual(mine[name], theirs[name], name)


class Image(unittest.TestCase):
    def test_only_when_this_source_is_in_the_mount(self):
        mount = ROOT.parent
        self.assertIsNone(appimage.image({}, ROOT))
        self.assertIsNone(appimage.image({'APPIMAGE': '/x/Other.AppImage',
                                          'APPDIR': '/tmp/.mount_other'}, ROOT))
        self.assertEqual(appimage.image({'APPIMAGE': '/x/N.AppImage', 'APPDIR': str(mount)}, ROOT),
                         Path('/x/N.AppImage'))


@linux_only
class Running(unittest.TestCase):
    """A stand-in AppImage: a script that sets what the real runtime sets and
    starts AppRun in a staged folder with this Python in it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='nexus-appimage-'))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.mount = cls.tmp / 'mount'
        code = cls.mount / 'usr' / 'nexus'
        shutil.copytree(ROOT / 'bin', code / 'bin')
        shutil.copytree(ROOT / 'nexus', code / 'nexus',
                        ignore=shutil.ignore_patterns('__pycache__', 'gui'))
        python = cls.mount / 'usr' / 'python' / 'bin' / 'python3'
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
        shutil.copy2(LINUX / 'AppRun', cls.mount / 'AppRun')

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.tmp))
        self.app = self.dir / "It's Nexus.AppImage"
        self.fake(self.app)
        appimage._WRITTEN.clear()
        self.addCleanup(appimage._WRITTEN.clear)

    def fake(self, path, body=None):
        path.write_text(body or f'#!/bin/sh\nexport APPIMAGE="$(readlink -f "$0")" '
                                f'APPDIR="{self.mount}"\nexec "{self.mount}/AppRun" "$@"\n')
        path.chmod(0o755)

    def env(self, **kw):
        return {**os.environ, 'HOME': str(self.dir), **kw}

    def inside(self, code: str) -> str:
        """What `code` prints when it runs from this AppImage."""
        root = self.mount / 'usr' / 'nexus'
        r = subprocess.run([sys.executable, '-c', f'import sys; sys.path.insert(0, {str(root)!r})\n'
                            + code], capture_output=True, text=True, cwd=self.dir,
                           env=self.env(APPIMAGE=str(self.app), APPDIR=str(self.mount)))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_the_cli_runs_through_apprun_and_the_start_script(self):
        script = Path(self.inside('from nexus import paths; print(*paths.cli_command())'))
        self.assertEqual(script, self.dir / '.local/share/nexus/bin/nexus-cli')
        for argv in ([self.app, '--nexus-cli', '--help'], [script, '--help']):
            r = subprocess.run([str(a) for a in argv], capture_output=True, text=True,
                               env=self.env())
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('usage: nexus-cli', r.stdout)

    def test_only_an_attached_child_runs_from_the_mount(self):
        out = self.inside('from nexus import paths\n'
                          'for a in (paths.cli_command(attached=True), paths.cli_command(True)):\n'
                          '    print(a[-1])').splitlines()
        self.assertEqual(out[0], str(self.mount / 'usr/nexus/bin/nexus-cli'))
        self.assertEqual(out[1], str(self.dir / '.local/share/nexus/bin/nexus-cli'))

    def test_what_is_written_down_uses_the_start_script(self):
        out = self.inside('from nexus import paths, platform\n'
                          'from nexus.cli import common, sunshine\n'
                          'print(common.CLI_BIN); print(sunshine._cli_command())\n'
                          'print(*platform.gui_command(paths.REPO))').splitlines()
        folder = self.dir / '.local/share/nexus/bin'
        self.assertEqual(out, [str(folder / n) for n in ('nexus-cli', 'nexus-cli', 'nexus')])

    def test_the_window_points_both_scripts_here_when_it_starts(self):
        text = (ROOT / 'nexus' / 'gui' / 'app.py').read_text(encoding='utf-8')
        body = re.search(r'\ndef refresh_start_scripts.*?(?=\n\n\n)', text, re.S).group(0)
        self.assertIn('\n    refresh_start_scripts()\n', text.split('def main(')[1])
        # gui isn't in the stand-in (no Qt there): run the function by itself
        self.inside('from nexus import appimage, paths as NX, platform\n_REPO = NX.REPO\n' + body
                    + '\nrefresh_start_scripts()')
        for name in ('nexus', 'nexus-cli'):
            script = self.dir / '.local/share/nexus/bin' / name
            self.assertIn("Nexus.AppImage'", script.read_text())

    def test_a_moved_file_is_followed(self):
        folder = self.dir / 'bin'
        script = Path(appimage.start('nexus-cli', self.app, folder))
        moved = self.dir / 'moved.AppImage'
        self.app.rename(moved)
        appimage.start('nexus-cli', moved, folder)
        r = subprocess.run([str(script), '--help'], capture_output=True, text=True, env=self.env())
        self.assertIn('usage: nexus-cli', r.stdout)

    def test_no_place_for_the_script(self):
        blocked = self.dir / 'file'
        blocked.write_text('')
        self.assertEqual(appimage.start('nexus', self.app, blocked),
                         str(appimage.ROOT / 'bin' / 'nexus'))

    def replace(self, new_body, window_open=False):
        """Run the update; (what the AppImage is after it, what was started)."""
        started = self.dir / 'started'
        self.fake(self.app, f'#!/bin/sh\necho old > "{started}"\n')
        new = self.dir / 'download'
        new.write_text(new_body.replace('STARTED', str(started)))
        window = subprocess.Popen(['sleep', '30' if window_open else '0'])
        self.addCleanup(window.wait)
        self.addCleanup(window.kill)
        if not window_open:
            window.wait()
        argv = appimage.replace_argv(new, self.app, 'nexus-test-no-such.service')
        argv[4] = str(window.pid)
        p = subprocess.Popen(argv, env=self.env(), stderr=subprocess.DEVNULL)
        if window_open:
            time.sleep(0.5)
            self.assertIsNone(p.poll())
            self.assertFalse(started.exists())
            self.assertIn('echo old', self.app.read_text())     # nothing yet
            window.kill()
            window.wait()
        p.wait(20)
        return self.app.read_text(), started.read_text().strip()

    GOOD = '#!/bin/sh\n[ "$1" = --nexus-cli ] && exit 0\necho new > "STARTED"\n'

    def test_an_update_waits_for_the_window_and_keeps_the_old_file(self):
        text, started = self.replace(self.GOOD, window_open=True)
        self.assertIn('echo new', text)
        self.assertEqual(started, 'new')
        self.assertIn('echo old', Path(f'{self.app}.old').read_text())
        self.assertTrue(os.access(self.app, os.X_OK))

    def test_a_file_that_does_not_run_here_changes_nothing(self):
        text, started = self.replace('#!/bin/sh\nexit 1\n')
        self.assertIn('echo old', text)
        self.assertEqual(started, 'old')
        self.assertEqual([p.name for p in self.dir.glob("It's*")], [self.app.name])


@linux_only
class Updating(unittest.TestCase):
    URL = 'https://github.com/x/releases/download/v9.1.0/'
    ASSETS = [{'name': n, 'browser_download_url': 'https://github.com/x/releases/download/v9.1.0/'
               + n} for n in ('nexus-launcher-Setup-9.1.0.exe', 'SHA256SUMS',
                              'nexus-launcher-9.1.0-x86_64.AppImage')]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='nexus-appimage-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = self.tmp / 'Nexus.AppImage'
        self.app.write_bytes(b'old')
        for p in (mock.patch.object(appimage, 'image', lambda *a: self.app),
                  mock.patch.object(updates, 'CACHE', self.tmp / 'check.json'),
                  mock.patch.object(updates, 'DOWNLOADS', self.tmp / 'update'),
                  mock.patch.object(updates, '_settings', dict),
                  mock.patch.object(features, 'FEATURES', features.ALL)):
            p.start()
            self.addCleanup(p.stop)

    def get(self, body: bytes):
        rel = {'tag_name': 'v9.1.0', 'html_url': 'https://github.com/x', 'assets': self.ASSETS}
        sums = f'{"0" * 64}  other\n{updates.hashlib.sha256(body).hexdigest()}  ' \
               f'{self.ASSETS[2]["name"]}\n'
        return lambda url, **kw: (sums if url.endswith('SHA256SUMS') else json.dumps(rel)).encode()

    def test_it_downloads_the_appimage_and_replaces_itself(self):
        def download(url, dest, *a, **kw):
            self.assertEqual(url, self.URL + self.ASSETS[2]['name'])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'new')
        with mock.patch.object(updates.net, 'get', self.get(b'new')), \
                mock.patch.object(updates.net, 'download', download):
            rel = updates.available('0.5.9')
            self.assertNotIn('git', rel)
            self.assertEqual(rel['url'], 'https://github.com/x')    # a link stays the page
            self.assertTrue(updates.in_app())
            path, _sha = updates.fetch(rel)
        self.assertEqual(path.read_bytes(), b'new')
        self.assertEqual(updates.install_argv(path)[4:],
                         [str(os.getpid()), str(path), str(self.app),
                          f'nexus{platform.SUFFIX}-agent.service'])

    def test_a_folder_it_cannot_write_to_keeps_the_link_and_says_why(self):
        with mock.patch.object(appimage, 'writable', lambda app: False), \
                mock.patch.object(updates.net, 'get', self.get(b'new')):
            rel = updates.available('0.5.9')
        self.assertFalse(rel['git']['ok'])
        self.assertIn("can't write", rel['git']['reason'])

    def test_a_report_says_so(self):
        self.assertEqual(sysinfo.install_kind(), 'appimage')


if __name__ == '__main__':
    unittest.main()
