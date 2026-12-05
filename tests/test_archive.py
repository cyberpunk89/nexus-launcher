"""The archive engine (w-209): a GOG Linux installer is a shell script with a
zip appended; the game is the zip's data/noarch/. Every installer here is
built in the test from bytes (no committed binaries)."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import hashlib
import io
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from nexus import archive, depot
from tests.oskind import linux_only

SHELL = b"#!/bin/sh\n# MojoSetup stand-in\nexec echo 'not a real installer'\n" + b'#' * 700 + b'\n'


def _info(name: str, mode: int, link: bool = False) -> zipfile.ZipInfo:
    zi = zipfile.ZipInfo(name, (2024, 1, 1, 0, 0, 0))
    zi.create_system = 3
    zi.external_attr = ((stat.S_IFLNK if link else stat.S_IFREG) | mode) << 16
    zi.compress_type = zipfile.ZIP_DEFLATED
    return zi


def mojo_sh(files: dict, *, links: dict | None = None, extra: dict | None = None,
            execs=('start.sh',)) -> bytes:
    """A MojoSetup-style installer: shell bytes, then a zip with the game in
    data/noarch/ (`files` rel path -> bytes, `links` rel path -> target),
    plus gameinfo and support/ outside it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for rel, data in files.items():
            z.writestr(_info('data/noarch/' + rel, 0o755 if rel in execs else 0o644), data)
        for rel, target in (links or {}).items():
            z.writestr(_info('data/noarch/' + rel, 0o777, link=True), target)
        z.writestr(_info('data/noarch/docs/', 0o755), b'')
        z.writestr(_info('scripts/gameinfo', 0o644), b'Sample Bento\n2.54\n')
        z.writestr(_info('data/noarch/support/icon.png', 0o644), b'png')
        for name, data in (extra or {}).items():
            z.writestr(_info(name, 0o644), data)
    return SHELL + buf.getvalue()


GAME = {'start.sh': b"#!/bin/sh\necho hi\n", 'game/bin/sample': bytes(range(256)) * 9,
        'game/data/level1.pak': b'level one ' * 500}


class Extract(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.tmp = Path(self._d.name)
        self.sh = self.tmp / 'installer.sh'
        self.root = self.tmp / 'game'

    def build(self, files=None, **kw):
        self.sh.write_bytes(mojo_sh(files or GAME, **kw))

    @linux_only        # exec bits and symlinks as a Linux game has them
    def test_script_in_front_keeps_exec_and_links(self):
        self.build(links={'lib/libx.so': 'libx.so.1'}, files={**GAME, 'lib/libx.so.1': b'elf'})
        m = archive.extract_zip(self.sh, self.root)
        self.assertEqual((self.root / 'start.sh').read_bytes(), GAME['start.sh'])
        self.assertTrue(os.access(self.root / 'start.sh', os.X_OK))
        self.assertTrue(stat.S_IMODE((self.root / 'start.sh').stat().st_mode) & 0o100)
        self.assertFalse(os.access(self.root / 'game/data/level1.pak', os.X_OK))
        link = self.root / 'lib/libx.so'
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), 'libx.so.1')
        self.assertIn('lib/libx.so', {e.path for e in m.entries if e.kind == 'link'})
        self.assertIn('docs', {e.path for e in m.entries if e.kind == 'dir'})
        self.assertTrue((self.root / 'docs').is_dir())
        self.assertFalse((self.root / 'scripts').exists())        # outside data/noarch/
        self.assertFalse(list(self.root.rglob('*.nexus-part')))

    def test_refuses_dotdot_and_escaping_link(self):
        for name, kw in (('dotdot', {'extra': {'data/noarch/../evil': b'x'}}),
                         ('rooted', {'extra': {'data/noarch//etc/evil': b'x'}}),
                         ('link', {'links': {'bad': '../../outside'}}),
                         ('abslink', {'links': {'bad': '/etc/passwd'}}),
                         ('through', {'links': {'d': 'sub'}, 'extra': {'data/noarch/d/x': b'x'}})):
            with self.subTest(name):
                self.build(**kw)
                root = self.tmp / ('r-' + name)
                with self.assertRaises(depot.DepotError):
                    archive.extract_zip(self.sh, root)
                self.assertFalse((self.tmp / 'evil').exists())
                self.assertEqual(list(root.rglob('*')) if root.exists() else [], [])

    def test_entry_cap(self):
        self.build()
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root, max_entries=2)

    def test_only_prefix_and_only_subset(self):
        self.build()
        m = archive.extract_zip(self.sh, self.root, only={'game/bin/sample'})
        self.assertEqual({e.path for e in m.entries}, {'game/bin/sample'})
        self.assertTrue((self.root / 'game/bin/sample').is_file())
        self.assertFalse((self.root / 'start.sh').exists())
        other = self.tmp / 'o'
        m2 = archive.extract_zip(self.sh, other, prefix='scripts/')
        self.assertEqual([e.path for e in m2.entries], ['gameinfo'])

    def test_manifest_verifies_clean(self):
        self.build(links={'l': 'start.sh'})
        m = archive.extract_zip(self.sh, self.root, build='2.54')
        self.assertEqual(m.build, '2.54')
        self.assertEqual(depot.verify(self.root, m), [])
        (self.root / 'game/data/level1.pak').write_bytes(b'x' * 10)
        self.assertEqual([e.path for e in depot.verify(self.root, m)], ['game/data/level1.pak'])
        e = next(e for e in m.entries if e.path == 'start.sh')
        self.assertEqual((e.md5, e.size, e.exec), (hashlib.md5(GAME['start.sh']).hexdigest(),
                                                   len(GAME['start.sh']), True))
        depot.remove(self.root, m)
        self.assertEqual(list(self.root.rglob('*')), [])

    def test_measure_and_progress_and_cancel(self):
        self.build()
        total = sum(len(v) for v in GAME.values()) + len(b'png')   # support/icon.png is the game's
        self.assertEqual(archive.measure(self.sh), total)
        self.assertEqual(archive.measure(self.sh, 'scripts/'), len(b'Sample Bento\n2.54\n'))
        seen = []
        archive.extract_zip(self.sh, self.root, progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[-1], (total, total))
        with self.assertRaises(depot.Cancelled):
            archive.extract_zip(self.sh, self.tmp / 'c', cancel=lambda: True)

    def test_not_a_zip_and_bad_crc(self):
        self.sh.write_bytes(SHELL)
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root)
        data = bytearray(mojo_sh({'start.sh': b'A' * 5000}))
        data[len(SHELL) + 60] ^= 0xFF
        self.sh.write_bytes(bytes(data))
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root)


class ExtractLinux(Extract):
    """Linux archives: links can't chain out, names are Linux names."""

    def test_link_chain_cannot_escape(self):
        self.build(links={'a/b/sub': '../..', 'esc': 'a/b/sub/..'})
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root)
        self.assertEqual(list(self.root.rglob('*')) if self.root.exists() else [], [])

    @linux_only        # 'a:b' and 'Foo' beside 'foo' can't exist on NTFS
    def test_linux_names_are_allowed(self):
        files = {'start.sh': b'x', 'CON': b'a', 'nul.txt': b'b', 'a:b': b'c', 'Foo': b'1',
                 'foo': b'2', 'trailing.': b'd'}
        self.build(files)
        m = archive.extract_zip(self.sh, self.root)
        self.assertEqual((self.root / 'Foo').read_bytes(), b'1')
        self.assertEqual((self.root / 'foo').read_bytes(), b'2')
        self.assertEqual((self.root / 'a:b').read_bytes(), b'c')
        self.assertEqual(depot.verify(self.root, m, posix=True), [])
        depot.remove(self.root, m, posix=True)
        self.assertEqual(list(self.root.rglob('*')), [])
        with self.assertRaises(depot.DepotError):                 # depot's own callers unchanged
            depot.safe_join('x', 'a:b')
        self.assertEqual(depot.safe_join('x', 'a:b', True).name, 'a:b')
        with self.assertRaises(depot.DepotError):
            depot.safe_join('x', '../a', True)

    def test_odd_links_are_depot_errors(self):
        self.build(links={'bad': 'x\0y'})
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root)
        self.build(links={'game': 'start.sh'})              # a link where a folder is
        with self.assertRaises(depot.DepotError):
            archive.extract_zip(self.sh, self.root)


if __name__ == '__main__':
    unittest.main()
