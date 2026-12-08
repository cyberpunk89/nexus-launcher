"""Builds Epic-format manifests and chunks from the format spec (made-up
GUIDs, names and bytes; no real Epic data). Used by tests.test_epic_content."""

import unittest
import hashlib
import struct
import zlib

M_MAGIC, C_MAGIC = 0x44BEC00C, 0xB1FE3AA2


def guid(n: int) -> bytes:
    """A made-up 16-byte GUID: four little-endian words."""
    return struct.pack('<4I', 0x1000 + n, 0x2000 + n, 0x3000 + n, 0x4000 + n)


def guid_hex(g: bytes) -> str:
    return ''.join('%08X' % w for w in struct.unpack('<4I', g))


def _unwords(key: str) -> bytes:
    """The 16 bytes behind a guid_hex string."""
    return b''.join(struct.pack('<I', int(key[i:i + 8], 16)) for i in range(0, 32, 8))


def fstr(text: str) -> bytes:
    """Epic's string: i32 length with the NUL; negative = UTF-16LE."""
    if not text:
        return struct.pack('<i', 0)
    if text.isascii():
        return struct.pack('<i', len(text) + 1) + text.encode() + b'\0'
    return struct.pack('<i', -(len(text.encode('utf-16-le')) // 2 + 1)) + \
        text.encode('utf-16-le') + b'\0\0'


def meta(app='Demo', build='1.0', exe='Game/Bin/game.exe', cmd='-fast', prereq_ids=(),
         prereq_name='', prereq_path='', prereq_args='', data_version=2) -> bytes:
    body = struct.pack('<B', data_version) + struct.pack('<I', 21) + struct.pack('<B', 0) \
        + struct.pack('<I', 0)
    body += fstr(app) + fstr(build) + fstr(exe) + fstr(cmd)
    body += struct.pack('<I', len(prereq_ids)) + b''.join(fstr(i) for i in prereq_ids)
    body += fstr(prereq_name) + fstr(prereq_path) + fstr(prereq_args)
    if data_version >= 1:
        body += fstr('build-id-' + build)
    if data_version >= 2:
        body += fstr('Uninstall/u.exe') + fstr('/quiet')
    return struct.pack('<I', len(body) + 4) + body


def cdl(chunks, data_version=0) -> bytes:
    """chunks: dicts with guid, hash, sha, group, window, size [secret, tag]."""
    n = len(chunks)
    body = struct.pack('<B', data_version) + struct.pack('<I', n)
    body += b''.join(c['guid'] for c in chunks)
    body += b''.join(struct.pack('<Q', c['hash']) for c in chunks)
    body += b''.join(c['sha'] for c in chunks)
    body += bytes(c['group'] for c in chunks)
    body += b''.join(struct.pack('<I', c['window']) for c in chunks)
    body += b''.join(struct.pack('<q', c['size']) for c in chunks)
    if data_version >= 1:
        body += b''.join(c.get('secret', bytes(16)) for c in chunks)
        body += b''.join(struct.pack('<I', c.get('cwindow', c['window'])) for c in chunks)
        body += b''.join(c.get('tag', bytes(16)) for c in chunks)
    return struct.pack('<I', len(body) + 4) + body


def fml(files, data_version=1) -> bytes:
    """files: dicts with name, sha1, flags, parts [(guid, offset, size)]
    and optional link, tags, md5, sha256."""
    n = len(files)
    body = struct.pack('<B', data_version) + struct.pack('<I', n)
    body += b''.join(fstr(f['name']) for f in files)
    body += b''.join(fstr(f.get('link', '')) for f in files)
    body += b''.join(f['sha1'] for f in files)
    body += bytes(f.get('flags', 0) for f in files)
    for f in files:
        tags = f.get('tags', ())
        body += struct.pack('<I', len(tags)) + b''.join(fstr(t) for t in tags)
    for f in files:
        body += struct.pack('<I', len(f.get('parts', ())))
        for g, off, size in f.get('parts', ()):
            body += struct.pack('<I', 28) + g + struct.pack('<II', off, size)
    if data_version >= 1:
        for f in files:
            md5 = f.get('md5')
            body += struct.pack('<I', 1 if md5 else 0) + (md5 or b'')
        body += b''.join(fstr(f.get('mime', '')) for f in files)
    if data_version >= 2:
        body += b''.join(f.get('sha256', bytes(32)) for f in files)
    return struct.pack('<I', len(body) + 4) + body


def custom(fields: dict, data_version=0) -> bytes:
    body = struct.pack('<B', data_version) + struct.pack('<I', len(fields))
    body += b''.join(fstr(k) for k in fields) + b''.join(fstr(v) for v in fields.values())
    return struct.pack('<I', len(body) + 4) + body


def manifest(version=16, *, m=None, chunks=(), files=(), fields=None, compress=True,
             cdl_version=0, fml_version=1, encrypt=None, secret=bytes(16),
             tamper_sha=False) -> bytes:
    """A binary manifest. `encrypt`: (key, nonce12) to AES-GCM the body (needs
    nexus.crypto); the header then carries the secret guid and the nonce."""
    body = (m if m is not None else meta()) + cdl(chunks, cdl_version) \
        + fml(files, fml_version) + custom(fields or {})
    sha = hashlib.sha1(body).digest()
    if tamper_sha:
        sha = bytes(20)
    raw, stored = body, 0
    if compress:
        raw, stored = zlib.compress(body), 1
    extra = b''
    if encrypt:
        from nexus import crypto
        key, nonce = encrypt
        stored |= 2
        raw = crypto_encrypt(key, nonce, raw)
        extra = secret + nonce + bytes(4)
    elif version >= 22:
        extra = bytes(32)
    size = 41 + len(extra)
    head = struct.pack('<IIII', M_MAGIC, size, len(body), len(raw)) + sha \
        + struct.pack('<BI', stored, version)
    return head + extra + raw


def crypto_encrypt(key, nonce, data):
    """AES-GCM encrypt through libcrypto for the tests (data || tag)."""
    import ctypes
    import ctypes.util
    from nexus import crypto              # the same finder Nexus uses (Windows: the ssl module's DLL)
    lib = None
    for path in crypto._candidates():
        try:
            lib = ctypes.CDLL(path)
            break
        except OSError:
            continue
    if lib is None:
        raise unittest.SkipTest('no libcrypto to encrypt the test data')
    lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
    lib.EVP_aes_128_gcm.restype = ctypes.c_void_p
    lib.EVP_aes_256_gcm.restype = ctypes.c_void_p
    ctx = ctypes.c_void_p(lib.EVP_CIPHER_CTX_new())
    cipher = (lib.EVP_aes_128_gcm if len(key) == 16 else lib.EVP_aes_256_gcm)()
    lib.EVP_EncryptInit_ex(ctx, ctypes.c_void_p(cipher), None, None, None)
    lib.EVP_CIPHER_CTX_ctrl(ctx, 0x9, len(nonce), None)
    lib.EVP_EncryptInit_ex(ctx, None, None, key, nonce)
    out, n = ctypes.create_string_buffer(len(data) + 32), ctypes.c_int(0)
    lib.EVP_EncryptUpdate(ctx, out, ctypes.byref(n), data, len(data))
    total = n.value
    lib.EVP_EncryptFinal_ex(ctx, ctypes.byref(out, total), ctypes.byref(n))
    tag = ctypes.create_string_buffer(16)
    lib.EVP_CIPHER_CTX_ctrl(ctx, 0x10, 16, tag)
    lib.EVP_CIPHER_CTX_free(ctx)
    return out.raw[:total] + tag.raw


def chunk(data: bytes, g: bytes, *, version=3, compress=True, key=None, secret=bytes(16),
          bad_sha=False) -> bytes:
    """A chunk file: header + body. `key` encrypts (header version 4)."""
    sha = hashlib.sha1(data).digest()
    body, stored = data, 0
    if compress:
        body, stored = zlib.compress(data), 1
    tag = bytes(16)
    if key is not None:
        stored |= 2
        enc = crypto_encrypt(key, sha[:12], body)
        body, tag = enc[:-16], enc[-16:]
    size = {2: 62, 3: 66, 4: 98}[version]
    head = struct.pack('<IIII', C_MAGIC, version, size, len(body)) + g \
        + struct.pack('<QB', 0x1122334455667788, stored) \
        + (bytes(20) if bad_sha else sha) + bytes([3])
    if version >= 3:
        head += struct.pack('<I', len(data))
    if version >= 4:
        head += secret + tag
    return head + body
