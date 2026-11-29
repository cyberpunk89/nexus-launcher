"""What a drop or a paste holds, for the Install page.

Pure (no Qt): `classify` sorts the URLs and text of a drop or of the
clipboard into the kinds Nexus can use; `from_mime` reads them off a
QMimeData-like object. Browsers send a dragged magnet as a non-local URL
and as text, file managers send local file URLs (and, when pasting, often
plain paths), so both are read.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

KINDS = ('folder', 'torrent', 'magnet', 'exe', 'installer')
LINKS = ('torrent', 'magnet')            # go to the torrent client
_SETUP = re.compile(r'^(setup|install)|installer', re.I)


def _local(s: str) -> str | None:
    """A local path from a path or a file:// URL, else None."""
    if s.lower().startswith('file:'):
        u = urlparse(s)
        if u.netloc not in ('', 'localhost'):
            return None
        return url2pathname(u.path)             # 'C:\\Games' on Windows, unquoted
    if '://' in s or s.lower().startswith('magnet:'):
        return None
    return s


def _kind(s: str) -> tuple[str, str] | None:
    s = s.strip().strip('"\'')
    if not s:
        return None
    if s.lower().startswith('magnet:?'):
        return ('magnet', s)
    p = _local(s)
    if not p:
        return None
    path = Path(p).expanduser()
    try:
        if path.is_dir():
            return ('folder', str(path))
        if not path.is_file():
            return None
    except OSError:
        return None
    ext = path.suffix.lower()
    if ext == '.torrent':
        return ('torrent', str(path))
    if ext == '.msi' or (ext == '.exe' and _SETUP.search(path.stem)):
        return ('installer', str(path))
    if ext == '.exe':
        return ('exe', str(path))
    return None


def classify(urls: list[str], text: str = '') -> list[tuple[str, str]]:
    """[('folder'|'torrent'|'magnet'|'exe'|'installer', value)] from a drop
    or the clipboard: local dirs, *.torrent files, magnet:? links, .exe and
    .msi files (an .exe named setup*/install*/*installer* is an installer).
    URLs first, then one item per text line; repeats and anything else are
    left out."""
    out, seen = [], set()
    for s in list(urls or []) + (text or '').splitlines():
        got = _kind(s)
        if got and got[1] not in seen:
            seen.add(got[1])
            out.append(got)
    return out


def from_mime(md) -> list[tuple[str, str]]:
    """classify() over a QMimeData: its URLs (local ones as paths) and text."""
    if md is None:
        return []
    urls = [u.toLocalFile() if u.isLocalFile() else u.toString()
            for u in (md.urls() if md.hasUrls() else [])]
    return classify(urls, md.text() if md.hasText() else '')
