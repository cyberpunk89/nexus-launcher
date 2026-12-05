"""Archive engine (w-209): unpack a game from a zip into a folder the way
nexus/depot.py installs one, and hand back a depot.Manifest of what was
written, so `depot.verify` and `depot.remove` work on it unchanged. GOG's
Linux installer is a shell script with a zip appended; the game is in the
zip's data/noarch/. Reads the zip with the standard library (it finds the
zip behind the script), so nothing here runs the script.

Every path goes through depot.safe_join and the manifest through
depot.check before a byte is written: no '..', no rooted path, no link that
leaves the folder, nothing written inside a link."""

import hashlib
import os
import stat
import zipfile
import zlib
from pathlib import Path

from . import depot

PREFIX = 'data/noarch/'
MAX_ENTRIES = 200_000
_BLOCK = 1 << 20
_BAD = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError,
        OSError, ValueError)


def _unix_mode(zi: zipfile.ZipInfo) -> int:
    return (zi.external_attr >> 16) & 0o177777


def _open(path):
    try:
        return zipfile.ZipFile(path)
    except _BAD:
        raise depot.DepotError("the installer isn't an archive Nexus can read", 'manifest') from None


def _members(z: zipfile.ZipFile, prefix: str, max_entries: int) -> list:
    """[(ZipInfo, rel path)] of what lies under `prefix`, rel with no trailing
    slash. Entries outside the prefix are not the game and are skipped."""
    infos = z.infolist()
    if len(infos) > max_entries:
        raise depot.DepotError("the installer holds more files than any real game", 'manifest')
    out = []
    for zi in infos:
        if not zi.filename.startswith(prefix):
            continue
        rel = zi.filename[len(prefix):].rstrip('/')
        if rel:
            out.append((zi, rel))
    return out


def _kind(zi: zipfile.ZipInfo) -> str:
    mode = _unix_mode(zi)
    if zi.is_dir() or stat.S_ISDIR(mode):
        return 'dir'
    return 'link' if stat.S_ISLNK(mode) else 'file'


def measure(path, prefix: str = PREFIX) -> int:
    """Bytes the files under `prefix` take once unpacked."""
    with _open(path) as z:
        return sum(zi.file_size for zi, _ in _members(z, prefix, MAX_ENTRIES)
                   if _kind(zi) == 'file')


def extract_zip(path, root, *, prefix: str = PREFIX, only=None, build: str = '',
                progress=None, cancel=None, max_entries: int = MAX_ENTRIES) -> depot.Manifest:
    """Unpack the files under `prefix` of the zip in `path` into `root`.
    `only` (a set of rel paths) limits it to those files. `progress(done,
    total)` counts bytes of files; `cancel()` true raises depot.Cancelled.
    -> the Manifest of what was written (md5 taken while streaming, exec bits
    kept). depot.DepotError for an unsafe path or link or a damaged archive."""
    root = Path(root)
    wanted = None if only is None else {str(p) for p in only}
    with _open(path) as z:
        members = _members(z, prefix, max_entries)
        plain = [depot.Entry(rel, _kind(zi), size=zi.file_size, md5='0' * 32,
                             target=_link_target(z, zi) if _kind(zi) == 'link' else None)
                 for zi, rel in members]
        depot.check(depot.Manifest(build, tuple(plain)), posix=True)        # before a byte is written
        picked = [(zi, e) for (zi, _), e in zip(members, plain)
                  if wanted is None or e.path in wanted]
        total = sum(e.size for _, e in picked if e.kind == 'file')
        done, out = 0, []
        for zi, e in picked:
            if cancel and cancel():
                raise depot.Cancelled()
            target = depot.safe_join(root, e.path, True)
            if e.kind == 'dir':
                target.mkdir(parents=True, exist_ok=True)
                out.append(e)
            elif e.kind == 'link':
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if os.path.islink(target) or target.is_file():
                        target.unlink()
                    os.symlink(e.target, target)
                except (OSError, ValueError):
                    raise depot.DepotError(f"couldn't make the link {target.name}",
                                           'disk') from None
                out.append(e)
            else:
                md5, size, done = _write(z, zi, target, done, total, progress, cancel)
                out.append(depot.Entry(e.path, 'file', size=size, md5=md5,
                                       exec=bool(_unix_mode(zi) & 0o111)))
    return depot.Manifest(build, tuple(out))


def _link_target(z: zipfile.ZipFile, zi: zipfile.ZipInfo) -> str:
    if zi.file_size > 4096:
        raise depot.DepotError("the installer has a link that makes no sense", 'path')
    try:
        return z.read(zi).decode('utf-8')
    except _BAD:
        raise depot.DepotError("the installer is damaged", 'hash') from None


def _write(z, zi, target: Path, done: int, total: int, progress, cancel) -> tuple:
    """One file, written to its part name and put in place once whole.
    -> (md5, size, bytes done in all)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = depot._part_path(target)
    h, size = hashlib.md5(), 0
    try:
        with z.open(zi) as src, open(part, 'wb') as dst:
            while block := src.read(_BLOCK):
                if cancel and cancel():
                    raise depot.Cancelled()
                size += len(block)
                if size > zi.file_size:
                    raise depot.DepotError("the installer is damaged", 'hash')
                dst.write(block)
                h.update(block)
                done += len(block)
                if progress:
                    progress(done, total)
        if size != zi.file_size:
            raise depot.DepotError("the installer is damaged", 'hash')
        os.chmod(part, 0o755 if _unix_mode(zi) & 0o111 else 0o644)
        if os.path.lexists(target) and not target.is_file():
            target.unlink()
        os.replace(part, target)
    except _BAD as e:
        part.unlink(missing_ok=True)
        kind = 'disk' if isinstance(e, OSError) and not isinstance(e, zipfile.BadZipFile) else 'hash'
        raise depot.DepotError("the installer is damaged" if kind == 'hash'
                               else f"couldn't write {target.name}", kind) from None
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return h.hexdigest(), size, done
