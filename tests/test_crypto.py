"""nexus.crypto: AES-GCM decryption through the system libcrypto (ctypes),
with the `cryptography` package as a second backend when it is installed."""

import unittest
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import crypto

# NIST / McGrew-Viega GCM test cases, AAD empty.
_IV = bytes.fromhex("cafebabefacedbaddecaf888")
_PT = bytes.fromhex(
    "d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a72"
    "1c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b391aafd255")
VECTORS = [
    # (name, key, iv, plaintext, ciphertext, tag)
    ("aes128-empty", "00" * 16, "00" * 12, "", "",
     "58e2fccefa7e3061367f1d57a4e7455a"),
    ("aes128-one-block", "00" * 16, "00" * 12, "00" * 16,
     "0388dace60b6a392f328c2b971b2fe78", "ab6e47d42cec13bdf53a67b21257bddf"),
    ("aes128-four-blocks", "feffe9928665731c6d6a8f9467308308", _IV.hex(),
     _PT.hex(),
     "42831ec2217774244b7221b784d0d49ce3aa212f2c02a4e035c17e2329aca12e"
     "21d514b25466931c7d8f6a5aac84aa051ba30b396a0aac973d58e091473f5985",
     "4d5c2af327cd64a62cf35abd2ba6fab4"),
    ("aes256-empty", "00" * 32, "00" * 12, "", "",
     "530f8afbc74536b9a963b4f1c4cb738b"),
    ("aes256-one-block", "00" * 32, "00" * 12, "00" * 16,
     "cea7403d4d606b6e074ec5d3baf39d18", "d0d1c8a799996bf0265b98b5d48ab919"),
    ("aes256-four-blocks",
     "feffe9928665731c6d6a8f9467308308feffe9928665731c6d6a8f9467308308",
     _IV.hex(), _PT.hex(),
     "522dc1f099567d07f47f37a32a84427d643a8cdcbfe5c0c97598a2bd2555d1aa"
     "8cb08e48590dbb3da7b08b1056828838c5f61e6393ba7a0abcc9f662898015ad",
     "b094dac5d93471bdec1a502270e3cc6c"),
]


def _backends():
    """Each real backend alone, so a test names the one it is checking."""
    out = []
    if crypto._load_libcrypto() is not None:
        out.append(("libcrypto", lambda: mock.patch.object(
            crypto, "_load_cryptography", return_value=None)))
    if crypto._load_cryptography() is not None:
        out.append(("cryptography", lambda: mock.patch.object(
            crypto, "_load_libcrypto", return_value=None)))
    return out


class Gcm(unittest.TestCase):
    def setUp(self):
        crypto._reset()
        self.addCleanup(crypto._reset)

    def test_nist_vectors(self):
        backends = _backends()
        self.assertTrue(backends, "no AES-GCM backend on this machine")
        for label, only in backends:
            for name, key, iv, pt, ct, tag in VECTORS:
                with self.subTest(backend=label, vector=name), only():
                    crypto._reset()
                    got = crypto.aes_gcm_decrypt(
                        bytes.fromhex(key), bytes.fromhex(iv),
                        bytes.fromhex(ct), bytes.fromhex(tag))
                    self.assertEqual(got, bytes.fromhex(pt))
                    self.assertEqual(crypto.backend(), label)

    def test_tag_mismatch_raises(self):
        for label, only in _backends():
            for name, key, iv, pt, ct, tag in VECTORS:
                if not ct:
                    continue
                with self.subTest(backend=label, vector=name), only():
                    crypto._reset()
                    bad_tag = bytes([bytes.fromhex(tag)[0] ^ 1]) \
                        + bytes.fromhex(tag)[1:]
                    flipped = bytes([bytes.fromhex(ct)[0] ^ 1]) \
                        + bytes.fromhex(ct)[1:]
                    for data, t in ((bytes.fromhex(ct), bad_tag),
                                    (flipped, bytes.fromhex(tag))):
                        with self.assertRaises(crypto.CryptoError) as cm:
                            crypto.aes_gcm_decrypt(
                                bytes.fromhex(key), bytes.fromhex(iv), data, t)
                        self.assertEqual(cm.exception.kind, "tag")
                        text = str(cm.exception) + repr(cm.exception)
                        self.assertNotIn(key, text)
                        self.assertNotIn(key[:16], text)

    def test_bad_key_size_is_a_crypto_error(self):
        with self.assertRaises(crypto.CryptoError) as cm:
            crypto.aes_gcm_decrypt(b"k" * 5, b"\0" * 12, b"x", b"\0" * 16)
        self.assertEqual(cm.exception.kind, "key")
        self.assertNotIn("kkkkk", str(cm.exception))

    def test_unavailable_falls_back_cleanly(self):
        with mock.patch.object(crypto, "_load_libcrypto", return_value=None), \
                mock.patch.object(crypto, "_load_cryptography",
                                  return_value=None):
            crypto._reset()
            self.assertFalse(crypto.available())
            self.assertTrue(crypto.reason())
            self.assertNotIn("Traceback", crypto.reason())
            with self.assertRaises(crypto.CryptoError) as cm:
                crypto.aes_gcm_decrypt(b"\0" * 16, b"\0" * 12, b"", b"\0" * 16)
            self.assertEqual(cm.exception.kind, "unsupported")

    def test_available_runs_the_self_check_once(self):
        calls = []
        real = crypto._self_check

        def counting(fn):
            calls.append(1)
            return real(fn)
        with mock.patch.object(crypto, "_self_check", counting):
            crypto._reset()
            first = crypto.available()
            self.assertEqual(crypto.available(), first)
            crypto.aes_gcm_decrypt(b"\0" * 16, b"\0" * 12, b"", bytes.fromhex(
                "58e2fccefa7e3061367f1d57a4e7455a"))
        self.assertEqual(len(calls), 1)

    def test_a_backend_failing_the_self_check_is_skipped(self):
        wrong = lambda *a: b"wrong"  # noqa: E731
        with mock.patch.object(crypto, "_load_libcrypto", return_value=wrong), \
                mock.patch.object(crypto, "_load_cryptography",
                                  return_value=None):
            crypto._reset()
            self.assertFalse(crypto.available())
            self.assertIn("self-check", crypto.reason())


if __name__ == "__main__":
    unittest.main()
