"""nexus.depot: the store-neutral depot engine. A manifest of files made of
chunks is planned, fetched through an injected `fetch(chunk) -> bytes`,
verified and written; it resumes, updates, verifies and removes."""

import ast
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import depot, net, platform  # noqa: E402
from tests.oskind import windows_only  # noqa: E402


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def build(files: dict, size: int = 8, compress: bool = True, build_id: str = 'b1'):
    """A Manifest for {path: bytes} cut into `size`-byte chunks (equal chunks
    are shared), and the {key: fetched bytes} a store would serve."""
    chunks, blobs, entries = {}, {}, []
    for path, data in files.items():
        parts = []
        for off in range(0, len(data), size):
            raw = data[off:off + size]
            wire = zlib.compress(raw) if compress else raw
            key = md5(raw)
            chunks[key] = depot.Chunk(key, len(raw), len(wire), md5(raw), md5(wire),
                                      'zlib' if compress else 'none')
            blobs[key] = wire
            parts.append(depot.Part(key, off, len(raw)))
        entries.append(depot.Entry(path, parts=tuple(parts), size=len(data), md5=md5(data)))
    return depot.Manifest(build_id, tuple(entries), chunks), blobs


class FakeFetch:
    """fetch(chunk) -> bytes from `blobs`, counting calls per key; raises
    OSError on the `fail_at`-th call (1-based) when given."""

    def __init__(self, blobs, fail_at=None):
        self.blobs, self.fail_at, self.calls = blobs, fail_at, []
        self.lock = threading.Lock()

    def __call__(self, chunk):
        with self.lock:
            self.calls.append(chunk.key)
            if self.fail_at and len(self.calls) == self.fail_at:
                raise OSError('network down')
        return self.blobs[chunk.key]


class Paths(unittest.TestCase):
    def test_refuses_dotdot_rooted_drive(self):
        root = Path('/games/x')
        for bad in ('..\\evil.exe', 'a/../../b', '/etc/passwd', '\\root', 'C:\\Windows',
                    'a/b:stream', 'a\0b', '', '.nexus/depot.json', '.NEXUS\\x', 'a/..'):
            with self.subTest(bad=bad), self.assertRaises(depot.DepotError) as cm:
                depot.safe_join(root, bad)
            self.assertEqual(cm.exception.kind, 'path')

    def test_refuses_windows_names_and_trailing_dots(self):
        for bad in ('CON', 'con.txt', 'a/NUL.x', 'sub\\COM1', 'LPT9.log', 'Aux', 'x.', 'x ',
                    'dir./f', 'dir /f'):
            with self.subTest(bad=bad), self.assertRaises(depot.DepotError):
                depot.safe_join('/g', bad)
        for fine in ('console.txt', 'COM10', 'a.b', '.hidden', 'auxiliary/x'):
            depot.safe_join('/g', fine)

    def test_mixed_separators(self):
        root = Path('/games/x')
        self.assertEqual(depot.safe_join(root, 'bin\\sub/Lantern.exe'),
                         root / 'bin' / 'sub' / 'Lantern.exe')
        self.assertEqual(depot.safe_join(root, './a//b'), root / 'a' / 'b')


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)

    def test_fresh_sizes_and_need(self):
        m, blobs = build({'a.bin': b'12345678' * 2, 'sub/b.bin': b'12345678abc'})
        p = depot.plan(m, self.dest)
        self.assertEqual(p.files_total, 2)
        self.assertEqual(p.write, 16 + 11)
        self.assertEqual(p.need, 27)
        self.assertEqual(sorted(p.fetch), sorted(blobs))          # the shared chunk once
        self.assertEqual(p.download, sum(len(b) for b in blobs.values()))
        self.assertEqual(len(p.fetch[md5(b'12345678')]), 3)        # three uses
        self.assertEqual(p.short_by(100), 0)
        self.assertEqual(p.short_by(20), 7)

    def test_case_collision_refused(self):
        m, _ = build({'Data/A.txt': b'x', 'data/a.TXT': b'y'})
        with self.assertRaises(depot.DepotError) as cm:
            depot.plan(m, self.dest)
        self.assertEqual(cm.exception.kind, 'manifest')

    def test_link_outside_dest_refused(self):
        for target in ('../../etc/passwd', '/etc/passwd', 'C:\\x'):
            m = depot.Manifest('b', (depot.Entry('lib/x.so', kind='link', target=target),))
            with self.subTest(target=target), self.assertRaises(depot.DepotError):
                depot.plan(m, self.dest)
        ok = depot.Manifest('b', (depot.Entry('lib/x.so', kind='link', target='y.so.1'),))
        depot.plan(ok, self.dest)

    def test_reuses_existing_folder_case(self):
        (self.dest / 'Data').mkdir(parents=True)
        m, _ = build({'data/x.bin': b'abc', 'DATA/y.bin': b'def'})
        p = depot.plan(m, self.dest)
        self.assertEqual(p.paths['data/x.bin'], self.dest / 'Data' / 'x.bin')
        self.assertEqual(p.paths['DATA/y.bin'], self.dest / 'Data' / 'y.bin')


class Manifests(unittest.TestCase):
    """A manifest that doesn't add up is refused before anything downloads."""

    def entry(self, parts, size=8, md5=None):
        return depot.Manifest('b', (depot.Entry('f', parts=tuple(parts), size=size, md5=md5),),
                              {'k': depot.Chunk('k', 8, 8)})

    def refused(self, m):
        with self.assertRaises(depot.DepotError) as cm:
            depot.plan(m, Path('/nowhere/game'))
        self.assertEqual(cm.exception.kind, 'manifest')

    def test_bad_parts_refused(self):
        P = depot.Part
        for name, m in {
            'part larger than chunk': self.entry([P('k', 0, 9)], size=9),
            'skip + size past the chunk': self.entry([P('k', 0, 6, 4)], size=6),
            'past the end of the file': self.entry([P('k', 4, 8)], size=8),
            'negative offset': self.entry([P('k', -8, 8), P('k', 8, 8)], size=8),
            'gap': self.entry([P('k', 0, 4)], size=8),
            'short': self.entry([P('k', 0, 8)], size=16),
            'overlap': self.entry([P('k', 0, 8), P('k', 4, 4)], size=8),
            'unknown chunk': self.entry([P('nope', 0, 8)]),
        }.items():
            with self.subTest(name):
                self.refused(m)

    def test_good_shapes_pass(self):
        P = depot.Part
        depot.plan(self.entry([P('k', 8, 8), P('k', 0, 8)], size=16), Path('/nowhere/g'))
        depot.plan(self.entry([P('k', 0, 4, 4)], size=4), Path('/nowhere/g'))
        depot.plan(self.entry([P('k', 8, 8)], size=16, md5='0' * 32), Path('/nowhere/g'))  # a hole

    def test_file_and_folder_of_the_same_name_refused(self):
        m = depot.Manifest('b', (depot.Entry('a'), depot.Entry('a/b')))
        self.refused(m)


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(depot, '_BACKOFF', 0)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self, m, blobs, **kw):
        fetch = FakeFetch(blobs)
        depot.run(depot.plan(m, self.dest), fetch, **kw)
        return fetch

    def test_fixture_install(self):
        files = {'a.bin': bytes(range(40)), 'sub/dir/b.txt': b'hello world, depot', 'empty': b''}
        m, blobs = build(files)
        seen = []
        self.install(m, blobs, progress=seen.append)
        for path, data in files.items():
            self.assertEqual((self.dest / path).read_bytes(), data, path)
        self.assertEqual([p for p in self.dest.rglob('*') if p.name.endswith(depot.PART)], [])
        last = seen[-1]
        self.assertEqual((last.files_done, last.files_total), (3, 3))
        self.assertEqual((last.written, last.expected), (58, 58))
        self.assertEqual(last.downloaded, last.download_total)

    def test_uncompressed_codec(self):
        m, blobs = build({'a': b'plain bytes here'}, compress=False)
        self.install(m, blobs)
        self.assertEqual((self.dest / 'a').read_bytes(), b'plain bytes here')

    def test_sfc_fetched_once(self):
        blob = b'AAAABBBB'
        key = md5(blob)
        chunks = {key: depot.Chunk(key, 8, 8, md5(blob), md5(blob), 'none')}
        entries = (depot.Entry('one', parts=(depot.Part(key, 0, 4, 0),), size=4, md5=md5(b'AAAA')),
                   depot.Entry('two', parts=(depot.Part(key, 0, 4, 4),), size=4, md5=md5(b'BBBB')))
        fetch = self.install(depot.Manifest('b', entries, chunks), {key: blob})
        self.assertEqual(fetch.calls, [key])
        self.assertEqual((self.dest / 'one').read_bytes(), b'AAAA')
        self.assertEqual((self.dest / 'two').read_bytes(), b'BBBB')

    def test_shared_chunk_fetched_once(self):
        m, blobs = build({'a': b'12345678', 'b': b'12345678', 'c': b'12345678'})
        fetch = self.install(m, blobs)
        self.assertEqual(len(fetch.calls), 1)
        self.assertEqual((self.dest / 'c').read_bytes(), b'12345678')

    def test_bad_cmd5_retries_then_raises(self):
        m, blobs = build({'a': b'12345678'})
        key = next(iter(blobs))
        fetch = FakeFetch({key: blobs[key][:-1] + b'!'})
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(m, self.dest), fetch, retries=2)
        self.assertEqual(cm.exception.kind, 'hash')
        self.assertEqual(len(fetch.calls), 3)
        self.assertFalse((self.dest / 'a').exists())

    def test_fetch_failure_retries_then_succeeds(self):
        m, blobs = build({'a': b'12345678'})
        fetch = FakeFetch(blobs, fail_at=1)
        depot.run(depot.plan(m, self.dest), fetch)
        self.assertEqual(len(fetch.calls), 2)
        self.assertEqual((self.dest / 'a').read_bytes(), b'12345678')

    def test_a_429_waits_what_the_server_asked_capped_at_a_minute(self):
        from nexus import net
        m, blobs = build({'a': b'12345678'})
        for asked, want in ((7, 7), (500, 60), (None, 0.5)):
            fails = [net.NetError('slow down', 429, asked)]
            real = FakeFetch(blobs)

            def fetch(chunk, real=real, fails=fails):
                if fails:
                    raise fails.pop()
                return real(chunk)
            slept = []
            with mock.patch.object(depot, '_BACKOFF', 0.5), \
                    mock.patch.object(depot.time, 'sleep', slept.append):
                depot.run(depot.plan(m, self.dest / str(asked)), fetch)
            self.assertEqual(slept, [want])

    def test_file_md5_mismatch_drops_part(self):
        m, blobs = build({'a': b'12345678'})
        bad = depot.Manifest('b1', (depot.Entry('a', parts=m.entries[0].parts, size=8,
                                                md5=md5(b'nope')),), m.chunks)
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(bad, self.dest), FakeFetch(blobs))
        self.assertEqual(cm.exception.kind, 'hash')
        self.assertEqual(sorted(p.name for p in self.dest.iterdir() if p.is_file()), [])

    def test_exec_bit(self):
        m, blobs = build({'run.sh': b'#!/bin/sh\n'})
        e = depot.Entry('run.sh', parts=m.entries[0].parts, size=m.entries[0].size,
                        md5=m.entries[0].md5, exec=True)
        self.install(depot.Manifest('b', (e,), m.chunks), blobs)
        self.assertTrue(os.access(self.dest / 'run.sh', os.X_OK))

    def test_symlink_and_copy_fallback(self):
        m, blobs = build({'lib/b.so.1': b'ELF'})
        link = depot.Entry('lib/b.so', kind='link', target='b.so.1')
        full = depot.Manifest('b', (*m.entries, link), m.chunks)
        self.install(full, blobs)
        self.assertEqual(os.readlink(self.dest / 'lib' / 'b.so'), 'b.so.1')
        (self.dest / 'lib' / 'b.so').unlink()
        with mock.patch('os.symlink', side_effect=OSError('privilege')):
            depot.run(depot.plan(full, self.dest), FakeFetch(blobs))
        copy = self.dest / 'lib' / 'b.so'
        self.assertFalse(copy.is_symlink())
        self.assertEqual(copy.read_bytes(), b'ELF')

    def test_link_target_backslashes(self):
        m, blobs = build({'s/x': b'data'})
        full = depot.Manifest('b', (*m.entries, depot.Entry('l', kind='link', target='s\\x')),
                              m.chunks)
        self.install(full, blobs)
        self.assertEqual(os.readlink(self.dest / 'l'), 's/x')

    def test_copy_fallback_takes_folders_and_refuses_the_rest(self):
        m, blobs = build({'s/x': b'data'})
        full = depot.Manifest('b', (*m.entries, depot.Entry('l', kind='link', target='s')),
                              m.chunks)
        with mock.patch('os.symlink', side_effect=OSError('privilege')):
            self.install(full, blobs)
            self.assertEqual((self.dest / 'l' / 'x').read_bytes(), b'data')
            missing = depot.Manifest('b', (depot.Entry('l2', kind='link', target='nowhere'),))
            with self.assertRaises(depot.DepotError):
                depot.run(depot.plan(missing, self.dest), FakeFetch({}))

    def test_real_folder_at_the_link_path_is_an_error(self):
        (self.dest / 'l').mkdir(parents=True)
        m = depot.Manifest('b', (depot.Entry('s', kind='dir'), depot.Entry('l', kind='link',
                                                                          target='s')))
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(m, self.dest), FakeFetch({}))
        self.assertEqual(cm.exception.kind, 'disk')

    def test_checksums_compare_case_insensitively(self):
        data = b'abcd'
        wire = zlib.compress(data)
        chunk = depot.Chunk('k', 4, len(wire), md5(data).upper(), md5(wire).upper())
        e = depot.Entry('f', parts=(depot.Part('k', 0, 4),), size=4, md5=md5(data).upper(),
                        sha256=hashlib.sha256(data).hexdigest().upper())
        m = depot.Manifest('b', (e,), {'k': chunk})
        depot.run(depot.plan(m, self.dest), FakeFetch({'k': wire}))
        self.assertEqual((self.dest / 'f').read_bytes(), data)
        self.assertEqual(depot.verify(self.dest, m), [])

    def test_auth_and_missing_are_not_retried(self):
        m, blobs = build({'a': b'12345678'})
        for status, kind in ((401, 'auth'), (403, 'auth'), (404, 'missing')):
            fetch = mock.Mock(side_effect=net.NetError('https://cdn.example', status))
            with self.subTest(status=status), self.assertRaises(depot.DepotError) as cm:
                depot.run(depot.plan(m, self.dest), fetch)
            self.assertEqual((cm.exception.kind, fetch.call_count), (kind, 1))
        fetch = mock.Mock(side_effect=net.NetError('https://cdn.example', 500))
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(m, self.dest), fetch, retries=2)
        self.assertEqual((cm.exception.kind, fetch.call_count), ('fetch', 3))

    def test_cancel_between_retries(self):
        m, blobs = build({'a': b'12345678'})
        fetch = FakeFetch(blobs, fail_at=1)
        with self.assertRaises(depot.Cancelled):
            depot.run(depot.plan(m, self.dest), fetch, cancel=lambda: bool(fetch.calls))
        self.assertEqual(len(fetch.calls), 1)

    def test_long_names_get_a_short_part_name(self):
        name = 'n' * 250
        m, blobs = build({name: b'12345678'})
        self.install(m, blobs)
        from nexus import platform        # past MAX_PATH on Windows: read it the way Nexus wrote it
        self.addCleanup(lambda: os.remove(platform.long_path(self.dest / name)))   # before tmp's rmtree
        with open(platform.long_path(self.dest / name), 'rb') as f:
            self.assertEqual(f.read(), b'12345678')

    def test_dirs_are_made(self):
        m = depot.Manifest('b', (depot.Entry('saves/empty', kind='dir'),))
        self.install(m, {})
        self.assertTrue((self.dest / 'saves' / 'empty').is_dir())


class Resume(unittest.TestCase):
    FILES = {'a.bin': b'AAAAAAAA11111111', 'b.bin': b'BBBBBBBB22222222'}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(depot, '_BACKOFF', 0)
        patch.start()
        self.addCleanup(patch.stop)
        self.journal = self.dest / '.nexus' / 'depot.json'      # the old whole-file journal
        self.log = self.dest / '.nexus' / 'depot.log'

    def logged(self):
        """(build, chunk keys) in the journal log."""
        head, *lines = self.log.read_text().splitlines()
        return json.loads(head)['build'], sorted(x[1:] for x in lines if x[0] == 'c')

    def test_kill_at_chunk_n_resumes_without_refetch(self):
        m, blobs = build(self.FILES)
        first = FakeFetch(blobs, fail_at=3)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), first, workers=1, retries=0)
        self.assertEqual(self.logged()[0], 'b1')
        second = FakeFetch(blobs)
        again = depot.plan(m, self.dest)
        left = [k for k in blobs if k not in first.calls[:2]]
        self.assertEqual(sorted(again.fetch), sorted(left))
        depot.run(again, second, workers=1)
        self.assertFalse(set(second.calls) & set(first.calls[:2]))
        for path, data in self.FILES.items():
            self.assertEqual((self.dest / path).read_bytes(), data)
        self.assertFalse(self.journal.exists() or self.log.exists())

    def test_old_depot_json_still_resumes(self):
        m, blobs = build(self.FILES)
        first = FakeFetch(blobs, fail_at=3)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), first, workers=1, retries=0)
        done = first.calls[:2]
        # what an older Nexus left: a depot.json and no log
        (self.dest / '.nexus' / 'depot.log').unlink(missing_ok=True)
        self.journal.write_text(json.dumps({'v': 1, 'build': 'b1', 'files': ['a.bin'],
                                            'chunks': sorted(done)}))
        again = depot.plan(m, self.dest)
        self.assertEqual(sorted(again.fetch), sorted(k for k in blobs if k not in done))
        second = FakeFetch(blobs)
        depot.run(again, second, workers=1)
        self.assertFalse(set(second.calls) & set(done))
        for path, data in self.FILES.items():
            self.assertEqual((self.dest / path).read_bytes(), data)
        self.assertFalse(self.journal.exists())
        self.assertFalse((self.dest / '.nexus' / 'depot.log').exists())

    def test_journal_is_appended_and_a_torn_tail_is_ignored(self):
        m, blobs = build(self.FILES)
        first = FakeFetch(blobs, fail_at=4)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), first, workers=1, retries=0)
        log = self.dest / '.nexus' / 'depot.log'
        self.assertTrue(log.exists())
        self.assertFalse(self.journal.exists())
        with open(log, 'ab') as f:
            f.write(b'c' + md5(b'BBBBBBBB').encode()[:10])       # killed mid-line
        again = depot.plan(m, self.dest)
        self.assertEqual(sorted(again.fetch), sorted(k for k in blobs if k not in first.calls[:3]))
        second = FakeFetch(blobs)
        depot.run(again, second, workers=1)
        for path, data in self.FILES.items():
            self.assertEqual((self.dest / path).read_bytes(), data)

    def test_remove_and_forget_delete_both_journals(self):
        m, blobs = build(self.FILES)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), FakeFetch(blobs, fail_at=3), workers=1, retries=0)
        self.journal.write_text('{}')
        depot.remove(self.dest, m)
        self.assertFalse((self.dest / '.nexus').exists())
        # a finished install leaves neither
        depot.run(depot.plan(m, self.dest), FakeFetch(blobs))
        self.assertEqual(sorted(p.name for p in (self.dest / '.nexus').glob('*')), [])

    def test_100k_chunk_journal_resumes_under_1s(self):
        n = 100_000
        keys = [f'k{i:06d}' for i in range(n)]
        chunks = {k: depot.Chunk(k, 1, 1, codec='none') for k in keys}
        entry = depot.Entry('big.bin', size=n, parts=tuple(depot.Part(k, i, 1)
                                                           for i, k in enumerate(keys)))
        m = depot.Manifest('b1', (entry,), chunks)
        (self.dest / '.nexus').mkdir(parents=True)
        (self.dest / 'big.bin.nexus-part').write_bytes(b'\0' * n)
        run = depot._Run(depot.plan(m, self.dest), None, None, None, 1, 0)
        run.chunks.update(keys[:n - 10])
        run.save(True)
        self.assertEqual(len(depot.plan(m, self.dest).fetch), 10)       # the log is there
        t = time.perf_counter()
        for _ in range(3):
            p = depot.plan(m, self.dest)
        self.assertEqual(sorted(p.fetch), keys[n - 10:])
        self.assertLess((time.perf_counter() - t) / 3, 1.0)
        # saving after more chunks lands appends, not a rewrite of 100k lines
        before = (self.dest / '.nexus' / 'depot.log').stat().st_size
        run.chunks.update(keys[n - 5:])
        run.save(True)
        grown = (self.dest / '.nexus' / 'depot.log').stat().st_size - before
        self.assertLess(grown, 100)

    def test_other_build_journal_ignored(self):
        m, blobs = build(self.FILES)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), FakeFetch(blobs, fail_at=3), workers=1, retries=0)
        other, _ = build(self.FILES, build_id='b2')
        p = depot.plan(other, self.dest)
        self.assertEqual(sorted(p.fetch), sorted(blobs))
        self.assertEqual(p.reused, 0)

    def test_part_of_wrong_size_starts_over(self):
        m, blobs = build(self.FILES)
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(m, self.dest), FakeFetch(blobs, fail_at=3), workers=1, retries=0)
        for part in self.dest.glob('*' + depot.PART):
            part.write_bytes(b'short')
        p = depot.plan(m, self.dest)
        wanted = {part.chunk for part in m.entries[1].parts}      # a.bin finished earlier
        self.assertEqual(set(p.fetch), wanted)
        self.assertEqual(p.reused, 0)

    def test_cancel_saves_journal(self):
        m, blobs = build(self.FILES)
        fetch = FakeFetch(blobs)
        with self.assertRaises(depot.Cancelled):
            depot.run(depot.plan(m, self.dest), fetch, workers=1,
                      cancel=lambda: len(fetch.calls) >= 2)
        self.assertEqual(self.logged()[1], sorted(fetch.calls))
        self.assertEqual(len(fetch.calls), 2)


class Update(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(depot, '_BACKOFF', 0)
        patch.start()
        self.addCleanup(patch.stop)

    def old_install(self, files):
        m, blobs = build(files, build_id='old')
        depot.run(depot.plan(m, self.dest), FakeFetch(blobs))
        return m

    def test_diff_kinds(self):
        old, _ = build({'a.bin': b'1111', 'b.bin': b'2222', 'gone': b'3'})
        new, _ = build({'A.BIN': b'1111', 'b.bin': b'2223', 'fresh': b'4'})
        d = depot.diff(old, new)
        self.assertEqual([e.path for e in d.added], ['fresh'])
        self.assertEqual([e.path for e in d.changed], ['b.bin'])
        self.assertEqual([e.path for e in d.removed], ['gone'])

    def test_update_fetches_only_changed_chunks(self):
        old = self.old_install({'a': b'AAAAAAAAYYYYYYYY', 'big': b'XXXXXXXXWWWWWWWW'})
        new, blobs = build({'a': b'AAAAAAAAYYYYYYYY', 'big': b'YYYYYYYYZZZZZZZZ'}, build_id='new')
        p = depot.plan(new, self.dest, old=old)
        self.assertEqual(p.download, new.chunks[md5(b'ZZZZZZZZ')].csize)
        self.assertEqual([e.path for e in p.done], ['a'])
        fetch = FakeFetch(blobs)
        depot.run(p, fetch)
        self.assertEqual(fetch.calls, [md5(b'ZZZZZZZZ')])
        self.assertEqual((self.dest / 'big').read_bytes(), b'YYYYYYYYZZZZZZZZ')
        self.assertEqual((self.dest / 'a').read_bytes(), b'AAAAAAAAYYYYYYYY')

    def test_planning_many_unchanged_files_is_fast(self):
        n = 20000
        ents = tuple(depot.Entry(f'd{i % 50}/f{i}') for i in range(n))
        old, new = depot.Manifest('1', ents), depot.Manifest('2', ents)
        depot.run(depot.plan(old, self.dest), FakeFetch({}))
        start = time.monotonic()
        p = depot.plan(new, self.dest, old=old)
        self.assertEqual(len(p.done), n)
        self.assertLess(time.monotonic() - start, 3)

    def test_cancel_stops_local_copies(self):
        old = self.old_install({'a': b'AAAAAAAAYYYYYYYY'})
        new, blobs = build({'a': b'AAAAAAAAYYYYYYYY', 'c': b'YYYYYYYY'}, build_id='new')
        with self.assertRaises(depot.Cancelled):
            depot.run(depot.plan(new, self.dest, old=old), FakeFetch(blobs), cancel=lambda: True)

    def test_bad_local_source_falls_back_to_fetch(self):
        old = self.old_install({'a': b'AAAAAAAAYYYYYYYY'})
        (self.dest / 'a').write_bytes(b'AAAAAAAAQQQQQQQQ')          # edited behind our back
        new, blobs = build({'a': b'AAAAAAAAYYYYYYYY', 'c': b'YYYYYYYY'}, build_id='new')
        fetch = FakeFetch(blobs)
        depot.run(depot.plan(new, self.dest, old=old), fetch)
        self.assertEqual((self.dest / 'c').read_bytes(), b'YYYYYYYY')

    def test_removed_files_deleted_last(self):
        old = self.old_install({'keep': b'12345678', 'gone.txt': b'x', 'sub/old.bin': b'y'})
        new, blobs = build({'keep': b'12345678', 'new': b'87654321'}, build_id='new')
        with self.assertRaises(depot.DepotError):
            depot.run(depot.plan(new, self.dest, old=old), FakeFetch(blobs, fail_at=1), retries=0)
        self.assertTrue((self.dest / 'gone.txt').exists())
        depot.run(depot.plan(new, self.dest, old=old), FakeFetch(blobs))
        self.assertFalse((self.dest / 'gone.txt').exists())
        self.assertFalse((self.dest / 'sub').exists())
        self.assertTrue((self.dest / 'keep').exists())


class Verify(unittest.TestCase):
    FILES = {'a.bin': b'AAAAAAAABBBBBBBB', 'sub/b.bin': b'CCCCCCCCDDDDDDDD', 'c.bin': b'EEEEEEEE'}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)

    def installed(self, hashed=True):
        m, blobs = build(self.FILES)
        if not hashed:      # chunk checks only
            m = depot.Manifest(m.build, tuple(depot.Entry(e.path, parts=e.parts, size=e.size)
                                              for e in m.entries), m.chunks)
        depot.run(depot.plan(m, self.dest), FakeFetch(blobs))
        return m, blobs

    def test_corrupt_file_found_and_repaired_alone(self):
        for hashed in (True, False):
            with self.subTest(hashed=hashed):
                m, blobs = self.installed(hashed)
                (self.dest / 'a.bin').write_bytes(b'AAAAAAAAXXXXXXXX')       # same size, wrong bytes
                (self.dest / 'sub' / 'b.bin').unlink()
                seen = []
                broken = depot.verify(self.dest, m, progress=seen.append)
                self.assertEqual(sorted(e.path for e in broken), ['a.bin', 'sub/b.bin'])
                self.assertEqual(seen[-1].files_done, 3)
                fetch = FakeFetch(blobs)
                depot.run(depot.plan(m.only(broken), self.dest), fetch)
                self.assertEqual(sorted(fetch.calls), sorted({md5(self.FILES[e.path][o:o + 8])
                                                              for e in broken for o in (0, 8)}))
                self.assertEqual(depot.verify(self.dest, m), [])

    def test_wrong_size_is_broken_and_cancel_raises(self):
        m, _ = self.installed(hashed=False)
        (self.dest / 'c.bin').write_bytes(b'short')
        self.assertEqual([e.path for e in depot.verify(self.dest, m)], ['c.bin'])
        with self.assertRaises(depot.Cancelled):
            depot.verify(self.dest, m, cancel=lambda: True)


class Sha1(unittest.TestCase):
    """Stores that name chunks and files by SHA-1 (Epic) need no md5."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'game'
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(depot, '_BACKOFF', 0)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def sha1_build(data: bytes, file_sha1=None, chunk_sha1=None):
        key = 'c1'
        chunk = depot.Chunk(key, len(data), len(data), codec='none',
                            sha1=chunk_sha1 or hashlib.sha1(data).hexdigest().upper())
        entry = depot.Entry('a.bin', parts=(depot.Part(key, 0, len(data)),), size=len(data),
                            sha1=file_sha1 or hashlib.sha1(data).hexdigest())
        return depot.Manifest('b1', (entry,), {key: chunk}), {key: data}

    def test_chunk_and_file_sha1_checked(self):
        data = b'sha one data!'
        m, blobs = self.sha1_build(data)
        depot.run(depot.plan(m, self.dest), FakeFetch(blobs), retries=0)    # upper-case chunk hash ok
        self.assertEqual((self.dest / 'a.bin').read_bytes(), data)
        self.assertEqual(depot.verify(self.dest, m), [])
        (self.dest / 'a.bin').write_bytes(b'x' * len(data))
        self.assertEqual([e.path for e in depot.verify(self.dest, m)], ['a.bin'])
        # a chunk that fails its sha1
        bad, blobs = self.sha1_build(data, chunk_sha1='0' * 40)
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(bad, Path(self.tmp.name) / 'g2'), FakeFetch(blobs), retries=0)
        self.assertEqual(cm.exception.kind, 'hash')
        # a file that fails its sha1 while its chunk is fine
        bad, blobs = self.sha1_build(data, file_sha1='1' * 40)
        g3 = Path(self.tmp.name) / 'g3'
        with self.assertRaises(depot.DepotError) as cm:
            depot.run(depot.plan(bad, g3), FakeFetch(blobs), retries=0)
        self.assertEqual(cm.exception.kind, 'hash')
        self.assertFalse((g3 / 'a.bin').exists())

    def test_sha1_decides_sameness_and_chunk_reuse(self):
        a = depot.Entry('f', size=3, sha1='AA' * 20)
        self.assertFalse(depot._same(a, depot.Entry('f', size=3, sha1='bb' * 20)))
        self.assertTrue(depot._same(a, depot.Entry('f', size=3, sha1='aa' * 20)))
        raw = b'12345678'
        sha = hashlib.sha1(raw).hexdigest()
        ch = depot.Chunk('c1', 8, 8, codec='none', sha1=sha)
        old = depot.Manifest('b1', (depot.Entry('keep', parts=(depot.Part('c1', 0, 8),), size=8),),
                             {'c1': ch})
        blobs = {'c1': raw}
        depot.run(depot.plan(old, self.dest), FakeFetch(blobs))
        ch2 = depot.Chunk('n9', 8, 8, codec='none', sha1=sha)
        new = depot.Manifest('b2', (depot.Entry('keep', parts=(depot.Part('c1', 0, 8),), size=8),
                                    depot.Entry('fresh', parts=(depot.Part('n9', 0, 8),), size=8)),
                             {'c1': ch, 'n9': ch2})
        p = depot.plan(new, self.dest, old=old)
        self.assertIn('n9', p.copy)
        fetch = FakeFetch(blobs)
        depot.run(p, fetch)
        self.assertEqual(fetch.calls, [])
        self.assertEqual((self.dest / 'fresh').read_bytes(), raw)


class Serialise(unittest.TestCase):
    def test_round_trip_and_bad_data(self):
        m, _ = build({'a.bin': b'AAAAAAAABBBBBBBB', 'sub/b.bin': b'CCCCCCCC'})
        m = depot.Manifest('b9', m.entries + (
            depot.Entry('d', kind='dir'),
            depot.Entry('l', kind='link', target='a.bin'),
            depot.Entry('x', size=0, sha256='ab' * 32, exec=True)), m.chunks)
        d = depot.dump(m)
        self.assertEqual(depot.load(json.loads(json.dumps(d))), m)
        for name, bad in {'not a dict': [], 'no entries': {'build': 'b'},
                          'entry is not a dict': {'build': 'b', 'entries': [1], 'chunks': {}},
                          'part is short': {'build': 'b', 'chunks': {},
                                            'entries': [{'path': 'f', 'parts': [['k']]}]},
                          'size is text': {'build': 'b', 'chunks': {},
                                           'entries': [{'path': 'f', 'size': 'x'}]}}.items():
            with self.subTest(name):
                with self.assertRaises(depot.DepotError) as cm:
                    depot.load(bad)
                self.assertEqual(cm.exception.kind, 'manifest')

    def test_old_five_field_dump_loads(self):
        old = {'build': 'b0',
               'chunks': {'k': [8, 5, 'a' * 32, 'b' * 32, 'zlib'], 'n': [4, 4, None, None, 'none']},
               'entries': [{'path': 'f', 'kind': 'file', 'size': 8, 'md5': 'c' * 32,
                            'sha256': None, 'exec': False, 'target': None,
                            'parts': [['k', 0, 8, 0]]}]}
        m = depot.load(json.loads(json.dumps(old)))
        self.assertIsNone(m.chunks['k'].sha1)
        self.assertEqual(m.chunks['k'], depot.Chunk('k', 8, 5, 'a' * 32, 'b' * 32, 'zlib'))
        self.assertIsNone(m.entries[0].sha1)
        self.assertEqual(depot.dump(m)['chunks'], old['chunks'])     # still written as 5 fields

    def test_sha1_round_trips(self):
        m = depot.Manifest('b', (depot.Entry('f', size=4, sha1='ab' * 20,
                                             parts=(depot.Part('k', 0, 4),)),),
                           {'k': depot.Chunk('k', 4, 4, codec='none', sha1='cd' * 20)})
        d = json.loads(json.dumps(depot.dump(m)))
        self.assertEqual(len(d['chunks']['k']), 6)
        self.assertEqual(depot.load(d), m)


class Remove(unittest.TestCase):
    def test_only_listed_and_empty_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'game'
            m, blobs = build({'a.bin': b'12345678', 'sub/deep/b.bin': b'abcdefgh',
                              'saves/g.bin': b'zzzzzzzz'})
            depot.run(depot.plan(m, dest), FakeFetch(blobs))
            (dest / 'saves' / 'user.sav').write_text('mine')
            (dest / 'a.bin.nexus-part').write_bytes(b'x')
            (dest / '.nexus').mkdir(exist_ok=True)
            (dest / '.nexus' / 'depot.json').write_text('{}')
            self.assertEqual(depot.remove(dest, m), 3)
            self.assertEqual(sorted(p.relative_to(dest).as_posix() for p in dest.rglob('*')),
                             ['saves', 'saves/user.sav'])
            self.assertTrue(dest.is_dir())


class Seams(unittest.TestCase):
    def test_no_qt_feature_store_imports(self):
        tree = ast.parse(Path(depot.__file__).read_text(encoding='utf-8'))
        ours = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split('.')[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level:
                ours.update(a.name for a in node.names)
                continue
            elif isinstance(node, ast.ImportFrom):
                mods = [(node.module or '').split('.')[0]]
            else:
                continue
            self.assertTrue(set(mods) <= sys.stdlib_module_names, mods)
        self.assertLessEqual(ours, {'net', 'platform'})

    def test_long_path_used(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(platform, 'long_path', side_effect=str) as lp:
            dest = Path(tmp) / 'game'
            m, blobs = build({'a.bin': b'12345678'})
            depot.run(depot.plan(m, dest), FakeFetch(blobs))
            used = {str(c.args[0]) for c in lp.call_args_list}
            self.assertIn(str(dest / 'a.bin'), used)
            self.assertIn(str(dest / ('a.bin' + depot.PART)), used)

    def test_http_fetcher_hides_the_url_and_bounds_the_body(self):
        chunk = depot.Chunk('k1', 8, 5)
        with mock.patch.object(net, 'get', return_value=b'12345') as get:
            fetch = depot.http_fetcher(lambda c: f'https://cdn.example/{c.key}?sig=1', timeout=9)
            self.assertEqual(fetch(chunk), b'12345')
        get.assert_called_once_with('https://cdn.example/k1?sig=1', timeout=9,
                                    secret=True, limit=5)

    def test_http_fetcher_over_a_pool(self):
        pool = mock.Mock()
        pool.get.return_value = b'12345'
        fetch = depot.http_fetcher(lambda c: f'https://cdn.example/{c.key}?sig=1', timeout=9,
                                   pool=pool)
        self.assertEqual(fetch(depot.Chunk('k1', 8, 5)), b'12345')
        pool.get.assert_called_once_with('https://cdn.example/k1?sig=1', timeout=9,
                                         secret=True, limit=5)


class LongPaths(unittest.TestCase):
    """A store game's deep files past Windows' 260 characters, with long
    paths off as Windows ships (w-210): depot's file calls go through
    platform.long_path. Real paths, so the VM checks it."""

    @windows_only
    def test_writes_verifies_removes_past_260(self):
        import shutil
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, platform.long_path(tmp), True)
        dest = Path(tmp) / ('d' * 90) / ('e' * 90) / 'game'
        deep = 'Content/' + 'Paks' * 15 + '/' + 'f' * 40 + '/level.pak'
        m, blobs = build({deep: b'0123456789abcdef' * 3, 'game.exe': b'MZ' * 8})
        target = dest / deep
        self.assertGreater(len(str(target)), 260)
        depot.run(depot.plan(m, dest), FakeFetch(blobs))
        self.assertTrue(os.path.isfile(platform.long_path(target)))
        self.assertEqual(depot.verify(dest, m), [])
        with open(platform.long_path(target), 'r+b') as f:
            f.write(b'X')
        self.assertEqual([e.path for e in depot.verify(dest, m)], [deep])
        depot.run(depot.plan(m.only(depot.verify(dest, m)), dest), FakeFetch(blobs))
        self.assertEqual(depot.verify(dest, m), [])
        self.assertEqual(depot.remove(dest, m), 2)
        self.assertFalse(os.path.exists(platform.long_path(target)))


if __name__ == '__main__':
    unittest.main()
