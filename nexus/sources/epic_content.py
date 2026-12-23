"""Epic's content system (w-230): the build manifest of an Epic game turned
into a depot.Manifest for the store-neutral engine (nexus/depot.py), plus
the chunk decoder and the CDN fetcher. Written from the published format
facts in the vault (Exploration - Epic Games install flow), not from any
other client's code.

Secrets: the bearer token goes only in a header to Epic's API hosts. A
manifest URL carries a per-CDN token query, and decryption keys arrive in
the build record: both live in memory only, are requested with net's
`secret=True`, and never reach a log, an exception or argv. Every error
raised here is an EpicError raised `from None`, with no address, query or
key in its text."""

import base64
import hashlib
import json
import logging
import re
import struct
import threading
import time
import tomllib
import zlib
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

from .. import crypto, depot, net, paths

log = logging.getLogger(__name__)

MANIFEST_MAGIC = 0x44BEC00C
CHUNK_MAGIC = 0xB1FE3AA2
MAX_VERSION = 22                # newest manifest version this reads
BODY_MAX = 512 << 20            # bytes a manifest body may inflate to
_HEAD = 41                      # manifest header bytes (more from version 22 / encrypted)
_PLAIN_KEY = 'plain'
CHUNK_WINDOW = 1 << 20         # bytes in a decoded chunk of a JSON manifest
API = 'https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/public'
MANIFEST_MAX = 64 << 20         # bytes a downloaded manifest may be
RETRY_STATUS = (403, 404)       # these, and any 5xx or no connection: try the next CDN
_ID = re.compile(r'[A-Za-z0-9_.-]{1,64}')

FORMAT = "Epic changed its format"


class EpicError(Exception):
    """kind: 'format' (Epic changed it), 'manifest' (unreadable), 'hash',
    'preload' (key not released yet), 'unsupported' (no AES-GCM), 'path',
    'network', 'auth', 'missing', 'input'."""

    def __init__(self, message: str, kind: str = 'manifest'):
        super().__init__(message)
        self.kind = kind
        self.status = None      # the HTTP status, for depot.run's final/retry reading


@dataclass(frozen=True)
class EChunk:
    key: str                    # the GUID as four 8-digit hex words
    hash: int                   # the rolling hash (part of the chunk's file name)
    sha1: str
    group: int
    window: int                 # bytes once decoded
    size: int                   # bytes to download
    secret: str = ''            # hex GUID of the key for an encrypted chunk
    tag: bytes = b''


@dataclass(frozen=True)
class EFile:
    name: str
    sha1: str
    parts: tuple                # (chunk key, offset in the chunk, size)
    exec: bool = False
    link: str = ''
    tags: tuple = ()
    md5: str | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class Manifest:
    version: int
    app_name: str
    build_version: str
    launch_exe: str
    launch_command: str
    prereq_ids: tuple
    prereq_name: str
    prereq_path: str
    prereq_args: str
    chunks: dict
    files: tuple
    custom: dict = field(default_factory=dict)
    uninstall: tuple = ('', '')


def _bad() -> EpicError:
    return EpicError("Epic's file list wasn't readable", 'manifest')


class _R:
    """A bounds-checked little-endian reader; any overrun raises ValueError."""

    def __init__(self, data: bytes, pos: int = 0):
        self.d, self.p = data, pos

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.d):
            raise ValueError('short')
        out = self.d[self.p:self.p + n]
        self.p += n
        return out

    def u8(self):
        return self.take(1)[0]

    def u32(self):
        return struct.unpack('<I', self.take(4))[0]

    def count(self, each: int = 1) -> int:
        n = self.u32()
        if n * each > len(self.d) - self.p:
            raise ValueError('count')
        return n

    def string(self) -> str:
        n = struct.unpack('<i', self.take(4))[0]
        if n == 0:
            return ''
        if n > 0:
            return self.take(n).rstrip(b'\0').decode('utf-8')
        return self.take(-n * 2).decode('utf-16-le').rstrip('\0')

    def block(self):
        """A section: (reader over its bytes, data version); skips to its end."""
        start = self.p
        size = self.u32()
        if size < 5 or start + size > len(self.d):
            raise ValueError('block')
        self.p = start + size
        r = _R(self.d[:start + size], start + 4)
        return r, r.u8()


def _guid(raw: bytes) -> str:
    return ''.join('%08X' % w for w in struct.unpack('<4I', raw))


def _key_of(secrets, guid_hex: str) -> bytes | None:
    """The AES key (bytes) for a secret GUID from the build record's map."""
    want = guid_hex.replace('-', '').lower()
    for k, v in (secrets or {}).items():
        if str(k).replace('-', '').lower() == want:
            try:
                return bytes.fromhex(str(v))
            except ValueError:
                return None
    return None


def _need_key(secrets, guid_hex: str, plain: bool = False) -> bytes:
    """The key or an EpicError: no AES-GCM here ('unsupported'), or Epic
    hasn't released the key yet ('preload')."""
    if not crypto.available():
        raise EpicError("This Epic build is encrypted, which this system can't read yet",
                        'unsupported')
    key = _key_of(secrets, guid_hex)
    if key is None:
        raise EpicError("This build is a preload: Epic hasn't released its key yet", 'preload')
    return key


def _read_meta(r: _R, dv: int) -> dict:
    r.u32()                         # feature level
    r.u8()                          # is-file-data
    r.u32()                         # app id
    out = {'app_name': r.string(), 'build_version': r.string(), 'launch_exe': r.string(),
           'launch_command': r.string()}
    out['prereq_ids'] = tuple(r.string() for _ in range(r.count(4)))
    out['prereq_name'], out['prereq_path'], out['prereq_args'] = r.string(), r.string(), r.string()
    if dv >= 1:
        r.string()                  # build id
    out['uninstall'] = (r.string(), r.string()) if dv >= 2 else ('', '')
    return out


def _read_chunks(r: _R, dv: int) -> dict:
    n = r.count(16 + 8 + 20 + 1 + 4 + 8)
    guids = [_guid(r.take(16)) for _ in range(n)]
    hashes = [struct.unpack('<Q', r.take(8))[0] for _ in range(n)]
    shas = [r.take(20).hex() for _ in range(n)]
    groups = [r.u8() for _ in range(n)]
    windows = [r.u32() for _ in range(n)]
    sizes = [struct.unpack('<q', r.take(8))[0] for _ in range(n)]
    secrets, tags = [''] * n, [b''] * n
    if dv >= 1:
        raw = [r.take(16) for _ in range(n)]
        secrets = ['' if not any(g) else g.hex() for g in raw]
        for _ in range(n):
            r.u32()                 # compressed window size
        tags = [r.take(16) for _ in range(n)]
    return {g: EChunk(g, hashes[i], shas[i], groups[i], windows[i], sizes[i], secrets[i], tags[i])
            for i, g in enumerate(guids)}


def _read_files(r: _R, dv: int) -> tuple:
    n = r.count(4 + 4 + 20 + 1 + 4 + 4)
    names = [r.string() for _ in range(n)]
    links = [r.string() for _ in range(n)]
    shas = [r.take(20).hex() for _ in range(n)]
    flags = [r.u8() for _ in range(n)]
    tags = [tuple(r.string() for _ in range(r.count(4))) for _ in range(n)]
    parts = []
    for _ in range(n):
        ps = []
        for _ in range(r.count(28)):
            size = r.u32()
            body = r.take(size - 4) if size >= 28 else r.take(0)
            if size < 28:
                raise ValueError('part')
            ps.append((_guid(body[:16]), *struct.unpack('<II', body[16:24])))
        parts.append(tuple(ps))
    md5s, sha256s = [None] * n, [None] * n
    if dv >= 1:
        for i in range(n):
            if r.u32():
                md5s[i] = r.take(16).hex()
        for _ in range(n):
            r.string()              # mime type
    if dv >= 2:
        for i in range(n):
            raw = r.take(32)
            sha256s[i] = raw.hex() if any(raw) else None
    return tuple(EFile(names[i], shas[i], parts[i], bool(flags[i] & 4), links[i], tags[i],
                       md5s[i], sha256s[i]) for i in range(n))


def _read_custom(r: _R) -> dict:
    n = r.count(8)
    keys = [r.string() for _ in range(n)]
    return {k: r.string() for k in keys}


def _binary(data: bytes, secrets) -> Manifest:
    magic, size, usize, csize = struct.unpack('<IIII', data[:16])
    sha = data[16:36]
    stored, version = struct.unpack('<BI', data[36:41])
    if magic != MANIFEST_MAGIC or size < _HEAD or size > len(data):
        raise EpicError("That isn't an Epic file list", 'manifest')
    if version > MAX_VERSION:
        raise EpicError(FORMAT, 'format')
    body = data[size:]
    if len(body) != csize or usize > BODY_MAX:
        raise _bad()
    if stored & 2:
        extra = data[_HEAD:size]
        if len(extra) < 28:
            raise _bad()
        key = _need_key(secrets, extra[:16].hex())
        try:
            body = crypto.aes_gcm_decrypt(key, extra[16:28], body[:-16], body[-16:])
        except crypto.CryptoError:
            raise EpicError("Epic's file list couldn't be decrypted", 'hash') from None
    if stored & 1:
        z = zlib.decompressobj()
        try:
            body = z.decompress(body, usize + 1)
        except zlib.error:
            raise _bad() from None
    if len(body) != usize:
        raise _bad()
    if hashlib.sha1(body).digest() != sha:
        raise EpicError("Epic's file list failed its checksum", 'hash')
    r = _R(body)
    r1, dv1 = r.block()
    meta = _read_meta(r1, dv1)
    r2, dv2 = r.block()
    chunks = _read_chunks(r2, dv2)
    r3, dv3 = r.block()
    files = _read_files(r3, dv3)
    custom = _read_custom(r.block()[0]) if r.p < len(body) else {}
    return Manifest(version, chunks=chunks, files=files, custom=custom, **meta)


def _num(blob, width: int) -> int:
    """JSON manifests write a number as 3 decimal digits per byte, little-endian."""
    text = str(blob)
    if len(text) != 3 * width or not text.isdigit():
        return int(text) if text.isdigit() else _fail_value()
    return int.from_bytes(bytes(int(text[i:i + 3]) for i in range(0, len(text), 3)), 'little')


def _fail_value():
    raise ValueError('number')


def _blob(blob) -> bytes:
    text = str(blob)
    if len(text) % 3 or not text.isdigit():
        raise ValueError('blob')
    return bytes(int(text[i:i + 3]) for i in range(0, len(text), 3))


def _sha(text) -> str:
    """A chunk's SHA-1 as the JSON form has it: plain hex."""
    if not re.fullmatch(r'[0-9A-Fa-f]{40}', str(text)):
        raise ValueError('sha')
    return str(text).lower()


def _json(data: bytes) -> Manifest:
    """The older JSON form. It gives a chunk's download size only: decoded,
    its chunks are all CHUNK_WINDOW bytes."""
    doc = json.loads(data.decode('utf-8-sig'))
    version = _num(doc.get('ManifestFileVersion', '000'), 4)
    if version > MAX_VERSION:
        raise EpicError(FORMAT, 'format')
    chunks = {}
    for g, size in doc['ChunkFilesizeList'].items():
        g = g.upper()
        n = _num(size, 8)
        chunks[g] = EChunk(g, _num(doc['ChunkHashList'][g], 8) if g in doc['ChunkHashList']
                           else 0, _sha(doc['ChunkShaList'][g]),
                           int(doc['DataGroupList'][g]), CHUNK_WINDOW, n)
    files = []
    for f in doc['FileManifestList']:
        parts = tuple((p['Guid'].upper(), _num(p['Offset'], 4), _num(p['Size'], 4))
                      for p in f['FileChunkParts'])
        files.append(EFile(f['Filename'], _blob(f['FileHash']).hex(), parts,
                           bool(f.get('bIsUnixExecutable') or f.get('bIsExecutable')), f.get('SymlinkTarget', '') or ''))
    return Manifest(version, str(doc['AppNameString']), str(doc['BuildVersionString']),
                    str(doc['LaunchExeString']), str(doc.get('LaunchCommand', '')),
                    tuple(map(str, doc.get('PrereqIds', ()))), str(doc.get('PrereqName', '')),
                    str(doc.get('PrereqPath', '')), str(doc.get('PrereqArgs', '')),
                    chunks, tuple(files),
                    {str(k): str(v) for k, v in (doc.get('CustomFields') or {}).items()})


def load(data: bytes, secrets=None) -> Manifest:
    """A manifest (binary, or the older JSON form) as an epic Manifest.
    `secrets` is the build record's {secret GUID: hex key} map. EpicError for
    anything else; versions above 22 say "Epic changed its format"."""
    try:
        if data[:1] in (b'{', b'\xef'):
            return _json(data)
        if len(data) < _HEAD:
            raise ValueError('short')
        return _binary(data, secrets)
    except EpicError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, struct.error,
            UnicodeError, RecursionError, MemoryError, OverflowError):
        raise _bad() from None


def to_depot(m: Manifest) -> depot.Manifest:
    """`m` for the store-neutral engine. A chunk's key is its GUID as hex;
    `size` is its decoded window, `csize` what Epic sends, `codec` 'none'
    (fetch() has already undone the header, AES-GCM and zlib) and `sha1` the
    check of the decoded bytes. A file part starts `skip` bytes into its
    chunk, and sits at the next free offset of the file."""
    chunks = {k: depot.Chunk(k, c.window, c.size, codec='none', sha1=c.sha1)
              for k, c in m.chunks.items()}
    entries = []
    for f in m.files:
        try:
            depot.safe_join('.', f.name)
        except depot.DepotError:
            raise EpicError("Epic's file list has an unsafe file name", 'path') from None
        if f.link:
            entries.append(depot.Entry(f.name, 'link', target=f.link, exec=f.exec))
            continue
        parts, at = [], 0
        for key, off, size in f.parts:
            if key not in chunks or off + size > chunks[key].size:
                raise EpicError("Epic's file list points at a missing chunk", 'manifest')
            parts.append(depot.Part(key, at, size, off))
            at += size
        entries.append(depot.Entry(f.name, 'file', tuple(parts), at, f.md5, f.sha256, f.exec,
                                   None, f.sha1))
    return depot.Manifest(m.build_version, tuple(entries), chunks)


def launch_exe(m, game_root=None):
    """The game's exe, relative to its folder, with forward slashes (`m` a
    Manifest). With a Resolved and `game_root` (the store-neutral install's
    call): that program under game_root as a Path, None when it isn't there."""
    if game_root is not None:
        return _launch_path(m, game_root)
    return m.launch_exe.replace('\\', '/').lstrip('/')      # a few start with a slash


def launch_command(m: Manifest) -> str:
    """The arguments the manifest puts after the exe."""
    return m.launch_command


def prereq(m: Manifest) -> 'dict | None':
    """The redistributable installer the game asks for ({ids, name, path,
    args}), or None."""
    if not m.prereq_path:
        return None
    return {'ids': m.prereq_ids, 'name': m.prereq_name, 'path': m.prereq_path.replace('\\', '/').lstrip('/'),
            'args': m.prereq_args}


def _words_bytes(key: str) -> bytes:
    return b''.join(struct.pack('<I', int(key[i:i + 8], 16)) for i in range(0, 32, 8))


def chunk_path(c: EChunk, version: int) -> str:
    """Where a chunk lives below the manifest's folder: ChunksV3 up to
    manifest version 14, ChunksV4 from 15 (ChunksV2 before 6), ChunksV5 from
    22, which adds a level named after the key's GUID ('plain' when the chunk
    isn't encrypted) and a base64url file name."""
    group = '%02d' % c.group
    if version >= 22:
        raw = struct.pack('<Q', c.hash) + _words_bytes(c.key)
        name = base64.urlsafe_b64encode(raw).rstrip(b'=').decode()
        return f"ChunksV5/{group}/{c.secret or _PLAIN_KEY}/{name}.chunk"
    folder = 'ChunksV4' if version >= 15 else 'ChunksV3' if version >= 6 else 'ChunksV2'
    return f"{folder}/{group}/{c.hash:016X}_{c.key}.chunk"


def decode(raw: bytes, c: EChunk, secrets=None) -> bytes:
    """A fetched chunk file as its data: header, then AES-GCM (an encrypted
    chunk), then zlib, each checked. The data's SHA-1 must match the chunk's
    header and the manifest. EpicError, kind 'hash', 'manifest',
    'preload' or 'unsupported'."""
    try:
        magic, hv, hsize, csize = struct.unpack('<IIII', raw[:16])
        guid = raw[16:32]
        stored = raw[40]
        pos = 41
        sha = b''
        if hv >= 2:
            sha, pos = raw[pos:pos + 20], pos + 21
        usize = struct.unpack('<I', raw[pos:pos + 4])[0] if hv >= 3 else c.window
        secret, tag = (raw[hsize - 32:hsize - 16], raw[hsize - 16:hsize]) if hv >= 4 \
            else (b'', b'')
        if (magic != CHUNK_MAGIC or hv not in (2, 3, 4) or hsize != {2: 62, 3: 66, 4: 98}[hv]
                or len(raw) != hsize + csize or len(sha) != 20 or usize > BODY_MAX):
            raise ValueError('header')
    except (ValueError, struct.error, IndexError):
        raise EpicError("A downloaded Epic chunk wasn't readable", 'manifest') from None
    if _guid(guid) != c.key:
        raise EpicError("A downloaded Epic chunk is not the one asked for", 'hash')
    body = raw[hsize:]
    if stored & 2:
        key = _need_key(secrets, secret.hex())
        try:
            body = crypto.aes_gcm_decrypt(key, sha[:12], body, tag)
        except crypto.CryptoError:
            raise EpicError("A downloaded Epic chunk failed its check", 'hash') from None
    if stored & 1:
        try:
            body = zlib.decompressobj().decompress(body, usize + 1)
        except zlib.error:
            raise EpicError("A downloaded Epic chunk couldn't be unpacked", 'hash') from None
    digest = hashlib.sha1(body).hexdigest()
    if len(body) != usize or digest != sha.hex() or (c.sha1 and digest != c.sha1.lower()):
        raise EpicError("A downloaded Epic chunk failed its check", 'hash')
    return body


# --- the build record and the CDNs ------------------------------------------

ERROR = EpicError               # what the store-neutral CLI (storeinstall.py) catches


@dataclass(frozen=True)
class Build:
    """Epic's record of one build. `urls` (manifest addresses with their
    per-CDN token query) and `secrets` (key GUID -> hex key) are credentials:
    they stay out of repr()."""
    app: str
    build_version: str
    hash: str
    preloaded: bool = False
    label: str = ''
    urls: tuple = field(default=(), repr=False)
    secrets: dict = field(default_factory=dict, repr=False)


def _id(value, what: str) -> str:
    text = str(value or '')
    if not _ID.fullmatch(text) or text in ('.', '..'):
        raise EpicError(f"That isn't an Epic {what}", 'input')
    return text


def _net_error(what: str, e: net.NetError) -> EpicError:
    """`e` as an EpicError that names the status only (net's text can carry
    an address)."""
    code = getattr(e, 'status', None)
    kind = 'auth' if code == 401 else 'missing' if code in (403, 404) else 'network'
    err = EpicError(f"{what} failed" + (f" (HTTP {code})" if code else " (no connection)"), kind)
    err.status = code
    return err


def manifest_info(namespace, item, app, token, *, label: str = 'Live',
                  platform: str = 'Windows', get=None) -> Build:
    """Epic's build record for `app` (assets/v2): its build version, manifest
    hash, CDN addresses and decryption keys. `token` goes in a header to
    Epic's API only. `get` is a seam shaped like net.get."""
    get = get or net.get
    url = (f"{API}/assets/v2/platform/{_id(platform, 'platform')}/namespace/"
           f"{_id(namespace, 'namespace')}/catalogItem/{_id(item, 'item id')}/app/"
           f"{_id(app, 'app name')}/label/{_id(label, 'label')}")
    try:
        raw = get(url, timeout=30, headers={'Authorization': f'Bearer {token}'},
                  limit=8 << 20, secret=True)
    except net.NetError as e:
        raise _net_error("Epic's build list", e) from None
    try:
        els = json.loads(raw).get('elements')
        if not isinstance(els, list) or not els:
            raise EpicError("Epic has no build of that game", 'missing')
        if len(els) != 1:
            raise EpicError(FORMAT, 'format')
        el = els[0]
        urls = []
        for man in el['manifests']:
            query = urlencode([(q['name'], q['value']) for q in man.get('queryParams') or ()])
            urls.append(str(man['uri']) + ('?' + query if query else ''))
        secrets = {str(k): str(v) for k, v in (el.get('secrets') or {}).items()}
        return Build(str(el['appName']), str(el['buildVersion']), str(el['hash']).lower(),
                     bool(el.get('isPreloaded')), str(el.get('labelName') or ''),
                     tuple(urls), secrets)
    except EpicError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        raise EpicError("Epic's build list wasn't what Epic sends", 'manifest') from None


def _prefer() -> str:
    """The `[epic] cdn` host from config.toml ('' without one)."""
    try:
        data = tomllib.loads(paths.CONFIG_PATH.read_text(encoding='utf-8-sig'))
        return str((data.get('epic') or {}).get('cdn') or '').strip().lower()
    except (OSError, ValueError, AttributeError):
        return ''


def cdn_order(urls, prefer: 'str | None' = None) -> list:
    """The https addresses in `urls`, the `[epic] cdn` host (or `prefer`)
    first, the rest in Epic's order. Anything not https is dropped."""
    want = (_prefer() if prefer is None else str(prefer or '')).lower()
    good = []
    for u in urls:
        try:
            if str(u).startswith('https://') and urlsplit(str(u)).hostname:
                good.append(str(u))
        except ValueError:
            continue
    return ([u for u in good if urlsplit(u).hostname.lower() == want]
            + [u for u in good if urlsplit(u).hostname.lower() != want]) if want else good


def _base(url: str) -> str:
    """The folder a manifest URL lives in, without its file name or query
    (chunks need no CDN token)."""
    u = urlsplit(url)
    return f"https://{u.netloc}{u.path.rsplit('/', 1)[0]}"


def _retry(e: net.NetError) -> bool:
    code = getattr(e, 'status', None)
    return code is None or code in RETRY_STATUS or code >= 500


def fetch_manifest(build: Build, *, prefer: 'str | None' = None, pool=None, get=None):
    """(Manifest, bases): the build's manifest from the first CDN that serves
    it (the next one on 403, 404, 5xx or no connection), checked against
    Epic's hash, and the CDN folders in the order to fetch chunks from."""
    urls = cdn_order(build.urls, prefer)
    if not urls:
        raise EpicError("Epic gave no download address", 'missing')
    own = pool is None and get is None
    pool = pool or net.Pool(secret=True)
    fetch = get or pool.get
    last = None
    try:
        for i, url in enumerate(urls):
            try:
                raw = fetch(url, timeout=60, limit=MANIFEST_MAX, secret=True)
            except net.NetError as e:
                last = _net_error("The Epic file list download", e)
                if _retry(e):
                    continue
                raise last from None
            if hashlib.sha1(raw).hexdigest() != build.hash:
                raise EpicError("Epic's file list failed its checksum", 'hash')
            man = load(raw, build.secrets)
            bases = [_base(u) for u in urls[i:] + urls[:i]]
            return man, bases
        raise last
    finally:
        if own:
            pool.close()


def fetcher(m, bases=None, *, secrets=None, pool=None, deps: bool = False):
    """`fetch(chunk) -> bytes` for depot.run: the decoded data of a chunk of
    `m`, from the CDN folder in `bases` that works (the next on 403, 404, 5xx
    or no connection; the one that worked is tried first from then on). The
    store-neutral install passes the app name (GOG's shape, `fetcher(pid)`):
    the build this run resolved is used, else it is resolved now. Epic has
    no shared dependency store (`deps`)."""
    if deps:
        raise EpicError("Epic has no shared dependencies", 'unsupported')
    if isinstance(m, str):
        r = _RESOLVED.get(_id(m, 'app name')) or resolve(m)
        m, bases, secrets = r.manifest, r.bases, r.secrets
    pool = pool or net.Pool(secret=True)
    state, lock, tls = {'at': 0}, threading.Lock(), threading.local()
    raw = depot.http_fetcher(lambda chunk: tls.url, pool=pool)
    secrets = secrets or {}

    def fetch(chunk: depot.Chunk) -> bytes:
        c = m.chunks.get(chunk.key)
        if c is None:                   # a repair of an older build: Epic's newest lacks it
            err = EpicError("Epic has moved on from the build you have; update to the "
                            "newest first", 'gone')
            err.status = 404            # retrying won't bring it back
            raise err
        path = chunk_path(c, m.version)
        n, last = len(bases), None
        for step in range(n):
            at = (state['at'] + step) % n
            tls.url = f"{bases[at]}/{path}"
            try:
                data = raw(chunk)
            except net.NetError as e:
                last = _net_error("The Epic download", e)
                if _retry(e):
                    continue
                raise last from None
            with lock:
                state['at'] = at
            return decode(data, c, secrets)
        raise last
    return fetch


@dataclass(frozen=True)
class Resolved:
    """What installing an Epic game would take, found with nothing signed
    shown to anyone: `game` is the depot manifest, `support` and
    `dependencies` are empty (the launcher's own prerequisite is `prereq`,
    run later); `build` and `version` are Epic's build version. The CDN
    addresses and keys stay out of repr()."""
    pid: str
    title: str
    build: str
    version: str
    lang: str
    install_dir: str
    game: depot.Manifest
    support: depot.Manifest
    dependencies: list = field(default_factory=list)
    script: bool = False
    download: int = 0
    size: int = 0
    app: str = ''
    launch_exe: str = ''
    launch_command: str = ''
    prereq: 'dict | None' = None
    ns: str = ''
    item: str = ''
    offline: bool = False
    ot: bool = False
    manifest: 'Manifest | None' = field(default=None, repr=False)
    bases: tuple = field(default=(), repr=False)
    secrets: dict = field(default_factory=dict, repr=False)


def _owned_game(app: str) -> dict:
    """The owned-cache record of `app`: EpicError 'auth' when not signed in,
    'not-owned' when it isn't in the library, 'unsupported' for a game another
    store manages (EA app, Ubisoft Connect: Epic only lists it)."""
    from . import account, epic
    if not account.token_path('epic').exists():
        raise EpicError("Not signed in to Epic Games", 'auth')
    for g in account.owned_cache(epic.ADAPTER)['games']:
        if isinstance(g, dict) and str(g.get('id')) == app:
            other = re.sub(r'[^A-Za-z0-9 ._-]', '', str(g.get('third_party') or ''))[:40].strip()
            if other:
                raise EpicError(f"Epic doesn't install that game: {other} manages it. "
                                f"Install it from there.", 'unsupported')
            return g
    raise EpicError("That game isn't in your Epic library (nexus-cli --store-sync epic "
                    "reads it again)", 'not-owned')


def owned_title(pid) -> str:
    """The title of `pid` (an app name) in your library; EpicError 'auth'
    when signed out, 'not-owned' when it isn't yours, 'unsupported' when
    another store manages it."""
    g = _owned_game(_id(pid, 'app name'))
    return str(g.get('title') or g['id'])


def _owned_dlc_records(pid, resolved=None) -> list:
    """The DLC you own for `pid` as the owned cache keeps them: [{'id' (the
    catalog item), 'name', 'app', 'ns'}] ('app' and 'ns' are '' in a cache
    from before w-249). No request. Anything missing or odd gives []."""
    from . import account, epic
    try:
        item = str(getattr(resolved, 'item', '') or '')
        if not item:
            for g in account.owned_cache(epic.ADAPTER)['games']:
                if isinstance(g, dict) and str(g.get('id')) == str(pid):
                    item = str(g.get('item') or '')
                    break
        if not item:
            return []
        out = []
        for d in account.owned_cache(epic.ADAPTER).get('dlc') or ():
            if isinstance(d, dict) and d.get('main') == item and d.get('name') and d.get('id'):
                out.append({'id': str(d['id']), 'name': str(d['name']),
                            'app': str(d.get('app') or ''), 'ns': str(d.get('ns') or '')})
        return out
    except Exception:                                   # noqa: BLE001 - a hint, never a failure
        return []


def owned_dlc(pid, resolved=None) -> list:
    """The DLC you own for `pid`, [{'id', 'name'}], from the owned cache the
    last sync wrote (no request). Best effort: anything missing or odd gives
    [] and nothing is raised or logged with an address."""
    return [{'id': d['id'], 'name': d['name']} for d in _owned_dlc_records(pid, resolved)]


def _dlc_refs(pid, resolved, owned: list, get) -> list:
    """`owned` DLC ([{'id', 'name'}]) with the store app and namespace each
    is downloaded under. A cache from before w-249 lacks them: Epic's asset
    list is read once to fill them in (a DLC is an app of its own there)."""
    from . import account, epic
    have = {d['id']: d for d in _owned_dlc_records(pid, resolved)}
    refs = [{**have.get(str(d['id']), {}), 'id': str(d['id']), 'name': str(d['name'])}
            for d in owned]
    if all(r.get('app') and r.get('ns') for r in refs):
        return refs
    assets = {a['item']: a for a in epic._assets(account.access(epic.ADAPTER, get), get)}
    for r in refs:
        a = assets.get(r['id'])
        if a and not (r.get('app') and r.get('ns')):
            r['app'], r['ns'] = a['app'], a['ns']
    return refs


_BUILDS: dict = {}                      # (DLC app, item) -> (when, its build), for this process
BUILD_TTL = 120                         # seconds: a build holds signed links, so it isn't kept long


def _dlc_build(ref: dict, get):
    """(depot.Manifest, Manifest, bases, secrets) of one DLC's build, read
    once a run. EpicError 'missing' when Epic has no build of it (an unlock
    or a currency: nothing to download)."""
    key = (ref.get('app'), ref.get('id'))
    now = time.monotonic()
    hit = _BUILDS.get(key)
    if hit is None or now - hit[0] > BUILD_TTL:
        hit = _BUILDS[key] = (now, _dlc_build_read(ref, get))
    return hit[1]


def _dlc_build_read(ref: dict, get):
    from . import account, epic
    if not (ref.get('app') and ref.get('ns')):
        # not 'missing' (nothing to download): Epic's list of your apps doesn't have it
        # at all, so Nexus can't tell, and says so instead of "nothing to install"
        raise EpicError("Epic's list of your apps doesn't have that DLC (sync Epic again)",
                        'unknown')
    token = account.access(epic.ADAPTER, get)
    build = manifest_info(ref['ns'], ref['id'], ref['app'], token, label=epic.LABEL, get=get)
    if build.preloaded:
        raise EpicError("Epic has that DLC as a preload that isn't released yet", 'preload')
    man, bases = fetch_manifest(build, get=get)
    game = to_depot(man)
    game = depot.Manifest(f"{man.build_version}-{ref['app']}", game.entries, game.chunks)
    if not any(e.kind == 'file' for e in game.entries):
        raise EpicError("That DLC has no files to download", 'missing')
    return game, man, tuple(bases), dict(build.secrets)


def dlc_listing(r: Resolved, owned: list, *, get=None) -> list:
    """The owned DLC of `r` as the install sheet and Manage show them:
    [{'id', 'name', 'size', 'download', 'need', 'state'}], each from the
    DLC's own build (a manifest apiece, read side by side). `state` is 'ok',
    'none' (Epic has nothing to download for it: an unlock, a currency) or
    'build' (its build couldn't be read; 'why' says why). EpicError only
    when the sign-in is gone."""
    from concurrent.futures import ThreadPoolExecutor
    get = get or net.get
    refs = _dlc_refs(r.pid, r, owned, get)

    def one(ref):
        row = {'id': ref['id'], 'name': ref['name'], 'size': 0, 'download': 0, 'need': 0,
               'state': 'ok'}
        try:
            game = _dlc_build(ref, get)[0]
        except EpicError as e:
            if e.kind == 'auth':
                raise
            row['state'] = 'none' if e.kind == 'missing' else 'build'
            if row['state'] == 'build':
                row['why'] = str(e)
            return row
        size = sum(e.size for e in game.entries if e.kind == 'file')
        row.update(size=size, need=size, download=sum(c.csize for c in game.chunks.values()))
        return row
    with ThreadPoolExecutor(min(8, max(1, len(refs)))) as pool:
        return list(pool.map(one, refs))


def dlc_content(r: Resolved, ids, *, owned: 'list | None' = None, get=None) -> tuple:
    """(content, failed) for the DLC `ids` (of `owned`, [{'id', 'name'}]):
    `content` is {id: DlcContent}, each one's file list and a fetcher for its
    chunks; `failed` is {id: why} for a build that couldn't be read. A DLC
    Epic has nothing to download for is left out of both. EpicError only
    when the sign-in is gone."""
    from . import DlcContent
    get = get or net.get
    wanted = {str(i) for i in ids}
    want = [d for d in (owned if owned is not None else owned_dlc(r.pid, r))
            if str(d['id']) in wanted]
    out, failed = {}, {}
    for ref in _dlc_refs(r.pid, r, want, get):
        try:
            game, man, bases, secrets = _dlc_build(ref, get)
        except EpicError as e:
            if e.kind == 'auth':
                raise
            if e.kind != 'missing':
                failed[ref['id']] = str(e)
            continue
        out[ref['id']] = DlcContent(
            ref['id'], ref['name'], game, depot.Manifest(game.build, ()),
            fetcher(man, bases, secrets=secrets), ref['app'], man.build_version,
            {'ns': ref['ns']})
    return out, failed


def dlc_fetcher(rec: dict, *, get=None):
    """`fetch(chunk)` for a DLC installed earlier (verify, repair, update),
    from its saved record ({'id', 'ref' (the DLC's app), 'extra': {'ns'}}):
    its build is read again."""
    ref = {'id': str(rec['id']), 'app': str(rec.get('ref') or ''),
           'ns': str((rec.get('extra') or {}).get('ns') or '')}
    _, man, bases, secrets = _dlc_build(ref, get or net.get)
    return fetcher(man, bases, secrets=secrets)


def resolve(pid, *, lang: str = 'en-US', os: str = 'windows', build_id=None, get=None) -> Resolved:
    """Everything the install of `pid` needs to know: the build record from
    Epic (token in a header, to Epic's API only), its manifest from the first
    CDN that serves it, and the depot manifest. `lang`, `os` and `build_id`
    are accepted like GOG's; Epic's Live Windows build is what it gives."""
    from . import account, epic
    get = get or net.get
    app = _id(pid, 'app name')
    g = _owned_game(app)
    ns, item = (str(g.get(k) or '') for k in ('ns', 'item'))
    token = account.access(epic.ADAPTER, get)
    build = manifest_info(ns, item, str(g.get('app') or app), token, label=epic.LABEL, get=get)
    if build_id and str(build_id) not in ('0', build.build_version):
        raise EpicError("Epic no longer lists the build you have", 'missing')   # only Live is served
    if build.preloaded:
        raise EpicError("Epic has that game as a preload that isn't released yet", 'preload')
    man, bases = fetch_manifest(build, get=get)
    game = to_depot(man)
    title = str(g.get('title') or app)
    folder = str(g.get('folder') or '')
    r = Resolved(
        pid=app, title=title, build=man.build_version, version=man.build_version, lang=lang,
        install_dir=folder or title, game=game, support=depot.Manifest(man.build_version, ()),
        download=sum(c.csize for c in game.chunks.values()),
        size=sum(e.size for e in game.entries if e.kind == 'file'),
        app=man.app_name, launch_exe=launch_exe(man), launch_command=launch_command(man),
        prereq=prereq(man), ns=ns, item=item, offline=bool(g.get('offline')),
        ot=bool(g.get('ot')), manifest=man, bases=tuple(bases), secrets=dict(build.secrets))
    _RESOLVED[app] = r                  # fetcher(app) of this run uses this build
    return r


_RESOLVED: dict = {}                    # app -> the Resolved this process asked for last

LATEST_TTL = 60                         # seconds one assets answer serves a whole check pass
_LATEST: dict = {}                      # {'at': when, 'builds': {app: build}}
_LATEST_LOCK = threading.Lock()


def latest(pid, os: str = 'windows', *, get=None) -> 'dict | None':
    """Epic's newest build of `pid` as {build, version} from the assets list
    (the owned library's own call; nothing signed beyond the access token's
    header): one request serves every game of a check pass. None when the
    list doesn't have the game. EpicError 'auth' when signed out, 'network'
    when Epic can't be reached; they say the same of every game."""
    from . import account, epic
    get = get or net.get
    app = _id(pid, 'app name')
    who = str(account.token_path('epic'))           # one answer per signed-in account
    with _LATEST_LOCK:
        now = time.time()
        if not _LATEST or _LATEST.get('who') != who or now - _LATEST['at'] > LATEST_TTL:
            builds = {a['app']: a['build'] for a in epic._assets(account.access(epic.ADAPTER, get), get)}
            _LATEST.clear()
            _LATEST.update(at=now, who=who, builds=builds)
        build = _LATEST['builds'].get(app)
    return {'build': build, 'version': build} if build else None


def _prereq_key(p: dict) -> str:
    return 'prereq:' + ','.join(sorted(p['ids'])) if p['ids'] else 'prereq:' + p['path']


def setup_steps(r: Resolved, *, game_win: str, support_win: str, lang: str) -> list:
    """What runs once the files are in place: the launcher prerequisite the
    manifest names (a redistributable setup in the game's folder), with its
    own arguments. `once`: the key it is saved under in the manifest's deps,
    so it never runs again for a later build that names the same one."""
    p = r.prereq
    if not p or not p.get('path'):
        return []
    import shlex
    try:
        args = [a.strip('"') for a in shlex.split(p.get('args') or '', posix=False)]
    except ValueError:
        args = []
    key = _prereq_key(p)
    return [{'name': p.get('name') or 'Prerequisites', 'dep': None, 'exe': p['path'],
             'args': args, 'once': key}]


def redist_manifest(dep: dict, *, get=None):
    raise EpicError("Epic has no shared dependencies", 'unsupported')


def _launch_path(r: 'Resolved', game_root):
    from pathlib import Path
    if not r.launch_exe:
        return None
    try:
        exe = depot.safe_join(Path(game_root), r.launch_exe)
    except depot.DepotError:
        return None
    return exe if exe.is_file() else None


LAUNCHER_KEY = r'HKCR\com.epicgames.launcher'


def prefix_keys(r: Resolved) -> list:
    """`reg` commands for the game's prefix: a few games look for the Epic
    launcher's URL scheme and refuse to start without it (Heroic adds it too)."""
    return [['add', LAUNCHER_KEY, '/ve', '/d', 'URL:com.epicgames.launcher Protocol', '/f'],
            ['add', LAUNCHER_KEY, '/v', 'URL Protocol', '/d', '', '/f']]


def registry_extra(r: Resolved) -> dict:
    """What the launch needs later, kept in the game's registry entry (no
    secret): the catalog ids, the manifest's own arguments, whether it can
    run offline and whether it wants an ownership token."""
    import shlex
    try:
        args = shlex.split(r.launch_command or '')
    except ValueError:
        args = (r.launch_command or '').split()
    return {'epic': {'ns': r.ns, 'item': r.item, 'args': args, 'offline': r.offline,
                     'ot': r.ot}}
