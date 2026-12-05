"""nexus.net's disk cache: fresh copies, stale fallbacks, and failures that
are remembered for a while so offline use doesn't wait out every timeout."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import net  # noqa: E402
from tests.oskind import why_not_private  # noqa: E402


class Token(unittest.TestCase):
    def test_github_token_only_for_the_github_api_host(self):
        with mock.patch.dict('os.environ', {'GITHUB_TOKEN': 'secret'}):
            ok = net._request('https://api.github.com/repos/x/y/releases')
            self.assertEqual(ok.get_header('Authorization'), 'Bearer secret')
            for url in ('https://evil.example/api.github.com/feed',
                        'https://api.github.com.evil.example/x',
                        'https://evil.example/?u=https://api.github.com'):
                self.assertIsNone(net._request(url).get_header('Authorization'), url)

    def test_redirect_elsewhere_drops_authorization(self):
        import urllib.request
        # Build the opener for real (no request leaves) and drive its
        # redirect handler directly.
        net._opener = None
        with mock.patch.object(urllib.request.OpenerDirector, 'open'):
            net._open(urllib.request.Request('https://api.github.com/x'), 5)
        redirect = next(h for h in net._opener.handlers
                        if isinstance(h, urllib.request.HTTPRedirectHandler))
        req = urllib.request.Request('https://api.github.com/x',
                                     headers={'Authorization': 'Bearer secret'})
        same = redirect.redirect_request(req, None, 301, 'Moved', {},
                                         'https://api.github.com/y')
        self.assertEqual(same.get_header('Authorization'), 'Bearer secret')
        other = redirect.redirect_request(req, None, 302, 'Found', {},
                                          'https://objects.example/blob')
        self.assertIsNone(other.get_header('Authorization'))
        # https -> http is never followed (urllib raises the 3xx instead)
        self.assertIsNone(redirect.redirect_request(req, None, 302, 'Found', {},
                                                    'http://api.github.com/y'))
        net._opener = None


class Cached(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = mock.patch.object(net, 'CACHE_DIR', Path(self.tmp.name))
        self.dir.start()
        self.calls = []

    def tearDown(self):
        self.dir.stop()
        self.tmp.cleanup()

    def get_ok(self, url, timeout=20):
        self.calls.append(url)
        return b'{"v": 1}'

    def get_fail(self, url, timeout=20):
        self.calls.append(url)
        raise net.NetError("offline")

    def test_failure_is_remembered(self):
        with mock.patch.object(net, 'get', self.get_fail):
            for _ in range(3):
                with self.assertRaises(net.NetError):
                    net.cached('https://x/a', 'a.json', 60)
        self.assertEqual(len(self.calls), 1)              # not three timeouts
        with mock.patch.object(net, 'get', self.get_ok):
            data, _at, stale = net.cached('https://x/a', 'a.json', 60, refresh=True)
        self.assertEqual((data, stale), ({'v': 1}, False))

    def test_stale_copy_while_failing(self):
        with mock.patch.object(net, 'get', self.get_ok):
            net.cached('https://x/b', 'b.json', 60)
        with mock.patch.object(net, 'get', self.get_fail):
            for _ in range(2):
                data, _at, stale = net.cached('https://x/b', 'b.json', 0)
                self.assertEqual((data, stale), ({'v': 1}, True))
        self.assertEqual(len(self.calls), 2)              # one real try, one remembered

    def test_failure_expires(self):
        with mock.patch.object(net, 'get', self.get_fail), \
                mock.patch.object(net, 'FAIL_TTL', 0):
            for _ in range(2):
                with self.assertRaises(net.NetError):
                    net.cached('https://x/c', 'c.json', 60)
        self.assertEqual(len(self.calls), 2)

    def test_corrupt_cache_is_refetched(self):
        path = Path(self.tmp.name) / 'http' / 'd.json'
        path.parent.mkdir(parents=True)
        path.write_text('{not json')
        with mock.patch.object(net, 'get', self.get_ok):
            data, _at, stale = net.cached('https://x/d', 'd.json', 600)
        self.assertEqual((data, stale), ({'v': 1}, False))
        self.assertEqual(len(self.calls), 1)


class Download(unittest.TestCase):
    class Resp:
        def __init__(self, body, length):
            self.body, self.headers = body, {'Content-Length': str(length)}

        def read(self, n):
            out, self.body = self.body[:n], self.body[n:]
            return out

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def test_short_body_is_an_error(self):
        # Patch net's own opener (it never calls urllib.request.urlopen): the
        # old patch missed it, so these were DNS lookups for host "x".
        import http.client
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'f.bin'
            with mock.patch.object(net, '_open', lambda *a, **k: self.Resp(b'abc', 10)):
                with self.assertRaises(net.NetError) as cm:
                    net.download('https://x/f', dest)
            self.assertIn('3', str(cm.exception))              # the short count, not DNS
            self.assertEqual(os.listdir(d), [])                # no file, no leftover .part

            def boom(*a, **k):
                raise http.client.IncompleteRead(b'ab')
            with mock.patch.object(net, '_open', boom):
                with self.assertRaises(net.NetError):        # not IncompleteRead
                    net.download('https://x/f', dest)
            self.assertEqual(os.listdir(d), [])

    def test_download_success(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'f.bin'
            with mock.patch.object(net, '_open', lambda *a, **k: self.Resp(b'abcdefghij', 10)):
                net.download('https://x/f', dest)
            self.assertEqual(dest.read_bytes(), b'abcdefghij')
            self.assertEqual(os.listdir(d), ['f.bin'])


class Resumable(unittest.TestCase):
    """net.download(resume=, secret=, expect_md5=, headers=) and net.stream:
    the shared pieces store installs build on (w-203)."""
    URL = 'https://cdn.example/secure/aa/bb/file.bin?token=SECRET123&expires=9'

    class Resp:
        def __init__(self, body, status=200, length=None, content_range=None):
            self.body, self.status = body, status
            self.headers = {'Content-Length': str(len(body) if length is None else length)}
            if content_range:
                self.headers['Content-Range'] = content_range

        def read(self, n=-1):
            n = len(self.body) if n is None or n < 0 else n
            out, self.body = self.body[:n], self.body[n:]
            return out

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(self, *responses):
        self.seen = []
        queue = list(responses)

        def _open(req, timeout):
            self.seen.append(dict(req.header_items()))
            r = queue.pop(0)
            if isinstance(r, BaseException):
                raise r
            return r
        return mock.patch.object(net, '_open', _open)

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.dir = Path(self._d.name)
        self.dest = self.dir / 'f.bin'
        self.part = net.part_path(self.dest)

    def tearDown(self):
        self._d.cleanup()

    def test_cut_download_keeps_part_and_resumes_with_range(self):
        with self.opener(self.Resp(b'abcd', length=10)):
            with self.assertRaises(net.NetError):
                net.download(self.URL, self.dest, resume=True)
        self.assertEqual(self.part.read_bytes(), b'abcd')
        self.assertFalse(self.dest.exists())
        with self.opener(self.Resp(b'efghij', status=206, content_range='bytes 4-9/10')):
            n = net.download(self.URL, self.dest, resume=True)
        self.assertEqual(self.seen[0].get('Range'), 'bytes=4-')
        self.assertEqual(self.dest.read_bytes(), b'abcdefghij')
        self.assertEqual(n, 10)
        self.assertFalse(self.part.exists())

    def test_server_ignoring_range_restarts_from_zero(self):
        self.part.write_bytes(b'stale')
        with self.opener(self.Resp(b'abcdefghij', status=200)):
            net.download(self.URL, self.dest, resume=True)
        self.assertEqual(self.dest.read_bytes(), b'abcdefghij')

    def test_range_not_satisfiable_starts_over(self):
        import urllib.error
        self.part.write_bytes(b'0123456789-too-long')
        err = urllib.error.HTTPError(self.URL, 416, 'Range Not Satisfiable', {}, None)
        with self.opener(err, self.Resp(b'abcdefghij')):
            net.download(self.URL, self.dest, resume=True)
        self.assertNotIn('Range', self.seen[1])
        self.assertEqual(self.dest.read_bytes(), b'abcdefghij')

    def test_416_for_a_complete_part_is_done(self):
        import urllib.error
        self.part.write_bytes(b'abcdefghij')
        err = urllib.error.HTTPError(self.URL, 416, 'Range Not Satisfiable',
                                     {'Content-Range': 'bytes */10'}, None)
        with self.opener(err):
            self.assertEqual(net.download(self.URL, self.dest, resume=True), 10)
        self.assertEqual(len(self.seen), 1)                 # no second request
        self.assertEqual(self.dest.read_bytes(), b'abcdefghij')

    def test_206_from_the_wrong_offset_starts_over(self):
        self.part.write_bytes(b'abcd')
        with self.opener(self.Resp(b'XXXXXX', status=206, content_range='bytes 2-7/8'),
                         self.Resp(b'abcdefgh')):
            net.download(self.URL, self.dest, resume=True)
        self.assertNotIn('Range', self.seen[1])
        self.assertEqual(self.dest.read_bytes(), b'abcdefgh')

    def test_progress_counts_the_resumed_bytes(self):
        self.part.write_bytes(b'abcd')
        calls = []
        with self.opener(self.Resp(b'efghij', status=206, content_range='bytes 4-9/10')):
            net.download(self.URL, self.dest, lambda d, t: calls.append((d, t)), resume=True)
        self.assertEqual(calls[-1], (10, 10))

    def test_md5_checked_over_the_whole_file(self):
        import hashlib
        good = hashlib.md5(b'abcdefghij').hexdigest()
        self.part.write_bytes(b'abcd')
        with self.opener(self.Resp(b'efghij', status=206, content_range='bytes 4-9/10')):
            net.download(self.URL, self.dest, resume=True, expect_md5=good)
        self.assertTrue(self.dest.exists())
        self.dest.unlink()
        with self.opener(self.Resp(b'abcdefghiX')):
            with self.assertRaises(net.NetError) as cm:
                net.download(self.URL, self.dest, resume=True, expect_md5=good)
        self.assertIn('checksum', str(cm.exception))
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.part.exists())           # a bad file is not resumed

    def test_headers_are_sent(self):
        with self.opener(self.Resp(b'x')):
            net.download('https://api.example/x', self.dest, headers={'Authorization': 'Bearer t'})
        self.assertEqual(self.seen[0].get('Authorization'), 'Bearer t')

    def assertSafe(self, text):
        self.assertNotIn('SECRET123', text)
        self.assertNotIn('?', text)
        self.assertNotIn('/secure/', text)
        self.assertIn('cdn.example', text)

    def test_secret_errors_carry_host_and_status_only(self):
        import urllib.error
        err = urllib.error.HTTPError(self.URL, 403, 'Forbidden', {}, None)
        with self.opener(err):
            with self.assertRaises(net.NetError) as cm:
                net.download(self.URL, self.dest, secret=True)
        self.assertSafe(str(cm.exception))
        self.assertEqual(cm.exception.status, 403)
        with self.opener(self.Resp(b'abc', length=10)):
            with self.assertRaises(net.NetError) as cm:
                net.download(self.URL, self.dest, secret=True)
        self.assertSafe(str(cm.exception))
        with self.opener(OSError('connection reset')):
            with self.assertRaises(net.NetError) as cm:
                net.stream(self.URL, 0, 9, secret=True)
        self.assertSafe(str(cm.exception))
        with self.assertRaises(net.NetError) as cm:
            net.download(self.URL.replace('https', 'http'), self.dest, secret=True)
        self.assertNotIn('SECRET123', str(cm.exception))

    def test_without_secret_errors_still_name_the_url(self):
        with self.opener(self.Resp(b'abc', length=10)):
            with self.assertRaises(net.NetError) as cm:
                net.download('https://x.example/f', self.dest)
        self.assertIn('https://x.example/f', str(cm.exception))

    def test_stream_reads_a_byte_range(self):
        with self.opener(self.Resp(b'cdef', status=206, content_range='bytes 2-5/10')):
            self.assertEqual(net.stream(self.URL, 2, 5), b'cdef')
        self.assertEqual(self.seen[0].get('Range'), 'bytes=2-5')
        # A server that ignores Range sends the whole body: slice it.
        with self.opener(self.Resp(b'abcdefghij', status=200)):
            self.assertEqual(net.stream(self.URL, 2, 5), b'cdef')


class Secret(unittest.TestCase):
    URL = 'https://cdn.example/secure/SECRET123/f?token=SECRET123'

    def failing(self, exc):
        return mock.patch.object(net, '_open', side_effect=exc)

    def test_get_secret_hides_path(self):
        import urllib.error
        err = urllib.error.HTTPError(self.URL, 403, 'Forbidden', {}, None)
        for exc in (err, OSError(f'cannot reach {self.URL}')):
            with self.subTest(exc=type(exc).__name__), self.failing(exc):
                with self.assertRaises(net.NetError) as cm:
                    net.get(self.URL, secret=True)
            text = str(cm.exception)
            self.assertNotIn('SECRET123', text)
            self.assertIn('cdn.example', text)
        self.assertEqual(cm.exception.status, None)
        with self.assertRaises(net.NetError) as cm:
            net.get(self.URL.replace('https', 'http'), secret=True)
        self.assertNotIn('SECRET123', str(cm.exception))

    def test_get_secret_oversize_hides_path(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'x' * 11
        with mock.patch.object(net, '_open', return_value=resp):
            with self.assertRaises(net.NetError) as cm:
                net.get(self.URL, secret=True, limit=10)
        self.assertNotIn('SECRET123', str(cm.exception))

    def test_get_malformed_url_hides_the_url(self):
        with self.failing(ValueError(f'bad {self.URL}')):
            with self.assertRaises(net.NetError) as cm:
                net.get(self.URL, secret=True)
        self.assertNotIn('SECRET123', str(cm.exception))

    def test_post_secret_hides_url_and_keeps_4xx_body(self):
        import io
        import urllib.error
        body = b'{"error":"invalid_grant"}'
        err = urllib.error.HTTPError(self.URL, 400, 'Bad Request', {}, io.BytesIO(body + b'z' * 9000))
        with self.failing(err):
            with self.assertRaises(net.NetError) as cm:
                net.post(self.URL, b'code=1', secret=True)
        self.assertEqual(cm.exception.status, 400)
        self.assertNotIn('SECRET123', str(cm.exception))
        self.assertIn('cdn.example', str(cm.exception))
        self.assertTrue(cm.exception.body.startswith(body))
        self.assertEqual(len(cm.exception.body), 4096)
        for exc in (OSError(f'cannot reach {self.URL}'), ValueError(f'bad {self.URL}')):
            with self.failing(exc), self.assertRaises(net.NetError) as cm:
                net.post(self.URL, b'x', secret=True)
            self.assertNotIn('SECRET123', str(cm.exception))
            self.assertEqual(cm.exception.body, b'')
        with self.assertRaises(net.NetError) as cm:
            net.post(self.URL.replace('https', 'http'), b'x', secret=True)
        self.assertNotIn('SECRET123', str(cm.exception))
        # without `secret` the URL is still named, and `limit` bounds the reply
        with self.failing(OSError('boom')), self.assertRaises(net.NetError) as cm:
            net.post('https://x.example/p', b'x')
        self.assertIn('https://x.example/p', str(cm.exception))
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'ok'
        with mock.patch.object(net, '_open', return_value=resp):
            self.assertEqual(net.post(self.URL, b'x', secret=True, limit=10), b'ok')
        resp.__enter__.return_value.read.assert_called_once_with(10)

    def test_get_without_secret_still_names_the_url(self):
        with self.failing(OSError('boom')):
            with self.assertRaises(net.NetError) as cm:
                net.get('https://x.example/f')
        self.assertIn('https://x.example/f', str(cm.exception))


class Pool(unittest.TestCase):
    """net.Pool against a local plain-HTTP server that counts connections:
    the pool is https-only by URL, so its connect step is swapped for one
    that reaches the test server."""

    def setUp(self):
        import http.client
        import http.server
        import threading
        test = self
        self.connections, self.requests = 0, []
        self.lock = threading.Lock()

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_GET(self):
                with test.lock:
                    test.requests.append((self.headers.get('Host'), self.path))
                if self.path.startswith('/gone'):
                    body, code = b'not here at all', 404
                elif self.path.startswith('/big'):
                    body, code = b'x' * 100, 200
                else:
                    body, code = b'data:' + self.path.encode(), 200
                self.send_response(code)
                self.send_header('Content-Length', str(len(body)))
                if self.path.startswith('/once'):
                    self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(body)

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def get_request(self):
                got = super().get_request()
                with test.lock:
                    test.connections += 1
                return got

        self.server = Server(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        port = self.server.server_address[1]
        self.opened = []

        def connect(host, hostport, timeout):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
            self.opened.append(host)
            return c
        patch = mock.patch.object(net, '_connect', connect)
        patch.start()
        self.addCleanup(patch.stop)

    def test_one_connection_per_worker_and_host(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        pool = net.Pool()
        self.addCleanup(pool.close)
        barrier = threading.Barrier(4)

        def work(i):
            barrier.wait(5)                 # four workers alive at once
            out = []
            for n in range(5):
                for host in ('a.example', 'b.example'):
                    out.append(pool.get(f'https://{host}/f{i}-{n}?sig=1'))
            return out
        with ThreadPoolExecutor(4) as ex:
            results = list(ex.map(work, range(4)))
        self.assertEqual(results[2][3], b'data:/f2-1?sig=1')
        self.assertEqual(self.connections, 8)           # 4 workers x 2 hosts, not 40 requests
        self.assertEqual(sorted(self.opened), ['a.example'] * 4 + ['b.example'] * 4)
        self.assertEqual(len(self.requests), 40)

    def test_reopens_after_the_server_hangs_up(self):
        pool = net.Pool()
        self.addCleanup(pool.close)
        self.assertEqual(pool.get('https://a.example/once1'), b'data:/once1')
        self.assertEqual(pool.get('https://a.example/after'), b'data:/after')
        self.assertEqual(pool.get('https://a.example/after2'), b'data:/after2')
        self.assertEqual(self.connections, 2)

    def test_https_only_and_secret_errors(self):
        pool = net.Pool(secret=True)
        self.addCleanup(pool.close)
        with self.assertRaises(net.NetError) as cm:
            pool.get('http://cdn.example/TOKEN123/f')
        self.assertNotIn('TOKEN123', str(cm.exception))
        self.assertEqual(self.connections, 0)
        with self.assertRaises(net.NetError) as cm:
            pool.get('https://cdn.example/gone/TOKEN123?t=TOKEN123')
        self.assertEqual(cm.exception.status, 404)
        text = str(cm.exception)
        self.assertEqual(text, 'https://cdn.example: HTTP 404')
        # the connection is still good after a 4xx
        self.assertEqual(pool.get('https://cdn.example/ok'), b'data:/ok')
        self.assertEqual(self.connections, 1)
        with self.assertRaises(net.NetError) as cm:
            pool.get('https://cdn.example/big/TOKEN123', limit=10)
        self.assertNotIn('TOKEN123', str(cm.exception))
        # a connect failure names neither the address nor the token
        with mock.patch.object(net, '_connect', side_effect=OSError('refused 10.9.8.7:443 TOKEN123')):
            with self.assertRaises(net.NetError) as cm:
                pool.get('https://cdn.example/TOKEN123')
        self.assertNotIn('10.9.8.7', str(cm.exception))
        self.assertNotIn('TOKEN123', str(cm.exception))
        self.assertIn('cdn.example', str(cm.exception))

    def test_a_plain_pool_names_the_url(self):
        pool = net.Pool()
        self.addCleanup(pool.close)
        with self.assertRaises(net.NetError) as cm:
            pool.get('https://cdn.example/gone')
        self.assertIn('https://cdn.example/gone', str(cm.exception))


class Helpers(unittest.TestCase):
    def test_write_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'sub' / 'f.json'
            net.write_atomic(p, '{"a": 1}')
            self.assertEqual(p.read_text(), '{"a": 1}')
            net.write_atomic(p, b'xyz', mode=0o600)
            self.assertEqual(p.read_bytes(), b'xyz')
            self.assertEqual(why_not_private(p), '')
            os.chmod(p, 0o640)
            net.write_atomic(p, 'k', keep_mode=True, fsync=True)
            if sys.platform != 'win32':         # keep_mode: a mode Windows doesn't have
                self.assertEqual(p.stat().st_mode & 0o777, 0o640)
            self.assertEqual(sorted(os.listdir(p.parent)), ['f.json'])     # no temp left
            with mock.patch('os.replace', side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    net.write_atomic(p, 'lost')
            self.assertEqual((p.read_text(), sorted(os.listdir(p.parent))), ('k', ['f.json']))
            self.assertFalse(net.save_json(Path(d) / 'x.json', {1, 2}))  # not JSON: False

    def test_cached_json(self):
        calls = []

        def fetch_ok():
            calls.append('ok')
            return {'v': len(calls)}

        def fetch_none():
            calls.append('none')
            return None

        def fetch_fail():
            calls.append('fail')
            raise net.NetError("offline")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'c' / '1.json'
            self.assertEqual(net.cached_json(p, 60, fetch_ok), {'v': 1})
            self.assertEqual(net.cached_json(p, 60, fetch_fail), {'v': 1})   # fresh: no fetch
            self.assertEqual(calls, ['ok'])
            os.utime(p, (1, 1))                                              # stale
            self.assertEqual(net.cached_json(p, 60, fetch_fail), {'v': 1})   # last good copy
            self.assertEqual(net.cached_json(p, 60, fetch_fail), {'v': 1})
            self.assertEqual(calls, ['ok', 'fail'])          # the failure is remembered
            self.assertEqual(net.cached_json(p, 60, fetch_ok, refresh=True), {'v': 3})
            self.assertFalse(p.with_name('1.json.failed').exists())
            q = Path(d) / 'c' / '2.json'
            self.assertIsNone(net.cached_json(q, 60, fetch_none))
            self.assertIsNone(net.cached_json(q, 60, fetch_ok))           # "nothing" is cached
            self.assertEqual(calls[-1], 'none')
            q.write_text('{corrupt')
            self.assertEqual(net.cached_json(q, 60, fetch_ok), {'v': 5})   # corrupt: refetched


if __name__ == '__main__':
    unittest.main()
