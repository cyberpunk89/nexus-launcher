"""The one HTTP client Nexus uses: stdlib urllib, a fixed User-Agent,
timeouts, a small JSON/text disk cache, and streamed downloads."""

import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, platform
from .paths import CACHE_DIR

UA = f"nexus/{__version__} (+https://github.com/cyberpunk89/nexus-launcher)"


class NetError(Exception):
    def __init__(self, message: str = '', status: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status               # the HTTP status, when there was one
        self.retry_after = retry_after     # seconds the server asked us to wait, if it did
        self.body = b''                    # up to 4 KB of a 4xx reply's body (post, Pool)


def retry_after(headers, now: float | None = None) -> float | None:
    """Seconds from a Retry-After header (a number, or an HTTP date); None
    without a usable one."""
    try:
        value = str(headers.get('Retry-After') or '').strip() if headers else ''
    except AttributeError:
        return None
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        from email.utils import parsedate_to_datetime
        when = parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, IndexError):
        return None
    return max(0.0, when - (time.time() if now is None else now))


def errors() -> tuple:
    """What a request can fail with: http.client's IncompleteRead /
    BadStatusLine (a connection dropped mid-body) are neither OSError nor
    URLError. urllib loads lazily — most CLI calls never touch the network,
    and it's a good share of their start-up."""
    import http.client
    import urllib.error
    return (urllib.error.URLError, OSError, TimeoutError, http.client.HTTPException)


def _tmp_name(path: Path) -> Path:
    """A temp file next to `path` no other process or thread shares."""
    return path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.part")


def write_atomic(path: Path, data: str | bytes, *, fsync: bool = False,
                 keep_mode: bool = False, mode: int | None = None) -> None:
    """Replace `path` with `data` all at once: a temp file of its own (pid +
    thread, so concurrent writers never share one), then os.replace — a
    reader or a crash never sees half a file. `fsync` for files whose loss
    hurts (Steam's and Heroic's libraries); `keep_mode` keeps the old file's
    permissions; `mode` (e.g. 0o600 for a file holding a token) applies from
    the first byte. Raises OSError, leaving no temp file behind."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_name(path)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     0o666 if mode is None else mode)
        if mode is not None and hasattr(os, 'fchmod'):
            os.fchmod(fd, mode)                # umask can't widen or narrow it
        with os.fdopen(fd, 'wb') as f:
            f.write(data.encode('utf-8') if isinstance(data, str) else data)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        if keep_mode and path.exists():
            try:
                shutil.copymode(path, tmp)
            except OSError:
                pass
        if mode is not None and not mode & 0o077:
            platform.keep_private(tmp)         # Windows: an owner-only ACL (kept by the rename)
        platform.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_versioned(path: Path, version) -> dict:
    """A cache file written with its format version as `v`; {} when it is
    missing, unreadable or from another version."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get('v') == version else {}


def mask_key(text, key: str | None) -> str:
    """`text` with the key (and any key= query value) blanked."""
    text = str(text)
    if key and len(key) >= 6:
        text = text.replace(key, '***')
    return re.sub(r'(?i)(key=)[^&\s"\']+', r'\1***', text)


def iso_utc(ts) -> str | None:
    """Unix seconds as '2026-12-24T10:00:00Z'; None for none or a bad value."""
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def write_private(path: Path, obj) -> None:
    """`obj` as JSON only this user can read: the folder 0700, the file 0600
    (an owner-only ACL on Windows). For tokens and personal caches. Raises
    OSError."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    write_atomic(path, json.dumps(obj), mode=0o600)


def save_json(path: Path, obj, **dumps) -> bool:
    """Best-effort JSON cache write (write_atomic): False if it couldn't be
    written — a cache that can't be saved is never a reason to fail."""
    try:
        write_atomic(path, json.dumps(obj, **dumps))
        return True
    except (OSError, TypeError, ValueError):
        return False


def _host(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''


def _request(url: str, headers: dict | None = None):
    import urllib.request
    h = {'User-Agent': UA, **(headers or {})}
    # The exact host, not a substring: a feed at evil.example/api.github.com
    # must not receive the user's token.
    if _host(url) == 'api.github.com':
        h.setdefault('Accept', 'application/vnd.github+json')
        token = os.environ.get('GITHUB_TOKEN')
        if token:
            h['Authorization'] = f'Bearer {token}'
    return urllib.request.Request(url, headers=h)


_opener = None


def _open(req, timeout: float):
    """urlopen, except that a redirect off https is refused (an HTTPError),
    and one to another host drops the Authorization header — urllib forwards
    it everywhere by default."""
    global _opener
    if _opener is None:
        import urllib.request

        class _Redirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if (req.full_url.startswith('https://')
                        and not newurl.startswith('https://')):
                    return None            # urllib then raises the 3xx as an HTTPError
                new = super().redirect_request(req, fp, code, msg, headers, newurl)
                if new is not None and _host(newurl) != _host(req.full_url):
                    for k in [k for k in new.headers if k.lower() == 'authorization']:
                        del new.headers[k]
                    new.unredirected_hdrs.pop('Authorization', None)
                return new
        _opener = urllib.request.build_opener(_Redirect())
    return _opener.open(req, timeout=timeout)


def get(url: str, timeout: float = 20, headers: dict | None = None,
        limit: int = 32 << 20, secret: bool = False) -> bytes:
    """The body of `url`. `secret`: the URL carries a token, so errors name
    the host and the status only."""
    if not url.startswith('https://'):
        raise NetError(f"refusing non-https URL: {_where(url, secret)}")
    try:
        with _open(_request(url, headers), timeout) as r:
            data = r.read(limit + 1)
    except (*errors(), ValueError) as e:
        raise _fail(url, secret, e) from None
    if len(data) > limit:
        raise NetError(f"{_where(url, secret)}: response larger than {limit} bytes")
    return data


def post(url: str, data: bytes, headers: dict | None = None, timeout: float = 15, *,
         secret: bool = False, limit: int = 1 << 16, method: str = 'POST') -> bytes:
    """A small POST (push notifications, token exchanges). https only; the
    headers go to this host alone - a redirect elsewhere drops Authorization
    (see _open). `secret`: the URL or the body carries a token, so errors
    name the host and the status only. A 4xx's NetError keeps up to 4 KB of
    the reply as `.body`, for the caller to read the store's error code.
    `method`: 'PUT' for an upload that replaces (Epic's play time)."""
    import urllib.request
    if not url.startswith('https://'):
        raise NetError(f"refusing non-https URL: {_where(url, secret)}")
    if method not in ('POST', 'PUT'):
        raise ValueError(method)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'User-Agent': UA, **(headers or {})})
    try:
        with _open(req, timeout) as r:
            return r.read(limit)
    except (*errors(), ValueError) as e:
        err = _fail(url, secret, e) if secret else NetError(
            f"{url}: {getattr(e, 'reason', e)}", getattr(e, 'code', None))
        status = getattr(e, 'code', None)
        if isinstance(status, int) and 400 <= status < 500 and hasattr(e, 'read'):
            try:
                err.body = e.read(4096)
            except (OSError, ValueError):
                pass
        raise err from None


def _connect(host: str, port: int | None, timeout: float):
    """One https connection (a seam: tests reach a local server through it)."""
    import http.client
    return http.client.HTTPSConnection(host, port, timeout=timeout)


class Pool:
    """Keep-alive GETs for many small downloads from a few hosts (a depot's
    chunks from a CDN): one HTTPSConnection per worker thread and host,
    reused for the next request and reopened when it fails. https only;
    redirects are not followed. `secret`: the URL carries a token, so errors
    name the host and the status only (no path, query or address)."""

    def __init__(self, *, secret: bool = False, timeout: float = 60):
        self.secret, self.timeout = secret, timeout
        self._local = threading.local()
        self._all, self._lock = [], threading.Lock()

    def _conn(self, host: str, port, timeout: float):
        conns = self._local.__dict__.setdefault('conns', {})
        got = conns.get((host, port))
        if got is None:
            got = conns[(host, port)] = [_connect(host, port, timeout), False]   # [conn, used]
            with self._lock:
                self._all.append(got[0])
        got[0].timeout = timeout
        return got

    def _drop(self, host: str, port) -> None:
        got = self._local.__dict__.setdefault('conns', {}).pop((host, port), None)
        if got:
            try:
                got[0].close()
            except OSError:
                pass

    def get(self, url: str, *, timeout: float | None = None, limit: int = 32 << 20,
            headers: dict | None = None, secret: bool | None = None) -> bytes:
        """The body of `url`. NetError (with .status and, up to 4 KB of a
        4xx's .body) for anything but a 2xx."""
        from urllib.parse import urlsplit
        secret = self.secret if secret is None else secret
        if not url.startswith('https://'):
            raise NetError(f"refusing non-https URL: {_where(url, secret)}")
        try:
            u = urlsplit(url)
            host, port = u.hostname or '', u.port
            target = (u.path or '/') + (f'?{u.query}' if u.query else '')
        except ValueError:
            raise NetError(f"{_where(url, secret)}: malformed URL") from None
        if not host:
            raise NetError(f"{_where(url, secret)}: malformed URL")
        timeout = self.timeout if timeout is None else timeout
        h = {'User-Agent': UA, **(headers or {})}
        for attempt in (0, 1):
            reused = False
            try:
                got = self._conn(host, port, timeout)
                reused = got[1]
                got[1] = True
                got[0].request('GET', target, headers=h)
                r = got[0].getresponse()
                body = r.read(limit + 1) if r.status < 400 else r.read(4096)
                if r.status < 400 and len(body) <= limit:
                    r.read()                    # keep-alive: nothing left in the pipe
            except (*errors(), ValueError) as e:
                self._drop(host, port)
                if reused and attempt == 0 and not isinstance(e, TimeoutError):
                    continue                    # the server closed an idle connection
                raise _fail(url, secret, e) from None
            if r.will_close or (r.status >= 400 and not r.isclosed()):
                self._drop(host, port)       # closing, or a long error page left in the pipe
            break
        if r.status >= 300:
            err = NetError(f"{_where(url, secret)}: HTTP {r.status}", r.status,
                           retry_after(r.headers))
            err.body = body if r.status >= 400 else b''
            raise err
        if len(body) > limit:
            self._drop(host, port)
            raise NetError(f"{_where(url, secret)}: response larger than {limit} bytes")
        return body

    def close(self) -> None:
        with self._lock:
            conns, self._all = self._all, []
        for c in conns:
            try:
                c.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def final_url(url: str, timeout: float = 20) -> str:
    """Where `url` ends up after redirects (only the headers are read)."""
    if not url.startswith('https://'):
        raise NetError(f"refusing non-https URL: {url}")
    try:
        with _open(_request(url), timeout) as r:
            return r.geturl()
    except errors() as e:
        raise NetError(f"{url}: {getattr(e, 'reason', e)}", getattr(e, 'code', None)) from None


FAIL_TTL = 600            # seconds a failed fetch is remembered


def _age(path: Path) -> float:
    """Seconds since `path` was written. Never negative: on Windows a file
    written just now can carry an mtime a little ahead of time.time(), and a
    max age of 0 must still mean "stale"."""
    return max(0.0, time.time() - path.stat().st_mtime)


def cached_json(path: Path, max_age: float, fetch, refresh: bool = False,
                errors_: tuple = (NetError, ValueError, KeyError, TypeError), valid=None):
    """fetch() through a JSON file cache at `path` (for per-game lookups:
    ProtonDB, PCGamingWiki, Steam store pages...). Fresh for `max_age`
    seconds. A failed fetch serves the last good copy (or None) and is
    remembered for FAIL_TTL, so offline the next lookups don't each wait out
    a timeout. None from fetch() is a real "nothing here" and is cached.
    `valid(value)` false (an older schema) makes a cached copy stale, but it
    is still served when the refetch fails."""
    path = Path(path)
    _corrupt = object()

    def read():                         # the cached value, or _corrupt (missing/unreadable)
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return _corrupt

    def last():
        v = read()
        return None if v is _corrupt else v
    try:
        if not refresh and _age(path) < max_age:
            hit = read()
            if hit is not _corrupt and (valid is None or valid(hit)):
                return hit
    except OSError:
        pass
    failed = path.with_name(path.name + '.failed')
    try:
        if not refresh and _age(failed) < FAIL_TTL:
            return last()
    except OSError:
        pass
    try:
        value = fetch()
    except errors_ as e:
        try:
            write_atomic(failed, str(e)[:200])
        except OSError:
            pass
        return last()
    if save_json(path, value):
        failed.unlink(missing_ok=True)
    return value


def peek_json(path: Path, max_age: float, valid=None) -> tuple[bool, object]:
    """What cached_json would serve from `path` without fetching: (fresh,
    value). fresh is False when the file is missing, older than `max_age` or
    fails `valid`; value is the copy at any age (None when there's none)."""
    path = Path(path)
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        age = _age(path)
    except (OSError, ValueError):
        return False, None
    return age < max_age and (valid is None or valid(value)), value


def cached(url: str, name: str, max_age: float, refresh: bool = False,
           as_json: bool = True, timeout: float = 20):
    """Fetch through a disk cache under ~/.cache/nexus/http. Returns
    (data, fetched_at, stale): on a network failure the last good copy is
    returned with stale=True; with no copy at all, NetError is raised."""
    path = CACHE_DIR / 'http' / name

    def read():                    # the cached copy, or None (missing/corrupt)
        try:
            raw = path.read_bytes()
            return (json.loads(raw) if as_json else raw.decode('utf-8', 'replace'),
                    path.stat().st_mtime)
        except (OSError, ValueError):
            return None

    try:
        fresh = _age(path) < max_age
    except OSError:
        fresh = False
    if fresh and not refresh:
        hit = read()
        if hit is not None:
            return hit[0], hit[1], False

    def stale(err: str):
        hit = read()
        if hit is not None:
            return hit[0], hit[1], True
        raise NetError(err) from None

    # A fetch that just failed isn't retried for a while (unless asked to):
    # offline, every caller would otherwise wait out the timeout again.
    failed = path.with_name(path.name + '.failed')
    try:
        if not refresh and _age(failed) < FAIL_TTL:
            return stale(f"{url}: failed recently ({failed.read_text(encoding='utf-8').strip()})")
    except OSError:
        pass
    try:
        raw = get(url, timeout=timeout)
        data = json.loads(raw) if as_json else raw.decode('utf-8', 'replace')
    except (NetError, ValueError) as e:
        try:
            write_atomic(failed, str(e)[:200])
        except OSError:
            pass
        return stale(str(e))
    # Two processes can fetch the same feed at once: each writes its own
    # temp file, and a cache that can't be written is no reason to fail.
    try:
        write_atomic(path, raw)
        failed.unlink(missing_ok=True)
    except OSError:
        pass
    return data, time.time(), False


def part_path(dest: Path) -> Path:
    """Where a resumable download of `dest` keeps its partial bytes."""
    return dest.with_name(f".{dest.name}.part")


def _where(url: str, secret: bool) -> str:
    """The URL for an error message; with `secret`, its host only (signed
    links carry their token in the path or query)."""
    return f"https://{_host(url) or '?host'}" if secret else url


def _fail(url: str, secret: bool, e) -> 'NetError':
    status = getattr(e, 'code', None)
    if secret:          # an exception's text can quote the URL: keep only its kind
        reason = f"HTTP {status}" if status else type(e).__name__
    else:
        reason = getattr(e, 'reason', e)
    return NetError(f"{_where(url, secret)}: {reason}", status,
                    retry_after(getattr(e, 'headers', None)))


def _range_start(headers) -> int | None:
    """The first byte from 'Content-Range: bytes a-b/total' (None if absent)."""
    try:
        first = str(headers.get('Content-Range') or '').split()[-1].partition('-')[0]
        return int(first) if first.isdigit() else None
    except (AttributeError, IndexError):
        return None


def _range_unsatisfied(headers) -> int | None:
    """N from a 416's 'Content-Range: bytes */N' (None if absent)."""
    try:
        tail = str(headers.get('Content-Range') or '').rpartition('*/')[2]
        return int(tail) if tail.isdigit() else None
    except AttributeError:
        return None


def _range_total(headers) -> int:
    """The full size from 'Content-Range: bytes a-b/total' (0 if unknown)."""
    try:
        tail = str(headers.get('Content-Range') or '').rpartition('/')[2]
        return int(tail) if tail.isdigit() else 0
    except AttributeError:
        return 0


def download(url: str, dest: Path, progress=None, timeout: float = 60,
             limit: int | None = None, *, resume: bool = False, secret: bool = False,
             expect_md5: str | None = None, headers: dict | None = None) -> int:
    """Stream `url` to `dest` (via a temp file). `progress(done, total)` is
    called as data arrives (total may be 0 if unknown). Returns bytes. With
    `limit`, a larger response is refused.

    `resume`: partial bytes stay in part_path(dest) when the transfer fails,
    and the next call asks for the rest with Range (a 200 reply starts over).
    `secret`: errors name the host and status only, never the path or query.
    `expect_md5`: the whole file's md5; a mismatch deletes it and raises.
    `headers` go to this request only."""
    if not url.startswith('https://'):
        raise NetError(f"refusing non-https URL: {_where(url, secret)}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = part_path(dest) if resume else _tmp_name(dest)
    try:
        done = _fetch(url, part, progress, timeout, limit, resume, secret, headers)
    except NetError:
        if not resume:
            part.unlink(missing_ok=True)
        raise
    if expect_md5 is not None:
        import hashlib
        h = hashlib.md5()
        with open(part, 'rb') as f:
            while block := f.read(1 << 20):
                h.update(block)
        if h.hexdigest().lower() != expect_md5.lower():
            part.unlink(missing_ok=True)
            raise NetError(f"{_where(url, secret)}: checksum mismatch")
    platform.replace(part, dest)
    return done


def _fetch(url, part, progress, timeout, limit, resume, secret, headers) -> int:
    have = part.stat().st_size if resume and part.exists() else 0
    h = dict(headers or {})
    if have:
        h['Range'] = f"bytes={have}-"
    restart = False
    try:
        with _open(_request(url, h), timeout) as r:
            status = getattr(r, 'status', 200)
            if have and status == 206 and _range_start(r.headers) not in (None, have):
                restart = True                  # not the bytes we asked for
                done, mode, total = 0, 'wb', 0
            elif have and status == 206:
                total = _range_total(r.headers) or have + int(r.headers.get('Content-Length') or 0)
                done, mode = have, 'ab'
            else:
                total = int(r.headers.get('Content-Length') or 0)
                done, mode = 0, 'wb'
            if not restart and limit is not None and total > limit:
                raise NetError(f"{_where(url, secret)}: {total} bytes is over the {limit}-byte limit")
            with open(part, mode) as f:
                while not restart and (chunk := r.read(1 << 20)):
                    f.write(chunk)
                    done += len(chunk)
                    if limit is not None and done > limit:
                        raise NetError(f"{_where(url, secret)}: response larger than {limit} bytes")
                    if progress:
                        progress(done, total)
    except NetError:
        raise
    except (*errors(), ValueError) as e:
        if have and getattr(e, 'code', None) == 416:
            if _range_unsatisfied(getattr(e, 'headers', None)) == have:
                return have                             # the part already is the whole file
            part.unlink(missing_ok=True)               # no prefix of this file
            return _fetch(url, part, progress, timeout, limit, resume, secret, headers)
        raise _fail(url, secret, e) from None
    if restart:
        part.unlink(missing_ok=True)
        return _fetch(url, part, progress, timeout, limit, resume, secret, headers)
    if total and done != total:            # cut short without an error
        raise NetError(f"{_where(url, secret)}: got {done} of {total} bytes")
    return done


def stream(url: str, start: int, end: int, *, headers: dict | None = None,
           timeout: float = 30, secret: bool = False) -> bytes:
    """Bytes start..end (inclusive) of `url`, by a Range request. A server
    that ignores Range sends the whole body; it is sliced (up to end + 1)."""
    if not url.startswith('https://'):
        raise NetError(f"refusing non-https URL: {_where(url, secret)}")
    want = end - start + 1
    try:
        with _open(_request(url, {**(headers or {}), 'Range': f"bytes={start}-{end}"}),
                   timeout) as r:
            if getattr(r, 'status', 200) == 206:
                return r.read(want)
            return r.read(end + 1)[start:]
    except (*errors(), ValueError) as e:
        raise _fail(url, secret, e) from None
