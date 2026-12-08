"""A store-neutral depot engine: install, update, verify and remove a build
described as a Manifest of files made of chunks. The store adapter builds the
Manifest and supplies `fetch(chunk) -> bytes` (the raw, still compressed
chunk); nothing here knows a store, a URL or Qt."""

import hashlib
import json
import os
import posixpath
import re
import shutil
import threading
import time
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

from . import net, platform

JOURNAL = Path('.nexus') / 'depot.json'     # the whole-file journal older Nexus wrote
LOG = Path('.nexus') / 'depot.log'          # the append-only one: a header, then 'c<chunk>' and 'f<json path>'
PART = '.nexus-part'
_GONE = {401: 'auth', 403: 'auth', 404: 'missing'}
_BACKOFF = 0.5          # seconds, times the attempt number


class DepotError(Exception):
    """`kind`: 'path', 'manifest', 'fetch', 'hash', 'disk'."""

    def __init__(self, msg: str, kind: str = 'fetch'):
        super().__init__(msg)
        self.kind = kind


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Chunk:
    key: str                    # whatever the store calls it (hash, id)
    size: int                   # uncompressed
    csize: int                  # as fetched
    md5: str | None = None      # of the uncompressed bytes
    cmd5: str | None = None     # of the fetched bytes
    codec: str = 'zlib'         # 'zlib' | 'none'
    sha1: str | None = None     # of the uncompressed bytes


@dataclass(frozen=True)
class Part:
    chunk: str                  # Chunk.key
    offset: int                 # where the part starts in the file
    size: int                   # bytes of the chunk's data it uses
    skip: int = 0               # bytes into the chunk's data it starts at


@dataclass(frozen=True)
class Entry:
    path: str
    kind: str = 'file'          # 'file' | 'dir' | 'link'
    parts: tuple = ()
    size: int = 0
    md5: str | None = None
    sha256: str | None = None
    exec: bool = False
    target: str | None = None   # a link's target, relative to its folder
    sha1: str | None = None


@dataclass(frozen=True)
class Manifest:
    build: str
    entries: tuple
    chunks: dict = field(default_factory=dict)

    def only(self, entries) -> 'Manifest':
        """The same build restricted to `entries` (repair, partial updates)."""
        keep = {e.path for e in entries}
        return Manifest(self.build, tuple(e for e in self.entries if e.path in keep),
                        self.chunks)


def dump(m: Manifest) -> dict:
    """`m` as plain JSON-able data (kept beside an installed build)."""
    return {'build': m.build,
            'chunks': {k: [c.size, c.csize, c.md5, c.cmd5, c.codec, *([c.sha1] if c.sha1 else [])]
                       for k, c in m.chunks.items()},
            'entries': [{'path': e.path, 'kind': e.kind, 'size': e.size, 'md5': e.md5,
                         'sha256': e.sha256, 'sha1': e.sha1, 'exec': e.exec, 'target': e.target,
                         'parts': [[p.chunk, p.offset, p.size, p.skip] for p in e.parts]}
                        for e in m.entries]}


def load(d) -> Manifest:
    """The Manifest `dump` made; DepotError('manifest') for anything else."""
    try:
        chunks = {str(k): Chunk(str(k), int(v[0]), int(v[1]), v[2], v[3], str(v[4]),
                                  v[5] if len(v) > 5 else None)
                  for k, v in d['chunks'].items()}
        entries = tuple(
            Entry(str(e['path']), str(e.get('kind', 'file')),
                  tuple(Part(str(q[0]), int(q[1]), int(q[2]), int(q[3])) for q in e.get('parts', ())),
                  int(e.get('size', 0)), e.get('md5'), e.get('sha256'), bool(e.get('exec')),
                  e.get('target'), e.get('sha1'))
            for e in d['entries'])
        return Manifest(str(d['build']), entries, chunks)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        raise DepotError("the saved file list is unreadable", 'manifest') from None


_RESERVED = re.compile(r'(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$', re.I)


def _lc(h: str | None) -> str:
    """A checksum for comparing: stores differ on hex case."""
    return (h or '').lower()


def _fold(rel: str) -> str:
    return rel.replace('\\', '/').casefold()


def _parts(rel: str) -> list:
    return [p for p in re.split(r'[\\/]+', rel or '') if p and p != '.']


def safe_join(root, rel: str, posix: bool = False) -> Path:
    """`rel` (backslashes or slashes) inside `root`. DepotError('path') for
    '..', a root or drive, ':' (NTFS streams), NUL, nothing, our own .nexus
    folder, and names Windows can't have (CON, NUL.txt, trailing '.' or ' ').
    `posix` (a Linux archive) keeps the '..', rooted, NUL and .nexus checks
    and drops the Windows name rules."""
    text = rel or ''
    parts = _parts(text)
    bad = (not parts or '\0' in text or re.match(r'[\\/]', text)
           or '..' in parts or parts[0].lower() == '.nexus')
    if not posix:
        bad = bad or ':' in text or any(_RESERVED.match(x) or x[-1] in '. ' for x in parts)
    if bad:
        raise DepotError(f"unsafe path: {text!r}", 'path')
    return Path(root, *parts)


@dataclass(frozen=True)
class Use:
    """Where a chunk's data goes: `size` bytes from `skip` into it, written
    at `offset` of file `rel`."""
    rel: str
    offset: int
    skip: int
    size: int


@dataclass
class Plan:
    manifest: Manifest
    dest: Path
    paths: dict = field(default_factory=dict)       # entry path -> Path in dest
    fetch: dict = field(default_factory=dict)       # chunk key -> [Use]
    pending: list = field(default_factory=list)     # file Entries to write
    done: list = field(default_factory=list)        # file Entries already in place
    dirs: list = field(default_factory=list)        # dir Entries
    links: list = field(default_factory=list)       # link Entries
    resumed: set = field(default_factory=set)       # paths whose .nexus-part is kept
    kept: set = field(default_factory=set)          # chunk keys already in those parts
    reused: int = 0                                 # bytes those chunks hold
    copy: dict = field(default_factory=dict)       # chunk key -> (old file, offset) to read it from
    removed: list = field(default_factory=list)     # Paths no longer in the build

    @property
    def files_total(self) -> int:
        return len(self.pending) + len(self.done)

    @property
    def download(self) -> int:
        return sum(self.manifest.chunks[k].csize for k in self.fetch if k not in self.copy)

    @property
    def write(self) -> int:
        return sum(e.size for e in self.pending)

    @property
    def need(self) -> int:
        """Disk the files still to write will take."""
        return self.write

    def short_by(self, free: int) -> int:
        """Bytes missing when `free` are available; 0 if enough."""
        return max(0, self.need - free)


class _Folders:
    """Existing folder names by case: a manifest's `data/` lands in `Data/`
    when that is already there. One listing per folder."""

    def __init__(self, root: Path):
        self.root, self.cache = root, {}      # two folders differing only in case: the first listed wins

    def _names(self, folder: Path) -> dict:
        if folder not in self.cache:
            try:
                self.cache[folder] = {n.casefold(): n for n in os.listdir(_os(folder))}
            except OSError:
                self.cache[folder] = {}
        return self.cache[folder]

    def resolve(self, parts: list, whole: bool) -> Path:
        """`parts` under the root; every folder (the last too when `whole`)
        takes an existing folder's spelling."""
        here = self.root
        for i, part in enumerate(parts):
            if whole or i < len(parts) - 1:
                part = self._names(here).get(part.casefold(), part)
            here = here / part
        return here


def _check_parts(e: Entry, chunks: dict) -> None:
    """The parts of file `e` lie inside their chunks and the file, don't
    overlap, and (with no whole-file hash to catch holes) cover all of it."""
    end = 0
    for part in sorted(e.parts, key=lambda q: q.offset):
        c = chunks.get(part.chunk)
        if c is None:
            raise DepotError(f"{e.path}: unknown chunk {part.chunk}", 'manifest')
        if (min(part.offset, part.skip, part.size) < 0 or part.skip + part.size > c.size
                or part.offset + part.size > e.size or part.offset < end):
            raise DepotError(f"{e.path}: parts don't fit", 'manifest')
        if part.offset > end and not (e.md5 or e.sha256 or e.sha1):
            raise DepotError(f"{e.path}: parts leave a gap", 'manifest')
        end = part.offset + part.size
    if end != e.size and not (e.md5 or e.sha256 or e.sha1):
        raise DepotError(f"{e.path}: parts don't cover the file", 'manifest')


def check(manifest: Manifest, posix: bool = False) -> dict:
    """{entry path: normalised parts}; DepotError('manifest') for case-folded
    duplicates, 'path' for an unsafe path or a link leaving the build or
    passing through another link. `posix`: a Linux archive (names are case
    sensitive, no Windows name rules)."""
    fold = (lambda t: t) if posix else (lambda t: t.casefold())
    seen, out = {}, {}
    leaves = {fold('/'.join(_parts(e.path))) for e in manifest.entries if e.kind != 'dir'}
    links = {fold('/'.join(_parts(e.path))) for e in manifest.entries if e.kind == 'link'}
    for e in manifest.entries:
        safe_join('', e.path, posix)
        parts = _parts(e.path)
        key = fold('/'.join(parts))
        if key in seen:
            raise DepotError(f"{e.path} and {seen[key]} differ only in case", 'manifest')
        seen[key] = e.path
        out[e.path] = parts
        if any(fold('/'.join(parts[:i])) in leaves for i in range(1, len(parts))):
            raise DepotError(f"{e.path} sits inside a file", 'manifest')
        if e.kind == 'file':
            _check_parts(e, manifest.chunks)
        if e.kind == 'link':
            target = (e.target or '').replace('\\', '/')
            joined = posixpath.normpath(posixpath.join(*parts[:-1], target)) if parts[:-1] \
                else posixpath.normpath(target)
            if (not target or ':' in target and not posix or '\0' in target
                    or target.startswith('/') or joined == '..' or joined.startswith('../')):
                raise DepotError(f"link {e.path} leaves the folder", 'path')
            stack = []                     # a link's target may not walk through another link
            for comp in [*parts[:-1], *(c for c in target.split('/') if c not in ('', '.'))][:-1]:
                if comp == '..':
                    if stack:
                        stack.pop()
                    continue
                stack.append(comp)
                if fold('/'.join(stack)) in links:
                    raise DepotError(f"link {e.path} passes through another link", 'path')
    return out


_check = check


@dataclass(frozen=True)
class Diff:
    added: tuple
    changed: tuple          # the new entries
    removed: tuple          # the old entries


def _same(a: Entry, b: Entry) -> bool:
    if (a.kind, a.size, a.target) != (b.kind, b.size, b.target):
        return False
    for attr in ('sha256', 'sha1', 'md5'):
        if getattr(a, attr) and getattr(b, attr):
            return _lc(getattr(a, attr)) == _lc(getattr(b, attr))
    return a.parts == b.parts


def diff(old: Manifest, new: Manifest) -> Diff:
    """What `new` adds, changes and drops against `old` (paths by case-folded
    name; same size and hash, or same chunks, means unchanged)."""
    before = {_fold(e.path): e for e in old.entries}
    kept, added, changed = set(), [], []
    for e in new.entries:
        key = _fold(e.path)
        kept.add(key)
        if key not in before:
            added.append(e)
        elif not _same(before[key], e):
            changed.append(e)
    return Diff(tuple(added), tuple(changed),
                tuple(e for k, e in before.items() if k not in kept))


def _part_path(final: Path) -> Path:
    """Where `final` is written until it is whole; a short hashed name when
    the real one plus the suffix would pass a file system's 255 bytes."""
    name = final.name + PART
    if len(name.encode('utf-8')) > 255:
        name = '.' + hashlib.sha1(final.name.encode('utf-8')).hexdigest()[:16] + PART
    return final.with_name(name)


def _size(path) -> int:
    try:
        return os.path.getsize(_os(path))
    except OSError:
        return -1


def _read_log(dest: Path, build: str):
    """(files, chunks, clean) from the append-only log of an interrupted run
    of this build; None for no log, another build's, or an unreadable one.
    `clean` is false when it has duplicates or a torn last line."""
    try:
        raw = (dest / LOG).read_bytes()
    except OSError:
        return None
    lines = raw.decode('utf-8', 'replace').split('\n')
    tail = lines.pop()                          # '' after a final newline, else a torn line
    try:
        head = json.loads(lines[0])
    except (IndexError, ValueError):
        return None
    if not isinstance(head, dict) or head.get('v') != 2 or head.get('build') != build:
        return None
    files, chunks, count = set(), set(), 0
    for line in lines[1:]:
        if line[:1] == 'c':
            chunks.add(line[1:])
        elif line[:1] == 'f':
            try:
                files.add(str(json.loads(line[1:])))
            except ValueError:
                continue
        else:
            continue
        count += 1
    return files, chunks, not tail and count == len(files) + len(chunks)


def _log_text(build: str, files, chunks) -> str:
    return '\n'.join([json.dumps({'v': 2, 'build': build}),
                      *('c' + k for k in sorted(chunks)),
                      *('f' + json.dumps(f) for f in sorted(files)), ''])


def _read_journal(dest: Path, build: str):
    """(files, chunks) an interrupted run of this build got through, from the
    log, else from an older Nexus's depot.json; empty sets for none. A log
    with repeats or a torn end, and an old depot.json, are rewritten as a
    compact log here."""
    got = _read_log(dest, build)
    if got:
        files, chunks, clean = got
        if not clean:
            _compact(dest, build, files, chunks, False)
        return files, chunks
    try:
        j = json.loads((dest / JOURNAL).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set(), set()
    if not (isinstance(j, dict) and j.get('v') == 1 and j.get('build') == build):
        return set(), set()
    files, chunks = set(j.get('files') or ()), set(j.get('chunks') or ())
    _compact(dest, build, files, chunks, True)
    return files, chunks


def _compact(dest: Path, build: str, files, chunks, legacy: bool) -> None:
    try:
        net.write_atomic(dest / LOG, _log_text(build, files, chunks))
    except OSError:
        return                                  # the old journal stays; resuming still works
    if legacy:
        _drop(dest / JOURNAL)


def plan(manifest: Manifest, dest, *, old: Manifest | None = None) -> Plan:
    """What installing `manifest` into `dest` takes; picks up where an
    interrupted run of the same build stopped."""
    dest = Path(dest)
    parts_of = _check(manifest)
    folders = _Folders(dest)
    p = Plan(manifest, dest)
    finished, journal_chunks = _read_journal(dest, manifest.build)
    d = diff(old, manifest) if old else None
    changed = {e.path for e in (*d.added, *d.changed)} if d else set()
    for e in manifest.entries:
        p.paths[e.path] = folders.resolve(parts_of[e.path], e.kind == 'dir')
        if e.kind == 'dir':
            p.dirs.append(e)
        elif e.kind == 'link':
            p.links.append(e)
        elif ((e.path in finished or (d and e.path not in changed))
              and _size(p.paths[e.path]) == e.size):
            p.done.append(e)
        else:
            p.pending.append(e)
            for part in e.parts:
                p.fetch.setdefault(part.chunk, []).append(
                    Use(e.path, part.offset, part.skip, part.size))
            final = p.paths[e.path]
            if e.size and _size(_part_path(final)) == e.size:
                p.resumed.add(e.path)
    if d:
        _reuse(p, old, d)
    for key in journal_chunks:
        uses = p.fetch.get(key)
        if uses and all(u.rel in p.resumed for u in uses):
            p.reused += sum(u.size for u in p.fetch.pop(key))
            p.kept.add(key)
    return p


def _reuse(p: Plan, old: Manifest, d: Diff) -> None:
    """Chunks that already sit whole in a file unchanged in this update are
    read from there; files `old` had and the build dropped are to go."""
    chunks = p.manifest.chunks
    have, kept = {}, {_fold(x.path): x for x in p.done}
    for e in old.entries:
        here = kept.get(_fold(e.path))
        for part in e.parts if here else ():
            c = old.chunks.get(part.chunk)
            if c and (c.md5 or c.sha1) and not part.skip and part.size == c.size:
                have.setdefault((_lc(c.md5 or c.sha1), c.size), (p.paths[here.path], part.offset))
    for key in p.fetch:
        c = chunks[key]
        if (c.md5 or c.sha1) and (_lc(c.md5 or c.sha1), c.size) in have:
            p.copy[key] = have[(_lc(c.md5 or c.sha1), c.size)]
    folders = _Folders(p.dest)
    for e in d.removed:
        p.removed.append(folders.resolve(_parts(safe_join('', e.path).as_posix()),
                                         e.kind == 'dir'))


def _os(p) -> str:
    """`p` as the OS wants it for file calls (long paths on Windows)."""
    return platform.long_path(p)


@dataclass(frozen=True)
class Progress:
    downloaded: int         # bytes fetched so far (compressed)
    download_total: int
    written: int            # bytes of files written so far
    expected: int
    files_done: int
    files_total: int


def _drop(path) -> None:
    try:
        os.unlink(_os(path))
    except FileNotFoundError:
        pass


def _forget(dest: Path) -> None:
    """Delete both journal files, then .nexus if it is empty."""
    for name in (LOG, JOURNAL):
        _drop(dest / name)
    try:
        os.rmdir(_os((dest / LOG).parent))
    except OSError:
        pass


def _hex(path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(_os(path), 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _unpack(chunk: Chunk, wire: bytes) -> bytes:
    """A fetched chunk as data, its checksums checked (DepotError 'hash')."""
    if chunk.cmd5 and hashlib.md5(wire).hexdigest() != _lc(chunk.cmd5):
        raise DepotError(f"chunk {chunk.key}: fetched bytes are wrong", 'hash')
    try:
        data = zlib.decompress(wire) if chunk.codec == 'zlib' else wire
    except zlib.error:
        raise DepotError(f"chunk {chunk.key}: cannot decompress", 'hash') from None
    if len(data) != chunk.size or not _data_ok(chunk, data):
        raise DepotError(f"chunk {chunk.key}: data is wrong", 'hash')
    return data


def _data_ok(chunk: Chunk, data: bytes) -> bool:
    """`data` (uncompressed) matches the chunk's sha1 and md5, where it has them."""
    return ((not chunk.sha1 or hashlib.sha1(data).hexdigest() == _lc(chunk.sha1))
            and (not chunk.md5 or hashlib.md5(data).hexdigest() == _lc(chunk.md5)))


class _Run:
    """One run() of a Plan: workers fetch and write chunks, this thread
    counts them off per file and finishes files."""

    def __init__(self, plan: Plan, fetch, progress, cancel, workers: int, retries: int):
        self.plan, self.fetch, self.progress = plan, fetch, progress
        self.cancel, self.workers, self.retries = cancel, workers, retries
        self.locks = {e.path: threading.Lock() for e in plan.pending}
        self.left = {e.path: 0 for e in plan.pending}
        for key, uses in plan.fetch.items():
            for rel in {u.rel for u in uses}:
                self.left[rel] += 1
        self.entries = {e.path: e for e in plan.pending}
        self.downloaded, self.written = 0, plan.reused
        self.files_done = len(plan.done)
        self.finished = {e.path for e in plan.done}
        self.chunks = set(plan.kept)
        self.saved = time.monotonic()
        self.logged = None              # (files, chunks) the log has; None before the first save

    def part(self, rel: str) -> Path:
        final = self.plan.paths[rel]
        return _part_path(final)

    def report(self) -> None:
        if self.progress:
            p = self.plan
            self.progress(Progress(self.downloaded, p.download, self.written, p.write,
                                   self.files_done, p.files_total))

    def start_files(self) -> None:
        for e in self.plan.pending:
            part = self.part(e.path)
            os.makedirs(_os(part.parent), exist_ok=True)
            if e.path in self.plan.resumed:
                continue
            with open(_os(part), 'wb') as f:
                f.truncate(e.size)

    def write(self, uses: list, data: bytes) -> None:
        for u in uses:
            with self.locks[u.rel]:
                with open(_os(self.part(u.rel)), 'r+b') as f:
                    f.seek(u.offset)
                    f.write(data[u.skip:u.skip + u.size])

    def local(self) -> set:
        """Fill chunks from files that stay as they are; the keys that went
        (a source that fails its checksum is left to fetch)."""
        done = set()
        for key, (src, offset) in self.plan.copy.items():
            if self.cancel and self.cancel():
                raise Cancelled()
            chunk = self.plan.manifest.chunks[key]
            try:
                with open(_os(src), 'rb') as f:
                    f.seek(offset)
                    data = f.read(chunk.size)
                if len(data) != chunk.size or not _data_ok(chunk, data):
                    continue
                self.write(self.plan.fetch[key], data)
            except OSError:
                continue
            done.add(key)
            self.land(key, 0)
        return done

    def work(self, key: str, uses: list) -> int:
        """Fetch chunk `key` (retried), write all its uses; its fetched size."""
        chunk = self.plan.manifest.chunks[key]
        for attempt in range(self.retries + 1):
            if self.cancel and self.cancel():
                raise Cancelled()
            try:
                data = _unpack(chunk, self.fetch(chunk))
                break
            except Cancelled:
                raise
            except Exception as e:
                status = getattr(e, 'status', None)
                if status in _GONE:             # retrying won't change the answer
                    raise DepotError(f"chunk {key}: HTTP {status}", _GONE[status]) from None
                if attempt == self.retries:
                    if isinstance(e, DepotError):
                        raise
                    raise DepotError(f"chunk {key}: {e}", 'fetch') from None
                wait = getattr(e, 'retry_after', None) if status == 429 else None
                time.sleep(min(wait or _BACKOFF * (attempt + 1), 60))
        self.write(uses, data)
        return chunk.csize

    def finish(self, rel: str) -> None:
        """All of a file is written: check it, set its mode, move it in."""
        e, part = self.entries[rel], self.part(rel)
        try:
            ok = os.path.getsize(_os(part)) == e.size
            for algo, want in (('sha256', e.sha256), ('sha1', e.sha1), ('md5', e.md5)):
                ok = ok and (not want or _hex(part, algo) == _lc(want))
        except OSError as err:
            raise DepotError(f"{rel}: {err}", 'disk') from None
        if not ok:
            _drop(part)
            raise DepotError(f"{rel}: does not match its checksum", 'hash')
        if e.exec:
            os.chmod(_os(part), os.stat(_os(part)).st_mode | 0o111)
        platform.replace(_os(part), _os(self.plan.paths[rel]))
        self.files_done += 1
        self.finished.add(rel)
        self.report()

    def land(self, key: str, csize: int) -> None:
        uses = self.plan.fetch[key]
        self.downloaded += csize
        self.written += sum(u.size for u in uses)
        self.chunks.add(key)
        for rel in {u.rel for u in uses}:
            self.left[rel] -= 1
            if not self.left[rel]:
                self.finish(rel)
        self.report()
        self.save()

    def save(self, force: bool = False) -> None:
        """Append what is new to the journal, at most every 2 s unless
        `force`. Parts are never fsynced, so after a power cut a part may
        have holes, which the whole-file hash or verify() catches."""
        if not force and time.monotonic() - self.saved < 2:
            return
        self.saved = time.monotonic()
        build, path = self.plan.manifest.build, self.plan.dest / LOG
        try:
            if self.logged is None:             # first save: start a log, or carry on with ours
                got = _read_log(self.plan.dest, build)
                if got and got[2]:
                    self.logged = (got[0], got[1])
                else:
                    net.write_atomic(path, _log_text(build, self.finished, self.chunks))
                    _drop(self.plan.dest / JOURNAL)
                    self.logged = (set(self.finished), set(self.chunks))
                    return
            files, chunks = self.logged
            new_f, new_c = self.finished - files, self.chunks - chunks
            if new_f or new_c:
                text = ''.join(['c' + k + '\n' for k in sorted(new_c)]
                               + ['f' + json.dumps(f) + '\n' for f in sorted(new_f)])
                with open(_os(path), 'ab') as f:
                    f.write(text.encode('utf-8'))
                files |= new_f
                chunks |= new_c
        except OSError:
            pass            # only resuming suffers

    def forget(self) -> None:
        _forget(self.plan.dest)

    def links(self) -> None:
        for e in self.plan.links:
            path = self.plan.paths[e.path]
            os.makedirs(_os(path.parent), exist_ok=True)
            target = e.target.replace('\\', '/')
            if os.path.islink(_os(path)) or os.path.isfile(_os(path)):
                os.unlink(_os(path))
            elif os.path.isdir(_os(path)):
                raise DepotError(f"{e.path}: a folder is in the way", 'disk')
            try:
                os.symlink(target, _os(path))
            except OSError:         # no symlink privilege: a copy will do
                src = _os(path.parent / target)
                if os.path.isdir(src):
                    shutil.copytree(src, _os(path))
                elif os.path.isfile(src):
                    shutil.copy2(src, _os(path))
                else:
                    raise DepotError(f"{e.path}: its target is missing", 'disk') from None

    def go(self) -> None:
        try:
            self.body()
        except BaseException:
            self.save(True)
            raise
        self.forget()

    def body(self) -> None:
        plan = self.plan
        for e in plan.dirs:
            os.makedirs(_os(plan.paths[e.path]), exist_ok=True)
        self.start_files()
        for rel in [r for r, n in self.left.items() if not n]:
            self.finish(rel)                    # empty files
        flying, error = {}, None
        copied = self.local()
        with ThreadPoolExecutor(self.workers) as pool:
            todo = iter([(k, u) for k, u in plan.fetch.items() if k not in copied])
            while True:
                while error is None and len(flying) < self.workers:
                    if self.cancel and self.cancel():
                        error = Cancelled()
                        break
                    item = next(todo, None)
                    if item is None:
                        break
                    flying[pool.submit(self.work, *item)] = item[0]
                if not flying:
                    break
                for fut in wait(flying, return_when=FIRST_COMPLETED).done:
                    key = flying.pop(fut)
                    try:
                        csize = fut.result()
                        if error is None:
                            self.land(key, csize)
                    except Exception as e:
                        error = error or e
        if error:
            raise error
        self.links()
        self.remove_old()

    def remove_old(self) -> None:
        """Files the new build dropped, then their folders if now empty."""
        for path in self.plan.removed:
            if os.path.islink(_os(path)) or os.path.isfile(_os(path)):
                os.unlink(_os(path))
        for path in sorted(self.plan.removed, key=lambda q: len(q.parts), reverse=True):
            for folder in (path, *path.parents) if os.path.isdir(_os(path)) else path.parents:
                if self.plan.dest not in folder.parents:
                    break
                try:
                    os.rmdir(_os(folder))
                except OSError:
                    break


def run(plan: Plan, fetch, *, progress=None, cancel=None, workers: int = 6,
        retries: int = 3) -> None:
    """Install `plan`. `fetch(chunk) -> bytes` gets the chunk as stored;
    `progress(Progress)` is called here after each chunk and file;
    `cancel()` true stops it (Cancelled). Raises DepotError."""
    _Run(plan, fetch, progress, cancel, workers, retries).go()


def verify(dest, manifest: Manifest, *, progress=None, cancel=None, posix: bool = False) -> list:
    """The entries of `manifest` that are missing or wrong in `dest`: by
    whole-file hash when the entry has one, else by each whole chunk it
    holds, else by size. Reads everything, so it takes a while."""
    dest = Path(dest)
    parts_of = check(manifest, posix)
    folders = _Folders(dest)
    total = sum(e.size for e in manifest.entries)
    files = sum(e.kind == 'file' for e in manifest.entries)
    broken, checked, done = [], 0, 0
    for e in manifest.entries:
        if cancel and cancel():
            raise Cancelled()
        path = folders.resolve(parts_of[e.path], e.kind == 'dir')
        if e.kind == 'dir':
            ok = os.path.isdir(_os(path))
        elif e.kind == 'link':
            ok = os.path.lexists(_os(path))
        else:
            ok = _file_ok(path, e, manifest.chunks)
            checked += e.size
            done += 1
        if not ok:
            broken.append(e)
        if progress and e.kind == 'file':
            progress(Progress(0, 0, checked, total, done, files))
    return broken


def _file_ok(path: Path, e: Entry, chunks: dict) -> bool:
    try:
        if _size(path) != e.size:
            return False
        for algo, want in (('sha256', e.sha256), ('sha1', e.sha1), ('md5', e.md5)):
            if want:
                return _hex(path, algo) == _lc(want)
        with open(_os(path), 'rb') as f:
            for part in e.parts:
                c = chunks.get(part.chunk)
                if c and (c.md5 or c.sha1) and not part.skip and part.size == c.size:
                    f.seek(part.offset)
                    if not _data_ok(c, f.read(c.size)):
                        return False
    except OSError:
        return False
    return True


def remove(dest, manifest: Manifest, posix: bool = False) -> int:
    """Delete what `manifest` installed in `dest` (and any unfinished
    .nexus-part and our journal), then the folders left empty, deepest
    first, never `dest` itself. Other files stay. Returns files deleted."""
    dest = Path(dest)
    parts_of = check(manifest, posix)
    folders = _Folders(dest)
    gone, dirs = 0, {dest / '.nexus'}
    for e in manifest.entries:
        path = folders.resolve(parts_of[e.path], e.kind == 'dir')
        if e.kind == 'dir':
            dirs.add(path)
            continue
        for victim in (path, _part_path(path)):
            if os.path.islink(_os(victim)) or os.path.isfile(_os(victim)):
                os.unlink(_os(victim))
                gone += victim is path
        dirs.update(q for q in path.parents if dest in q.parents)
    _drop(dest / JOURNAL)
    _drop(dest / LOG)
    for folder in sorted(dirs, key=lambda q: len(q.parts), reverse=True):
        try:
            os.rmdir(_os(folder))
        except OSError:
            pass
    return gone


def http_fetcher(url_for, *, timeout: float = 60, pool=None):
    """A `fetch(chunk)` over https: `url_for(chunk)` is the (signed) URL.
    Errors name the host and status only, never the URL. With `pool` (a
    net.Pool) the workers reuse one connection per host."""
    def fetch(chunk: Chunk) -> bytes:
        url = url_for(chunk)
        if pool is not None:
            return pool.get(url, timeout=timeout, secret=True, limit=chunk.csize)
        return net.get(url, timeout=timeout, secret=True, limit=chunk.csize)
    return fetch
