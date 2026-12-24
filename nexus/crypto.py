"""AES-GCM decryption for store adapters, with no new dependency.

The first backend is the system OpenSSL (libcrypto) through ctypes, using only
EVP calls that exist in both OpenSSL 1.1 and 3. When that cannot load, the
`cryptography` package is used if it is already installed. When neither works,
`available()` is False with a plain reason and `aes_gcm_decrypt` raises
CryptoError('unsupported'). Errors never carry key, nonce or data bytes."""

import ctypes
import ctypes.util
import glob
import os
import sys
import threading

from . import platform


class CryptoError(Exception):
    """kind: 'unsupported' (no backend), 'tag' (authentication failed),
    'key' (bad key, nonce or tag size), 'failed' (anything else)."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


# McGrew-Viega GCM test case 2 (AES-128, empty AAD): the one vector the
# self-check decrypts before a backend is trusted.
_CHECK = (bytes(16), bytes(12), bytes.fromhex("0388dace60b6a392f328c2b971b2fe78"),
          bytes.fromhex("ab6e47d42cec13bdf53a67b21257bddf"), bytes(16))

_CTRL_SET_IVLEN, _CTRL_SET_TAG = 0x9, 0x11

_lock = threading.Lock()
_state = {}   # 'fn', 'name', 'reason' once resolved


def _reset():
    with _lock:
        _state.clear()


def _candidates():
    """Full paths first: the OpenSSL that the ssl module itself uses, then
    whatever the system finder says."""
    out = []
    try:
        import _ssl
        here = os.path.dirname(getattr(_ssl, "__file__", "") or "")
    except Exception:
        here = ""
    dirs = [d for d in (here, os.path.dirname(sys.executable),
                        getattr(sys, "_MEIPASS", "")) if d]
    if platform.OS_NAME == 'windows':
        for d in dirs:
            for pat in ("libcrypto-3*.dll", "libcrypto-1_1*.dll"):
                out += sorted(glob.glob(os.path.join(d, pat)), reverse=True)
    else:
        try:
            import ssl  # noqa: F401  (makes sure its libcrypto is mapped)
            with open("/proc/self/maps") as fh:
                for line in fh:
                    p = line.split(None, 5)[-1].strip() if line.count(" ") else ""
                    if ("libcrypto" in os.path.basename(p) and p not in out
                            and "PyQt" not in p and os.path.isfile(p)):
                        out.append(p)
        except Exception:
            pass
    found = ctypes.util.find_library("crypto")
    if found:
        out.append(found)
    if platform.OS_NAME != 'windows':
        out += ["libcrypto.so.3", "libcrypto.so.1.1", "libcrypto.so"]
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _bind(lib):
    vp, ci, cp = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p
    lib.EVP_CIPHER_CTX_new.restype = vp
    lib.EVP_CIPHER_CTX_free.argtypes = [vp]
    lib.EVP_CIPHER_CTX_free.restype = None
    for n in ("EVP_aes_128_gcm", "EVP_aes_256_gcm"):
        getattr(lib, n).restype = vp
    lib.EVP_DecryptInit_ex.argtypes = [vp, vp, vp, cp, cp]
    lib.EVP_DecryptInit_ex.restype = ci
    lib.EVP_CIPHER_CTX_ctrl.argtypes = [vp, ci, ci, vp]
    lib.EVP_CIPHER_CTX_ctrl.restype = ci
    lib.EVP_DecryptUpdate.argtypes = [vp, vp, ctypes.POINTER(ci), cp, ci]
    lib.EVP_DecryptUpdate.restype = ci
    lib.EVP_DecryptFinal_ex.argtypes = [vp, vp, ctypes.POINTER(ci)]
    lib.EVP_DecryptFinal_ex.restype = ci


def _libcrypto_fn(lib):
    _bind(lib)
    ciphers = {16: lib.EVP_aes_128_gcm, 32: lib.EVP_aes_256_gcm}

    def decrypt(key, nonce, data, tag):
        ctx = lib.EVP_CIPHER_CTX_new()
        if not ctx:
            raise CryptoError("failed", "OpenSSL could not start a cipher")
        try:
            if not (lib.EVP_DecryptInit_ex(ctx, ciphers[len(key)](), None,
                                           None, None)
                    and lib.EVP_CIPHER_CTX_ctrl(ctx, _CTRL_SET_IVLEN,
                                                len(nonce), None)
                    and lib.EVP_DecryptInit_ex(ctx, None, None, key, nonce)):
                raise CryptoError("failed", "OpenSSL refused the key or nonce")
            out = ctypes.create_string_buffer(len(data) + 16)
            n = ctypes.c_int(0)
            if not lib.EVP_DecryptUpdate(ctx, out, ctypes.byref(n), data,
                                         len(data)):
                raise CryptoError("failed", "OpenSSL could not decrypt")
            total = n.value
            tagbuf = ctypes.create_string_buffer(tag, len(tag))
            if not lib.EVP_CIPHER_CTX_ctrl(ctx, _CTRL_SET_TAG, len(tag),
                                           ctypes.cast(tagbuf, ctypes.c_void_p)):
                raise CryptoError("key", "The authentication tag is the wrong size")
            if lib.EVP_DecryptFinal_ex(ctx, ctypes.byref(out, total),
                                       ctypes.byref(n)) <= 0:
                raise CryptoError("tag", "Authentication failed: the data or "
                                  "its tag does not match")
            return out.raw[:total + n.value]
        finally:
            lib.EVP_CIPHER_CTX_free(ctx)
    return decrypt


def _load_libcrypto():
    """A decrypt function over the first libcrypto that loads, or None."""
    for path in _candidates():
        try:
            lib = ctypes.CDLL(path)
            fn = _libcrypto_fn(lib)
        except (OSError, AttributeError):
            continue
        fn.source = path
        return fn
    return None


def _load_cryptography():
    """A decrypt function over the `cryptography` package, if installed."""
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers import (
            Cipher, algorithms, modes)
    except Exception:
        return None

    def decrypt(key, nonce, data, tag):
        try:
            d = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            return d.update(data) + d.finalize()
        except InvalidTag:
            raise CryptoError("tag", "Authentication failed: the data or "
                              "its tag does not match") from None
        except Exception:
            raise CryptoError("failed", "The cryptography package could not "
                              "decrypt") from None
    return decrypt


def _self_check(fn):
    key, nonce, ct, tag, pt = _CHECK
    try:
        return fn(key, nonce, ct, tag) == pt
    except Exception:
        return False


def _resolve():
    with _lock:
        if "fn" in _state or "reason" in _state:
            return
        notes = []
        for name, loader in (("libcrypto", _load_libcrypto),
                             ("cryptography", _load_cryptography)):
            fn = loader()
            if fn is None:
                notes.append("%s was not found" % name)
            elif not _self_check(fn):
                notes.append("%s failed its self-check" % name)
            else:
                _state.update(fn=fn, name=name)
                return
        _state["reason"] = ("AES-GCM is not available: " + "; ".join(notes)
                            + ". Install OpenSSL (libcrypto) or the "
                            "cryptography package.")


def available():
    """True when a backend loaded and passed one NIST vector (checked once)."""
    _resolve()
    return "fn" in _state


def backend():
    """'libcrypto', 'cryptography' or '' when unavailable."""
    _resolve()
    return _state.get("name", "")


def reason():
    """Why it is unavailable, in plain words; '' when it works."""
    _resolve()
    return _state.get("reason", "")


def aes_gcm_decrypt(key, nonce, data, tag):
    """Decrypt `data` (AAD empty), checking the 16-byte `tag`."""
    _resolve()
    if "fn" not in _state:
        raise CryptoError("unsupported", _state["reason"])
    if len(key) not in (16, 32):
        raise CryptoError("key", "The key must be 16 or 32 bytes")
    if not nonce or len(tag) != 16:
        raise CryptoError("key", "The nonce or tag is the wrong size")
    return _state["fn"](bytes(key), bytes(nonce), bytes(data), bytes(tag))
