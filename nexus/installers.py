"""What an installer is, and whether it is all there, read from its bytes
without running it. One pure entry, identify(path): stdlib only and no
platform checks, so the Linux and Windows editions share it. Format details
(Inno's header, the loader's offset table) stay in nexus.inno."""

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .inno import inno_external_data, inno_setup

_NSIS_MAGIC = b'\xEF\xBE\xAD\xDENullsoftInst'
_NSIS_SCAN = 8 << 20
_OLE_MAGIC = b'\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1'
_GALAXY_MARK = 'GOG Galaxy - Game Installer'.encode('utf-16-le')
_GOG_ID = re.compile(r'goggame-(\d+)|GOG\.com\\Games\\(\d+)', re.I)
# Best effort: the Inno language names a header is likely to carry.
_LANGUAGES = ('English', 'French', 'German', 'Spanish', 'Italian', 'Portuguese', 'Russian',
              'Polish', 'Czech', 'Dutch', 'Turkish', 'Japanese', 'Korean', 'Chinese',
              'Hungarian', 'Danish', 'Norwegian', 'Finnish', 'Greek', 'Ukrainian')
# \_Redist\, \_CommonRedist\ and GOG's \__redist\ (never its ISI\ interpreter).
_REDIST_RE = re.compile(
    r'\\_{1,2}(?:Common)?Redist\\(?:(?!ISI\\)[^\\]{1,60}\\)?([A-Za-z0-9._+-]{1,80}?\.exe)', re.I)


@dataclass(frozen=True)
class InstallerInfo:
    kind: str                       # inno | nsis | msi | galaxy_stub | exe | folder
    inno_version: str | None = None
    unicode: bool = False
    gog_id: str | None = None
    custom_unpacker: bool = False
    external_data: bool | None = None
    parts: tuple[str, ...] = ()
    missing_parts: tuple[str, ...] | None = ()    # None: can't tell
    languages: tuple[str, ...] = ()
    redists: tuple[str, ...] = ()
    isi: bool = False               # the header runs GOG's install script interpreter

    def as_json(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}


def is_gog_galaxy_stub(path: Path) -> bool:
    """GOG's GOG_Galaxy_<Name>.exe: a small downloader that installs the game
    through GOG Galaxy, not the game itself (its version info names it
    "GOG Galaxy - Game Installer")."""
    if path.name.lower().startswith('gog_galaxy_'):
        return True
    try:
        if path.stat().st_size > 16 << 20:   # stubs are ~500 KB; real setups are big
            return False
        with open(path, 'rb') as f:
            return _GALAXY_MARK in f.read()
    except OSError:
        return False


def _texts(header: bytes) -> list[str]:
    """The header as text the way Inno stores it (UTF-16, either byte
    alignment) and as latin-1 for ANSI builds."""
    return [header.decode('utf-16-le', 'ignore'), header[1:].decode('utf-16-le', 'ignore'),
            header.decode('latin-1')]


def redist_names(header: bytes) -> set[str]:
    """Lower-cased names of the .exe files an installer header runs from its
    redist folder."""
    return {m.lower() for text in _texts(header) for m in _REDIST_RE.findall(text)}


def _head(path: Path, n: int) -> bytes:
    try:
        with open(path, 'rb') as f:
            return f.read(n)
    except OSError:
        return b''


def _is_nsis(path: Path) -> bool:
    return _NSIS_MAGIC in _head(path, _NSIS_SCAN)


def _bin_parts(path: Path) -> dict[int, str]:
    """The <stem>-N.bin files beside the installer, by N (names case-blind)."""
    pat = re.compile(re.escape(path.stem) + r'-(\d+)\.bin$', re.I)
    try:
        names = os.listdir(path.parent)
    except OSError:
        return {}
    return {int(m.group(1)): n for n in names if (m := pat.match(n))}


def _inno(path: Path) -> InstallerInfo | None:
    setup = inno_setup(path)
    if setup is None:
        return None
    texts = _texts(setup.header)
    gog = next((m.group(1) or m.group(2) for t in texts if (m := _GOG_ID.search(t))), None)
    lower = ' '.join(texts).lower()
    external = inno_external_data(path)
    found = _bin_parts(path)
    if external:
        stem = path.stem
        top = max(found, default=1)
        missing = tuple(f'{stem}-{n}.bin' for n in range(1, top + 1) if n not in found)
    else:
        missing = () if external is False else None
    return InstallerInfo(
        kind='inno', inno_version=setup.version, unicode=setup.unicode, gog_id=gog,
        custom_unpacker='isdone.dll' in lower or 'unarc.dll' in lower,
        external_data=external,
        parts=tuple(found[n] for n in sorted(found)) if external else (),
        missing_parts=missing,
        languages=tuple(x for x in _LANGUAGES if any(x in t for t in texts)),
        redists=tuple(sorted(redist_names(setup.header))),
        isi='scriptinterpreter.exe' in lower)


def identify(path: Path) -> InstallerInfo:
    """What `path` is: an installer's kind and, for Inno, its facts and the
    parts it needs beside it. Reads bytes, never runs anything; whatever
    can't be read gives the plainest answer ('exe')."""
    path = Path(path)
    if path.is_dir():
        return InstallerInfo('folder')
    if is_gog_galaxy_stub(path):
        return InstallerInfo('galaxy_stub')
    if _head(path, 8) == _OLE_MAGIC:
        return InstallerInfo('msi')
    if _is_nsis(path):
        return InstallerInfo('nsis')
    return _inno(path) or InstallerInfo('exe')


INNO_SILENT = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
# Silent runs we can't vouch for: when one leaves no game behind, the caller
# runs the installer again with its window.
UNVERIFIED_SILENT = ('nsis', 'msi')


def silent_args(info: InstallerInfo, target: str) -> list[str] | None:
    """The switches that install `info` without a window into `target` (a
    path as the installer sees it, e.g. C:\\Games\\x), or None when it has
    to be run with its window. An MSI's go after msiexec's `/i <file>`. NSIS
    wants /D= last and unquoted, so a folder with a space in it gets the
    window instead."""
    if info.kind == 'inno':
        return [*INNO_SILENT, f'/DIR={target}']
    if info.kind == 'nsis' and not any(c.isspace() for c in target):
        return ['/S', f'/D={target}']
    if info.kind == 'msi':
        return ['/qn', f'TARGETDIR={target}']
    return None
