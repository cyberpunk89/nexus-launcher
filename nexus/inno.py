"""Reading an Inno Setup installer's header (FitGirl's setup.exe is always
one) without running it: stdlib only, so the safety check doesn't have to
load the whole CLI."""

import re
import struct
import zlib
from pathlib import Path
from typing import NamedTuple


_INNO_TAG = b'Inno Setup Setup Data ('
_INNO_MAX = 64 << 20                     # a setup header is KBs; never inflate past this
_SCAN_WINDOW = 64 << 20                 # tag and loader table sit near the start; never scan a multi-GB exe end to end
_INNO_VER = re.compile(rb'\((\d+\.\d+\.\d+)\)( \(u\))?')
_LOADER_ID = b'rDlPtS\xCD\xE6\xD7\x7B\x0B\x2A'


class InnoSetup(NamedTuple):
    version: str          # "5.6.2"
    unicode: bool
    header: bytes         # the decompressed setup header


def inno_setup(setup_exe: Path) -> InnoSetup | None:
    """The version, unicode flag and decompressed setup header of an Inno
    installer (its components, [Files] and [Run] entries), or None when it
    isn't one we can read. The header follows the 64-byte "Inno Setup Setup
    Data (x.y.z)" tag: a CRC of the next 5 bytes, the stored size, a
    compressed flag, then 4 KiB chunks each led by their own CRC — LZMA1, 5
    bytes of properties first. Mapped, not read: a single-file installer can
    be gigabytes. Every CRC is checked, so a stray copy of the tag (or a
    format we don't know) reads as None."""
    import lzma
    import mmap
    try:
        with open(setup_exe, 'rb') as fh, \
                mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
            p = data.find(_INNO_TAG, 0, _SCAN_WINDOW)
            while p >= 0:
                out = _inno_block(data, p + 64, lzma)
                m = _INNO_VER.match(data[p + 22:p + 64].split(b'\0')[0])
                if out is not None and m:
                    return InnoSetup(m.group(1).decode(), bool(m.group(2)), out)
                p = data.find(_INNO_TAG, p + 1, _SCAN_WINDOW)
    except (OSError, ValueError, MemoryError):
        pass
    return None


def inno_header(setup_exe: Path) -> bytes | None:
    """Just the setup header of inno_setup()."""
    s = inno_setup(setup_exe)
    return s.header if s else None


def inno_external_data(setup_exe: Path) -> bool | None:
    """Whether the installer keeps its files in separate <name>-N.bin parts
    (GOG's offline installers do), from the setup loader's offset table: the
    12-byte ID, then eight uint32 (Version, TotalSize, OffsetEXE,
    UncompressedSizeEXE, CRCEXE, Offset0, Offset1, TableCRC; checked on a
    real GOG 5.6.2 installer), TableCRC over the 40 bytes before it; Offset1
    is 0 when the data is external. None when the table
    isn't found, is a version we don't know, or fails its CRC: "don't
    know", never a guess."""
    import mmap
    try:
        with open(setup_exe, 'rb') as fh, \
                mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
            p = data.find(_LOADER_ID, 0, _SCAN_WINDOW)
            if p < 0 or p + 12 + 32 > len(data):
                return None
            fields = struct.unpack_from('<8I', data, p + 12)
            if fields[0] != 1 or zlib.crc32(data[p:p + 12 + 28]) != fields[7]:
                return None
            return fields[6] == 0
    except (OSError, ValueError, MemoryError, struct.error):
        return None


def _inno_block(data, p: int, lzma) -> bytes | None:
    try:
        crc, size, compressed = struct.unpack_from('<IIB', data, p)
        if zlib.crc32(data[p + 4:p + 9]) != crc or size > _INNO_MAX:
            return None
        p += 9
        end, raw = p + size, bytearray()
        while p < end:
            ccrc = struct.unpack_from('<I', data, p)[0]
            chunk = data[p + 4:min(p + 4 + 4096, end)]
            if zlib.crc32(chunk) != ccrc:
                return None
            raw += chunk
            p += 4 + 4096
        if not compressed:
            return bytes(raw)
        lclppb, dict_size = raw[0], struct.unpack_from('<I', raw, 1)[0]
        lc, lp, pb = lclppb % 9, lclppb // 9 % 5, lclppb // 45
        dec = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[
            {'id': lzma.FILTER_LZMA1, 'dict_size': dict_size, 'lc': lc, 'lp': lp, 'pb': pb}])
        return dec.decompress(bytes(raw[5:]), max_length=_INNO_MAX)
    except (struct.error, IndexError, lzma.LZMAError, ValueError, MemoryError):
        return None
