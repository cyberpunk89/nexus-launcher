"""Synthetic installers for tests/test_installers.py: just enough bytes for
nexus.installers to recognise them. Nothing is committed as a binary and
nothing is read from the machine; every builder returns bytes (or writes
them into a folder the test owns)."""

import lzma
import struct
import zlib
from pathlib import Path

LOADER_ID = b'rDlPtS\xCD\xE6\xD7\x7B\x0B\x2A'

# Header payloads the facts tests look for (UTF-16, like Unicode Inno builds).
GOG_HEADER = ('goggame-1207658747.info\0SOFTWARE\\GOG.com\\Games\\1207658747\0'
              '{app}\\__redist\\ISI\\scriptInterpreter.exe\0'
              '{app}\\__redist\\vc_redist.x64.exe\0English\0German\0').encode('utf-16-le')
ISDONE_HEADER = ('{tmp}\\ISDone.dll\0{app}\\data.bin\0English\0').encode('utf-16-le')


def loader_table(external, table_version=1) -> bytes:
    """The setup loader's offset table: the 12-byte ID, eight packed uint32
    (Version, TotalSize, OffsetEXE, UncompressedSizeEXE, CRCEXE, Offset0,
    Offset1, TableCRC), as in a real GOG 5.6.2 installer. Offset1 == 0 means
    the data lives in separate -N.bin files."""
    fields = [table_version, 5000, 100, 300, 0, 400, 0 if external else 9000]
    body = LOADER_ID + struct.pack('<7I', *fields)
    return body + struct.pack('<I', zlib.crc32(body))


def inno_blob(payload: bytes, compressed: bool = True, version: str = '6.2.2',
              unicode: bool = True, prefix: bytes = b'MZ' + b'\0' * 500) -> bytes:
    """The Inno setup-0 block: the 64-byte tag, a CRC'd block header, then
    4 KiB chunks each led by their CRC (LZMA1 raw with 5 property bytes)."""
    if compressed:
        lc, lp, pb, dsz = 3, 0, 2, 1 << 16
        body = bytes([(pb * 5 + lp) * 9 + lc]) + struct.pack('<I', dsz) + lzma.compress(
            payload, format=lzma.FORMAT_RAW, filters=[
                {'id': lzma.FILTER_LZMA1, 'dict_size': dsz, 'lc': lc, 'lp': lp, 'pb': pb}])
    else:
        body = payload
    chunks = b''.join(struct.pack('<I', zlib.crc32(body[i:i + 4096])) + body[i:i + 4096]
                      for i in range(0, len(body), 4096))
    head = struct.pack('<IB', len(chunks), int(compressed))
    tag = (f'Inno Setup Setup Data ({version})' + (' (u)' if unicode else '')
           ).encode().ljust(64, b'\0')
    return prefix + tag + struct.pack('<I', zlib.crc32(head)) + head + chunks


def inno_exe(version: str = '6.2.2', header: bytes = ISDONE_HEADER, external=True,
             table_version: int = 1, unicode: bool = True) -> bytes:
    """An Inno installer: MZ, the loader table (external True/False says
    where its data lives; None leaves the table out), the setup block."""
    prefix = b'MZ' + b'\0' * 62
    if external is not None:
        prefix += loader_table(external, table_version)
    return inno_blob(header + b'x' * 5000, True, version, unicode, prefix + b'\0' * 64)


def nsis_exe() -> bytes:
    return b'MZ' + b'\0' * 1000 + b'\xEF\xBE\xAD\xDENullsoftInst' + b'\0' * 64


def msi_file() -> bytes:
    return b'\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1' + b'\0' * 512


def plain_exe() -> bytes:
    return b'MZ' + b'\0' * 200


def galaxy_stub() -> bytes:
    return b'MZ' + 'GOG Galaxy - Game Installer.exe'.encode('utf-16-le')


def write(folder, name: str, data: bytes) -> Path:
    p = Path(folder) / name
    p.write_bytes(data)
    return p
